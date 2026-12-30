"""公开日常训练专用 0-LLM 确定性判题流水线（静态检查 + 全量沙箱样例，直接判定 AC/WA）。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app.services.review.runtime import get_sandbox_test_runner, get_static_analyzer
from review_engine.redaction import build_infra_error_sandbox_result
from review_engine.report_builders import emit_final_annotations_and_summary
from review_engine.sandbox_runner import SANDBOX_INFRA_ERROR_MSG
from review_engine.schemas import (
    CodeAnnotation,
    GuardrailAudit,
    PipelineExecutionOutput,
    ReviewContext,
    ReviewResultSchema,
    StageEvent,
    ToolEvidenceBundle,
)


async def execute_public_training_judge(
    context: ReviewContext,
    emit: Callable[[StageEvent], Any],
    sandbox_config: Any,
    t0: float,
) -> PipelineExecutionOutput:
    """公开日常训练专用 0-LLM 确定性判题流水线（仅运行静态检查 + 全量沙箱样例，判定 AC/WA）。"""

    def _ms() -> int:
        return max(0, int((time.perf_counter() - t0) * 1000))

    await emit(
        StageEvent(
            event_type="stage_progress",
            step_name="pre_check",
            payload={"message": "公开日常训练：正在执行语法与签名静态检查（0 AI）..."},
            duration_ms=_ms(),
        )
    )
    static_analyzer = get_static_analyzer()
    static_res = await static_analyzer(
        source_code=context.source_code,
        language=context.language,
        entry_signature=context.entry_signature,
        filename=context.filename,
        timeout_sec=float(context.sandbox_timeout_sec),
        sandbox_config=sandbox_config,
    )
    static_dump = static_res.model_dump(mode="json")
    await emit(
        StageEvent(
            event_type="tool_result",
            step_name="pre_check",
            payload={"static": static_dump, "tests": None},
            duration_ms=_ms(),
        )
    )

    if static_res.infra_error:
        infra_sb = build_infra_error_sandbox_result(
            list(context.test_cases),
            SANDBOX_INFRA_ERROR_MSG,
        )
        rep = ReviewResultSchema(
            overall_score=0.0,
            pass_rate=0.0,
            rubric_scores=[],
            annotations=[],
            summary_markdown="沙箱环境暂时异常，本次公开训练评测未完成，请稍后重试。",
            guardrail_audit=GuardrailAudit(),
            short_circuited=False,
            signature_gated=False,
            is_degraded=False,
            total_tokens=0,
            latency_ms=_ms(),
        )
        return PipelineExecutionOutput(
            report=rep,
            tool_evidence=ToolEvidenceBundle(static=static_res, tests=infra_sb),
        )

    static_anns = []
    for idx, iss in enumerate(static_res.issues):
        col_start = max(1, iss.col or 1)
        col_end = max(col_start, iss.end_col or col_start)
        ev_src = f"{iss.source}:{iss.code}" if iss.code else iss.source
        static_anns.append(
            CodeAnnotation(
                annotation_id=f"pub-static-{idx}",
                line_start=max(1, iss.line or 1),
                line_end=max(1, iss.end_line or iss.line or 1),
                col_start=col_start,
                col_end=col_end,
                severity=(
                    "error"
                    if iss.severity == "error"
                    else ("warning" if iss.severity == "warning" else "info")
                ),
                category="runtime" if iss.severity == "error" else "style",
                rubric_item_id="public_training",
                evidence_source=ev_src[:80],
                title=f"{iss.source.upper()} {iss.code}".strip()[:80],
                diagnosis=(iss.message or "静态检查发现问题")[:400],
                socratic_hint=(
                    "请先修复该处语法或编译错误后再重新提交评测。"
                    if iss.severity == "error"
                    else "代码风格提示（不影响 AC 判定），可按需优化。"
                ),
            )
        )

    if not static_res.syntax_valid or static_res.signature_mismatch:
        err_anns = [a for a in static_anns if a.severity == "error"] or static_anns
        summary_txt = (
            "**WA · 入口函数签名不匹配**\n\n"
            + (static_res.signature_error or "请核对题目要求的入口函数名称与参数数量。")
            if static_res.signature_mismatch
            else (
                "**WA · 静态语法/编译检查未通过**\n\n"
                "请根据行级错误标注修复语法或编译问题后重新提交。"
            )
        )
        rep = ReviewResultSchema(
            overall_score=0.0,
            pass_rate=0.0,
            rubric_scores=[],
            annotations=err_anns,
            summary_markdown=summary_txt,
            guardrail_audit=GuardrailAudit(),
            short_circuited=not static_res.syntax_valid,
            signature_gated=bool(static_res.signature_mismatch),
            is_degraded=False,
            total_tokens=0,
            latency_ms=_ms(),
        )
        await emit_final_annotations_and_summary(emit, rep, t0)
        return PipelineExecutionOutput(
            report=rep,
            tool_evidence=ToolEvidenceBundle(static=static_res, tests=None),
        )

    await emit(
        StageEvent(
            event_type="stage_progress",
            step_name="sandbox_test",
            payload={"message": "公开日常训练：正在加固沙箱中运行全部公开与隐藏样例..."},
            duration_ms=_ms(),
        )
    )
    run_sandbox = get_sandbox_test_runner()
    sandbox_res = await run_sandbox(
        source_code=context.source_code,
        filename=context.filename,
        test_cases=list(context.test_cases),
        language=context.language,
        entry_signature=context.entry_signature,
        public_only=False,
        timeout_sec=context.sandbox_timeout_sec,
        sandbox_config=sandbox_config,
    )
    await emit(
        StageEvent(
            event_type="tool_result",
            step_name="sandbox_test",
            payload={"static": static_dump, "tests": sandbox_res.model_dump(mode="json")},
            duration_ms=_ms(),
        )
    )

    total_expected = len(context.test_cases)
    is_ac = (
        sandbox_res.status == "ok"
        and total_expected > 0
        and sandbox_res.passed_count == total_expected
    )
    pass_rate = (
        round(sandbox_res.passed_count / total_expected, 3) if total_expected > 0 else 0.0
    )
    if is_ac:
        summary_txt = (
            "**AC · 全部测试用例通过！**\n\n"
            "公开日常训练不设分数、免教师核验，本题已直接判定通过（AC），"
            "并自动解锁参考答案（std）与题解区。"
        )
    elif sandbox_res.status == "compile_error":
        summary_txt = "**WA · 编译/链接未通过**\n\n请查看下方编译错误输出修复后重新提交。"
    elif sandbox_res.status == "timeout":
        summary_txt = (
            "**WA · 运行超时 (TLE)**\n\n"
            "程序超出单用例 5 秒时限，请检查是否存在死循环或优化算法复杂度。"
        )
    elif sandbox_res.status == "oom":
        summary_txt = "**WA · 内存超限 (MLE)**\n\n程序内存占用超出 256 MB 限制，请优化空间使用。"
    else:
        summary_txt = (
            "**WA · 未通过全部测试用例**\n\n"
            "请核对公开样例的期望与实际输出，也可展开下方「自定义输入自测」排查隐藏边界后重新提交。"
        )

    rep = ReviewResultSchema(
        overall_score=0.0,
        pass_rate=pass_rate,
        rubric_scores=[],
        annotations=[] if is_ac else static_anns,
        summary_markdown=summary_txt,
        guardrail_audit=GuardrailAudit(),
        short_circuited=sandbox_res.status == "compile_error",
        signature_gated=False,
        is_degraded=False,
        total_tokens=0,
        latency_ms=_ms(),
    )
    await emit_final_annotations_and_summary(emit, rep, t0)
    return PipelineExecutionOutput(
        report=rep,
        tool_evidence=ToolEvidenceBundle(static=static_res, tests=sandbox_res),
    )
