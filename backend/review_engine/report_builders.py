"""评审报告确定性构造器与定稿事件流推送工具（report_builders.py）。

职责：
1. 构造 Step 1 静态语法/签名短路报告、Step 2 编译链接短路报告、确定性降级报告；
2. 对定稿报告执行隐藏用例标识符兜底清洗；
3. 公开 `emit_final_annotations_and_summary` 供流水线、缓存复用与公开日常训练共用。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import inspect
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from review_engine.prompts import effective_rubric_specs
from review_engine.redaction import collect_hidden_case_tokens, scrub_hidden_text
from review_engine.schemas import (
    AnnotationCategory,
    AnnotationSeverity,
    CodeAnnotation,
    GuardrailAudit,
    GuardrailViolation,
    HiddenTestCoarseStatus,
    ReviewContext,
    ReviewResultSchema,
    RubricItemScore,
    SandboxRunResult,
    SandboxTestCaseSpec,
    StageEvent,
    StaticAnalysisResult,
    compute_hidden_test_status,
)
from review_engine.truncator import truncate_head_tail

EventEmitter = Callable[[StageEvent], Awaitable[None]]

__all__ = [
    "EventEmitter",
    "build_compile_link_short_circuit_report",
    "build_degraded_report",
    "build_short_circuit_report",
    "client_safe_violation",
    "elapsed_ms",
    "emit_final_annotations_and_summary",
    "emit_stage_event",
    "sanitize_report_hidden_identifiers",
    "split_summary_chunks",
]

_SUMMARY_SPLIT_RE = re.compile(r"(\n\n+)")
_CODE_CLEAN_RE = re.compile(r"[=`]+")


async def emit_stage_event(emit: EventEmitter | None, event: StageEvent) -> None:
    """安全调用外部可选异步（兼容同步）事件回调。"""
    if emit is not None:
        maybe_awaitable = emit(event)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable


def client_safe_violation(violation: GuardrailViolation) -> dict[str, Any]:
    """生成可向客户端推送的违规记录：剥离 matched_excerpt，防止被拦截的泄题原文经 SSE 外泄。"""
    data = violation.model_dump(mode="json")
    data["matched_excerpt"] = ""
    return data


def elapsed_ms(t0: float) -> int:
    return max(0, int((time.perf_counter() - t0) * 1000))


def split_summary_chunks(
    summary_markdown: str,
    max_chunk_chars: int = 180,
) -> list[tuple[str, bool]]:
    """将最终通过护栏定稿的 summary_markdown 切分为无损流式片段（拼接后与原文 100% 一致）。"""
    if not summary_markdown:
        return [("", True)]

    raw_parts = _SUMMARY_SPLIT_RE.split(summary_markdown)
    segments: list[str] = []
    buf = ""

    for part in raw_parts:
        if not part:
            continue
        if len(buf) + len(part) <= max_chunk_chars:
            buf += part
        else:
            if buf:
                segments.append(buf)
                buf = ""
            if len(part) <= max_chunk_chars:
                buf = part
            else:
                for idx in range(0, len(part), max_chunk_chars):
                    segments.append(part[idx : idx + max_chunk_chars])

    if buf:
        segments.append(buf)

    if not segments:
        return [(summary_markdown, True)]

    total = len(segments)
    return [(seg, i == total - 1) for i, seg in enumerate(segments)]


async def emit_final_annotations_and_summary(
    emit: EventEmitter | None,
    report: ReviewResultSchema,
    t0: float,
) -> None:
    """在护栏全部通过或安全兜底定稿后，按序推送行级批注与总结文本切片（不发送 done/error）。"""
    if emit is None:
        return

    for ann in report.annotations:
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="annotation",
                step_name="ai_review",
                payload={"annotation": ann.model_dump(mode="json")},
                duration_ms=elapsed_ms(t0),
            ),
        )

    for chunk, is_final in split_summary_chunks(report.summary_markdown):
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="summary_chunk",
                step_name="ai_review",
                payload={"chunk": chunk, "is_final": is_final},
                duration_ms=elapsed_ms(t0),
            ),
        )


def _sanitize_diagnostic_prose(text: str) -> str:
    """清理编译器或运行时原始报错中的反引号与等号片段，确保确定性报告 100% 零 L2 误报。"""
    cleaned = _CODE_CLEAN_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "检测到静态语法或运行异常"


def _zero_rubric_scores(ctx: ReviewContext, rationale: str) -> list[RubricItemScore]:
    return [
        RubricItemScore(
            item_id=spec.item_id,
            title=spec.title,
            max_score=spec.max_score,
            awarded_score=0.0,
            rationale=rationale,
        )
        for spec in effective_rubric_specs(ctx)
    ]


def build_short_circuit_report(
    ctx: ReviewContext,
    static_res: StaticAnalysisResult,
    latency_ms: int,
) -> ReviewResultSchema:
    """构造 Step 1 语法/编译错误或入口签名不符的 0 Token 短路评审报告。"""
    is_syntax_fail = not static_res.syntax_valid
    is_sig_fail = bool(static_res.signature_mismatch)
    primary_rubric_id = effective_rubric_specs(ctx)[0].item_id

    gate_reason = (
        "前置静态语法/编译检查未通过，已触发 0 Token 语法门控短路"
        if is_syntax_fail
        else "顶层入口函数名称或参数签名与题目契约不符，已触发 0 Token 签名门控短路"
    )
    rubric_scores = _zero_rubric_scores(ctx, gate_reason)

    total_lines = max(1, static_res.total_lines)
    annotations: list[CodeAnnotation] = []
    error_issues = [iss for iss in static_res.issues if iss.severity == "error"]
    target_issues = error_issues or static_res.issues

    for idx, iss in enumerate(target_issues[:5], start=1):
        ln_start = min(total_lines, max(1, iss.line))
        ln_end = min(total_lines, max(ln_start, iss.end_line or ln_start))
        safe_msg = _sanitize_diagnostic_prose(iss.message)

        if iss.code == "signature_mismatch":
            title = "入口函数签名与题目约定不符"
            hint = (
                f"请核对题目描述中的函数定义要求：第 {ln_start} 行的函数名称、"
                "必选参数个数与默认参数设置是否与评测入口约定完全一致？"
            )
            cat: AnnotationCategory = "rubric"
        elif iss.source in ("gcc", "g++"):
            title = f"{iss.source.upper()} 编译语法错误"
            hint = (
                f"请检查第 {ln_start} 行及其上一行末尾的语法完整性：此处是否存在缺失的分号、"
                "未闭合的括号、未声明的标识符或头文件包含问题？"
            )
            cat = "runtime"
        else:
            title = f"Python 语法结构错误 ({iss.code})"
            hint = (
                f"请检查第 {ln_start} 行附近的语句结构与缩进层级：括号、引号或控制流语句末尾的冒号"
                "是否完整配对闭合？"
            )
            cat = "runtime"

        annotations.append(
            CodeAnnotation(
                annotation_id=f"sc-ann-{idx}",
                line_start=ln_start,
                line_end=ln_end,
                col_start=max(1, iss.col),
                col_end=max(1, iss.end_col or iss.col),
                severity="error",
                category=cat,
                rubric_item_id=primary_rubric_id,
                evidence_source=f"{iss.source}:{iss.code}"[:80],
                title=title[:80],
                diagnosis=f"前置静态检查在第 {ln_start} 行捕获错误：{safe_msg}"[:400],
                socratic_hint=hint[:400],
                minimal_fix=None,
            )
        )

    if not annotations:
        annotations.append(
            CodeAnnotation(
                annotation_id="sc-ann-1",
                line_start=1,
                line_end=1,
                col_start=1,
                col_end=1,
                severity="error",
                category="runtime" if is_syntax_fail else "rubric",
                rubric_item_id=primary_rubric_id,
                evidence_source=(
                    "ast:SyntaxError" if is_syntax_fail else "ast:signature_mismatch"
                ),
                title="前置门控检查未通过",
                diagnosis=gate_reason,
                socratic_hint="请对照题目函数签名与基础语法规范完成本地排查后再重新提交。",
                minimal_fix=None,
            )
        )

    headline = "语法/编译门控未通过" if is_syntax_fail else "入口函数签名门控未通过"
    bullet_lines = "\n".join(
        f"- **第 {ann.line_start} 行（{ann.title}）**：{ann.diagnosis}" for ann in annotations
    )
    summary_md = (
        f"### AI 初审前置门控诊断（{headline} · 0 Token 短路）\n\n"
        f"{bullet_lines}\n\n"
        "当前代码尚未进入沙箱用例跑测阶段。请先根据上方行级定位线索自主排查语法、编译或入口函数参数签名问题，"
        "可优先使用「试运行公开用例」验证无误后再正式提交评审。"
    )

    return ReviewResultSchema(
        overall_score=0.0,
        pass_rate=0.0,
        rubric_scores=rubric_scores,
        annotations=annotations,
        summary_markdown=summary_md,
        guardrail_audit=GuardrailAudit(),
        short_circuited=is_syntax_fail,
        signature_gated=is_sig_fail,
        is_degraded=False,
        total_tokens=0,
        latency_ms=latency_ms,
    )


def build_compile_link_short_circuit_report(
    ctx: ReviewContext,
    static_res: StaticAnalysisResult,
    sandbox_res: SandboxRunResult,
    latency_ms: int,
) -> ReviewResultSchema:
    """处理 C/C++ 通过 -fsyntax-only 但链接可执行文件失败（如缺 main 符号）的 0 Token 短路。"""
    _ = static_res
    primary_rubric_id = effective_rubric_specs(ctx)[0].item_id
    compiler_tag = "gcc" if ctx.language == "c" else "g++"
    safe_err = _sanitize_diagnostic_prose(
        truncate_head_tail(sandbox_res.stderr or "编译或链接可执行文件失败", head=220, tail=160)
    )
    rubric_scores = _zero_rubric_scores(
        ctx, "沙箱编译/链接可执行文件失败（可能缺失标准 main 入口函数或符号定义）"
    )
    annotation = CodeAnnotation(
        annotation_id="sc-link-1",
        line_start=1,
        line_end=1,
        col_start=1,
        col_end=1,
        severity="error",
        category="runtime",
        rubric_item_id=primary_rubric_id,
        evidence_source=f"sandbox:{compiler_tag}_link_error",
        title="程序编译或链接入口缺失",
        diagnosis=f"编译器在生成可执行程序阶段报错：{safe_err}"[:400],
        socratic_hint=(
            "请检查程序是否完整定义了标准主函数入口及所有被调用函数的实现体，"
            "确保源码能够独立编译链接为可执行文件。"
        ),
        minimal_fix=None,
    )
    summary_md = (
        "### AI 初审编译链接诊断（0 Token 短路）\n\n"
        f"- **链接/编译错误**：{annotation.diagnosis}\n\n"
        "C/C++ 课程作业采用标准输入输出单文件模式，请确认主函数入口名称与函数实现完整后再提交。"
    )
    return ReviewResultSchema(
        overall_score=0.0,
        pass_rate=0.0,
        rubric_scores=rubric_scores,
        annotations=[annotation],
        summary_markdown=summary_md,
        guardrail_audit=GuardrailAudit(),
        short_circuited=True,
        signature_gated=False,
        is_degraded=False,
        total_tokens=0,
        latency_ms=latency_ms,
    )


def _format_hidden_status_zh(status: HiddenTestCoarseStatus) -> str:
    """将粗粒度隐藏测试状态格式化为不含精确计数的教学中文描述。"""
    if status == "all_passed":
        return "全部通过"
    if status == "not_all_passed":
        return "未全部通过"
    if status == "not_configured":
        return "未配置"
    return "尚未评测"


def sanitize_report_hidden_identifiers(
    report: ReviewResultSchema,
    test_cases: list[SandboxTestCaseSpec],
) -> ReviewResultSchema:
    """对定稿评审报告执行隐藏用例标识符兜底清洗，防止 LLM 复述隐藏 case_id 或 name。"""
    _, hidden_ids, hidden_names = collect_hidden_case_tokens(test_cases)
    if not hidden_ids and not hidden_names:
        return report

    sanitized_annotations = [
        ann.model_copy(
            update={
                "evidence_source": scrub_hidden_text(
                    ann.evidence_source, hidden_ids, hidden_names
                )[:80],
                "title": scrub_hidden_text(ann.title, hidden_ids, hidden_names)[:80],
                "diagnosis": scrub_hidden_text(ann.diagnosis, hidden_ids, hidden_names)[:400],
                "socratic_hint": scrub_hidden_text(ann.socratic_hint, hidden_ids, hidden_names)[
                    :400
                ],
                "minimal_fix": (
                    ann.minimal_fix.model_copy(
                        update={
                            "original_snippet": scrub_hidden_text(
                                ann.minimal_fix.original_snippet, hidden_ids, hidden_names
                            )[:240],
                            "suggested_snippet": scrub_hidden_text(
                                ann.minimal_fix.suggested_snippet, hidden_ids, hidden_names
                            )[:240],
                            "rationale": scrub_hidden_text(
                                ann.minimal_fix.rationale, hidden_ids, hidden_names
                            )[:160],
                        }
                    )
                    if ann.minimal_fix is not None
                    else None
                ),
            }
        )
        for ann in report.annotations
    ]
    sanitized_rubrics = [
        item.model_copy(
            update={
                "title": scrub_hidden_text(item.title, hidden_ids, hidden_names)[:120],
                "rationale": scrub_hidden_text(item.rationale, hidden_ids, hidden_names)[:400],
            }
        )
        for item in report.rubric_scores
    ]
    sanitized_summary = scrub_hidden_text(report.summary_markdown, hidden_ids, hidden_names)
    return report.model_copy(
        update={
            "annotations": sanitized_annotations,
            "rubric_scores": sanitized_rubrics,
            "summary_markdown": sanitized_summary,
        }
    )


def build_degraded_report(
    ctx: ReviewContext,
    static_res: StaticAnalysisResult,
    sandbox_res: SandboxRunResult,
    *,
    reason: str,
    violations: list[GuardrailViolation],
    retried_once: bool,
    total_tokens: int,
    latency_ms: int,
) -> ReviewResultSchema:
    """构造上游大模型异常或连续 L1 校验失败时的确定性客观降级报告（is_degraded=True）。"""
    _ = reason
    rubric_specs = effective_rubric_specs(ctx)
    primary_rubric_id = rubric_specs[0].item_id
    pass_rate = float(sandbox_res.pass_rate)
    static_penalty_factor = 0.85 if static_res.issues else 1.0
    hidden_status = compute_hidden_test_status(
        sandbox_res.hidden_passed,
        sandbox_res.hidden_total,
        evaluated=True,
    )
    hidden_status_zh = _format_hidden_status_zh(hidden_status)

    rubric_scores: list[RubricItemScore] = []
    for spec in rubric_specs:
        raw_award = spec.max_score * pass_rate * static_penalty_factor
        awarded = round(min(spec.max_score, max(0.0, raw_award)), 1)
        rubric_scores.append(
            RubricItemScore(
                item_id=spec.item_id,
                title=spec.title,
                max_score=spec.max_score,
                awarded_score=awarded,
                rationale=(
                    f"确定性降级折算：公开用例通过 {sandbox_res.public_passed}/"
                    f"{sandbox_res.public_total}，隐藏边界测试状态为「{hidden_status_zh}」，"
                    f"静态告警 {len(static_res.issues)} 项"
                )[:400],
            )
        )

    overall_score = round(
        min(float(ctx.max_score), sum(item.awarded_score for item in rubric_scores)),
        1,
    )

    total_lines = max(1, static_res.total_lines)
    annotations: list[CodeAnnotation] = []

    for idx, iss in enumerate(static_res.issues[:3], start=1):
        ln = min(total_lines, max(1, iss.line))
        ln_end = min(total_lines, max(ln, iss.end_line or ln))
        sev: AnnotationSeverity = (
            "error"
            if iss.severity == "error"
            else ("warning" if iss.severity == "warning" else "info")
        )
        cat: AnnotationCategory = "security" if iss.source == "security" else "style"
        safe_msg = _sanitize_diagnostic_prose(iss.message)
        annotations.append(
            CodeAnnotation(
                annotation_id=f"deg-static-{idx}",
                line_start=ln,
                line_end=ln_end,
                col_start=max(1, iss.col),
                col_end=max(1, iss.end_col or iss.col),
                severity=sev,
                category=cat,
                rubric_item_id=primary_rubric_id,
                evidence_source=f"{iss.source}:{iss.code}"[:80],
                title=f"静态检查提示 ({iss.source}:{iss.code})"[:80],
                diagnosis=f"第 {ln} 行检测到静态告警：{safe_msg}"[:400],
                socratic_hint=(
                    f"请结合静态分析提示审视第 {ln} 行的变量定义、调用安全性或编码规范，"
                    "思考该处写法在运行时是否会引发潜在异常。"
                ),
                minimal_fix=None,
            )
        )

    failed_public_cases = [c for c in sandbox_res.case_results if c.is_public and not c.passed]
    for idx, case in enumerate(failed_public_cases[:3], start=1):
        ln = min(total_lines, max(1, case.error_line or 1))
        if case.error:
            safe_case_err = _sanitize_diagnostic_prose(
                truncate_head_tail(case.error, head=140, tail=100)
            )
            diag = f"公开用例 {case.case_id} 运行异常：{safe_case_err}"
            cat = "runtime"
            sev = "error"
        else:
            diag = (
                f"公开用例 {case.case_id} 实际输出与题目预期结果不一致"
                f"（沙箱状态：{sandbox_res.status}）。"
            )
            cat = "logic"
            sev = "warning"

        annotations.append(
            CodeAnnotation(
                annotation_id=f"deg-case-{idx}",
                line_start=ln,
                line_end=ln,
                col_start=1,
                col_end=1,
                severity=sev,
                category=cat,
                rubric_item_id=primary_rubric_id,
                evidence_source=f"sandbox:{case.case_id}"[:80],
                title=f"公开用例 {case.case_id} 未通过"[:80],
                diagnosis=diag[:400],
                socratic_hint=(
                    "请代入极端边界条件（如空输入、单元素、重复端点或大规模数据）"
                    "逐步推演关键变量的变化过程，定位输出偏差的根源。"
                ),
                minimal_fix=None,
            )
        )

    # 隐藏边界测试失败仅折叠为单条粗粒度提示，严禁暴露隐藏 case_id、逐条状态或失败数量
    if hidden_status == "not_all_passed":
        annotations.append(
            CodeAnnotation(
                annotation_id="deg-hidden-boundary",
                line_start=1,
                line_end=1,
                col_start=1,
                col_end=1,
                severity="warning",
                category="logic",
                rubric_item_id=primary_rubric_id,
                evidence_source="sandbox:hidden_boundary",
                title="隐藏边界测试未全部通过",
                diagnosis=(
                    "部分隐藏边界测试用例未通过，可能存在临界条件处理遗漏或运行时边界异常。"
                ),
                socratic_hint=(
                    "请自主构造空输入、单元素、极值溢出或端点重合等边界样例，"
                    "逐步追踪状态变量与返回结果是否符合题目规格。"
                ),
                minimal_fix=None,
            )
        )

    summary_md = (
        "### AI 初审客观降级报告（确定性证据模式）\n\n"
        f"- **客观折算总分**：{overall_score:.1f} / {ctx.max_score:.1f} 分\n"
        f"- **公开用例通过情况**：{sandbox_res.public_passed} / {sandbox_res.public_total}\n"
        f"- **隐藏边界测试状态**：{hidden_status_zh}\n"
        f"- **静态检查告警数**：{len(static_res.issues)} 项\n\n"
        "由于上游生成服务繁忙或结构化校验降级，系统已基于静态分析与加固沙箱实测证据自动生成本份客观诊断。"
        "请参考上方定位条目排查失败用例与边界条件后重新提交。"
    )

    audit = GuardrailAudit(
        l1_l2_triggered=bool(violations),
        retried_once=retried_once,
        fallback_applied=True,
        violations=violations,
    )

    return ReviewResultSchema(
        overall_score=overall_score,
        pass_rate=pass_rate,
        rubric_scores=rubric_scores,
        annotations=annotations,
        summary_markdown=summary_md,
        guardrail_audit=audit,
        short_circuited=False,
        signature_gated=False,
        is_degraded=True,
        total_tokens=total_tokens,
        latency_ms=latency_ms,
    )
