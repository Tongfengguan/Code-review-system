"""4 步确定性单向 AI 代码评审流水线主编排器（pipeline.py）。

流水线步骤与安全红线：
- Step 1：0 Token 前置静态/编译取证（Python: AST + Ruff；C/C++: 容器内 gcc/g++ -fsyntax-only），
  命中语法/编译错误（short_circuited=True）或签名不符（signature_gated=True）立即 0 Token 短路；
- Step 2：单容器加固 Docker 沙箱全量跑测（物理剥离 expected、宿主机外置断言、隐藏用例三重脱敏）；
- Step 3：固定长度首尾截断（头 600 + 尾 450 字符）+ 抗注入隔离 XML 标签 + 单轮结构化 JSON 生成；
- Step 4：纯本地 0 Token L1（Pydantic 结构/行号/总分/证据锚定）+ L2（双语防答案泄露）校验，
  首次违规回注 GuardrailViolation 定向重试 1 次，二次仍涉 L2 泄露则保留客观 diagnosis
  并以苏格拉底安全模板整段替换引导语；上游异常或连续 L1 失败则切换确定性降级（is_degraded=True）。
- 先护栏后下发红线：annotation 与 summary_chunk 事件严格在 Step 4 护栏校验全部定稿后推送。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import json
import time
from typing import Any

from pydantic import ValidationError

from review_engine.guardrails import (
    parse_l1_errors,
    sanitize_with_safe_template,
    scan_review_leaks,
)
from review_engine.llm_client import AsyncLLMClient, parse_and_validate_review
from review_engine.prompts import (
    build_retry_messages,
    build_review_messages,
    effective_rubric_specs,
)
from review_engine.prompts import (
    escape_prompt_boundary_tags as _escape_prompt_boundary_tags,
)
from review_engine.redaction import build_infra_error_sandbox_result, dedupe_violations
from review_engine.report_builders import (
    EventEmitter,
    build_compile_link_short_circuit_report,
    build_degraded_report,
    build_short_circuit_report,
    client_safe_violation,
    elapsed_ms,
    emit_final_annotations_and_summary,
    emit_stage_event,
    sanitize_report_hidden_identifiers,
)
from review_engine.sandbox_runner import (
    SANDBOX_INFRA_ERROR_MSG,
    SandboxRuntimeConfig,
    resolve_language_filename,
    run_tests_in_sandbox,
)
from review_engine.schemas import (
    GuardrailAudit,
    GuardrailViolation,
    PipelineExecutionOutput,
    ReviewContext,
    ReviewResultSchema,
    SandboxRunResult,
    StageEvent,
    StaticAnalysisResult,
    ToolEvidenceBundle,
    UpstreamLLMError,
    build_student_sandbox_summary,
)
from review_engine.static_analyzer import analyze_static

__all__ = [
    "EventEmitter",
    "ReviewPipeline",
    "_escape_prompt_boundary_tags",
    "emit_final_annotations_and_summary",
    "run_review_pipeline",
]


class ReviewPipeline:
    """4 步确定性单向 AI 评审流水线主编排器。"""

    def __init__(
        self,
        llm_client: AsyncLLMClient | None = None,
        sandbox_config: SandboxRuntimeConfig | None = None,
    ) -> None:
        self.llm_client = llm_client if llm_client is not None else AsyncLLMClient()
        self.sandbox_config = sandbox_config

    async def execute(
        self,
        ctx: ReviewContext | dict[str, Any],
        emit: EventEmitter | None = None,
    ) -> PipelineExecutionOutput:
        """串联执行 Step 1~Step 4，严格遵守 0 Token 短路与先护栏后下发红线。"""
        t0 = time.perf_counter()
        review_ctx = (
            ctx if isinstance(ctx, ReviewContext) else ReviewContext.model_validate(ctx)
        )
        effective_filename = resolve_language_filename(review_ctx.filename, review_ctx.language)
        if effective_filename != review_ctx.filename:
            review_ctx = review_ctx.model_copy(update={"filename": effective_filename})

        # Step 1：前置静态/编译取证与 0 Token 双短路门控
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="stage_progress",
                step_name="pre_check",
                payload={"message": "正在执行静态语法与前置规范检查..."},
                duration_ms=elapsed_ms(t0),
            ),
        )
        step1_t0 = time.perf_counter()
        static_res = await analyze_static(
            source_code=review_ctx.source_code,
            language=review_ctx.language,
            entry_signature=review_ctx.entry_signature,
            filename=review_ctx.filename,
            timeout_sec=float(review_ctx.sandbox_timeout_sec),
            sandbox_config=self.sandbox_config,
        )
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="tool_result",
                step_name="pre_check",
                payload={
                    "static": static_res.model_dump(mode="json"),
                    "tests": None,
                },
                duration_ms=elapsed_ms(step1_t0),
            ),
        )

        if static_res.infra_error:
            return await self._emit_infra_fallback(
                emit=emit,
                ctx=review_ctx,
                static_res=static_res,
                sandbox_res=build_infra_error_sandbox_result(
                    review_ctx.test_cases, SANDBOX_INFRA_ERROR_MSG
                ),
                reason="沙箱基础设施故障，无法执行容器化编译静态检查",
                t0=t0,
            )

        if not static_res.syntax_valid or static_res.signature_mismatch:
            sc_report = build_short_circuit_report(
                ctx=review_ctx,
                static_res=static_res,
                latency_ms=elapsed_ms(t0),
            )
            await emit_final_annotations_and_summary(emit, sc_report, t0)
            return PipelineExecutionOutput(
                report=sc_report,
                tool_evidence=ToolEvidenceBundle(static=static_res, tests=None),
            )

        # Step 2：单容器加固沙箱全量跑测与宿主机外置断言脱敏
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="stage_progress",
                step_name="sandbox_test",
                payload={"message": "正在加固沙箱中运行公开与隐藏测试用例..."},
                duration_ms=elapsed_ms(t0),
            ),
        )
        step2_t0 = time.perf_counter()
        sandbox_res = await run_tests_in_sandbox(
            source_code=review_ctx.source_code,
            filename=review_ctx.filename,
            test_cases=review_ctx.test_cases,
            language=review_ctx.language,
            entry_signature=review_ctx.entry_signature,
            public_only=False,
            timeout_sec=review_ctx.sandbox_timeout_sec,
            sandbox_config=self.sandbox_config,
        )
        student_sandbox_summary = build_student_sandbox_summary(sandbox_res)
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="tool_result",
                step_name="sandbox_test",
                payload={
                    "static": static_res.model_dump(mode="json"),
                    "tests": student_sandbox_summary.model_dump(mode="json"),
                },
                duration_ms=elapsed_ms(step2_t0),
            ),
        )

        if sandbox_res.status == "compile_error":
            link_sc_report = build_compile_link_short_circuit_report(
                ctx=review_ctx,
                static_res=static_res,
                sandbox_res=sandbox_res,
                latency_ms=elapsed_ms(t0),
            )
            await emit_final_annotations_and_summary(emit, link_sc_report, t0)
            return PipelineExecutionOutput(
                report=link_sc_report,
                tool_evidence=ToolEvidenceBundle(static=static_res, tests=sandbox_res),
            )

        if sandbox_res.status == "infra_error":
            return await self._emit_infra_fallback(
                emit=emit,
                ctx=review_ctx,
                static_res=static_res,
                sandbox_res=sandbox_res,
                reason="沙箱执行基础设施故障，无法验证测试用例",
                t0=t0,
            )

        # Step 3：固定长度首尾截断 + 抗注入隔离 Prompt + 单轮结构化生成
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="stage_progress",
                step_name="ai_review",
                payload={"message": "正在结合静态与沙箱证据生成结构化教学评审..."},
                duration_ms=elapsed_ms(t0),
            ),
        )
        messages = build_review_messages(review_ctx, static_res, sandbox_res)
        rubric_specs = effective_rubric_specs(review_ctx)
        validation_ctx: dict[str, Any] = {
            "total_lines": static_res.total_lines,
            "strict_evidence_lines": set(static_res.issue_lines),
            "max_score": float(review_ctx.max_score),
            "signature_mismatch": bool(static_res.signature_mismatch),
            "rubric_max_scores": {
                spec.item_id: float(spec.max_score) for spec in rubric_specs
            },
        }

        accumulated_tokens = 0
        first_raw_json: str | None = None
        first_upstream_err: str | None = None

        step3_t0 = time.perf_counter()
        try:
            first_raw_json, tok1 = await self.llm_client.complete_json(messages)
            accumulated_tokens += tok1
        except UpstreamLLMError as exc:
            first_upstream_err = str(exc)

        # Step 4：0 Token L1 + L2 防泄露护栏校验、定向重试 1 次、安全模板兜底与确定性降级
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="stage_progress",
                step_name="guardrail",
                payload={"message": "正在执行 L1 结构锚定与 L2 防答案泄露护栏校验..."},
                duration_ms=elapsed_ms(t0),
            ),
        )
        step4_t0 = time.perf_counter()

        final_report = await self._run_step4_guardrail_matrix(
            ctx=review_ctx,
            static_res=static_res,
            sandbox_res=sandbox_res,
            base_messages=messages,
            validation_ctx=validation_ctx,
            first_raw_json=first_raw_json,
            first_upstream_err=first_upstream_err,
            accumulated_tokens=accumulated_tokens,
            emit=emit,
            pipeline_t0=t0,
            guardrail_t0=max(step3_t0, step4_t0),
        )

        final_report = sanitize_report_hidden_identifiers(final_report, review_ctx.test_cases)

        # 先护栏后下发红线：仅在 Step 4 完整定稿后才推送 annotation 与 summary_chunk 事件
        await emit_final_annotations_and_summary(emit, final_report, t0)

        return PipelineExecutionOutput(
            report=final_report,
            tool_evidence=ToolEvidenceBundle(static=static_res, tests=sandbox_res),
        )

    async def _emit_infra_fallback(
        self,
        *,
        emit: EventEmitter | None,
        ctx: ReviewContext,
        static_res: StaticAnalysisResult,
        sandbox_res: SandboxRunResult,
        reason: str,
        t0: float,
    ) -> PipelineExecutionOutput:
        infra_report = build_degraded_report(
            ctx=ctx,
            static_res=static_res,
            sandbox_res=sandbox_res,
            reason=reason,
            violations=[],
            retried_once=False,
            total_tokens=0,
            latency_ms=elapsed_ms(t0),
        )
        await self._emit_guardrail(
            emit,
            action="degraded_fallback",
            reason="沙箱基础设施故障，无法完成测试验证，已中止初审过审判定",
            violations=[],
            t0=t0,
        )
        await emit_final_annotations_and_summary(emit, infra_report, t0)
        return PipelineExecutionOutput(
            report=infra_report,
            tool_evidence=ToolEvidenceBundle(static=static_res, tests=sandbox_res),
        )

    @staticmethod
    async def _emit_guardrail(
        emit: EventEmitter | None,
        *,
        action: str,
        reason: str,
        violations: list[GuardrailViolation],
        t0: float,
    ) -> None:
        await emit_stage_event(
            emit,
            StageEvent(
                event_type="guardrail",
                step_name="guardrail",
                payload={
                    "action": action,
                    "reason": reason,
                    "violations": [client_safe_violation(v) for v in violations],
                },
                duration_ms=elapsed_ms(t0),
            ),
        )

    async def _run_step4_guardrail_matrix(
        self,
        *,
        ctx: ReviewContext,
        static_res: StaticAnalysisResult,
        sandbox_res: SandboxRunResult,
        base_messages: list[dict[str, str]],
        validation_ctx: dict[str, Any],
        first_raw_json: str | None,
        first_upstream_err: str | None,
        accumulated_tokens: int,
        emit: EventEmitter | None,
        pipeline_t0: float,
        guardrail_t0: float,
    ) -> ReviewResultSchema:
        """严格执行 Step 4 五分支状态转移矩阵（一次过/重试自愈/安全模板/首稿挽救/确定性降级）。"""

        async def _finish_draft(
            draft: ReviewResultSchema,
            *,
            triggered: bool,
            retried: bool,
            fallback: bool,
            audit_violations: list[GuardrailViolation],
            action: str,
            event_reason: str,
            event_violations: list[GuardrailViolation],
            event_t0: float,
        ) -> ReviewResultSchema:
            draft.pass_rate = sandbox_res.pass_rate
            draft.guardrail_audit = GuardrailAudit(
                l1_l2_triggered=triggered,
                retried_once=retried,
                fallback_applied=fallback,
                violations=audit_violations,
            )
            draft.total_tokens = accumulated_tokens
            draft.latency_ms = elapsed_ms(pipeline_t0)
            await self._emit_guardrail(
                emit,
                action=action,
                reason=event_reason,
                violations=event_violations,
                t0=event_t0,
            )
            return draft

        async def _degrade(
            *,
            report_reason: str,
            event_reason: str,
            violations: list[GuardrailViolation],
            retried: bool,
            event_t0: float,
        ) -> ReviewResultSchema:
            degraded = build_degraded_report(
                ctx=ctx,
                static_res=static_res,
                sandbox_res=sandbox_res,
                reason=report_reason,
                violations=violations,
                retried_once=retried,
                total_tokens=accumulated_tokens,
                latency_ms=elapsed_ms(pipeline_t0),
            )
            await self._emit_guardrail(
                emit,
                action="degraded_fallback",
                reason=event_reason,
                violations=violations,
                t0=event_t0,
            )
            return degraded

        if first_upstream_err is not None or first_raw_json is None:
            return await _degrade(
                report_reason=f"上游大模型服务请求异常：{first_upstream_err}",
                event_reason="上游大模型响应异常，已自动切换确定性客观降级报告",
                violations=[],
                retried=False,
                event_t0=guardrail_t0,
            )

        first_draft: ReviewResultSchema | None = None
        first_violations: list[GuardrailViolation] = []
        try:
            first_draft = parse_and_validate_review(
                first_raw_json, validation_context=validation_ctx
            )
        except (json.JSONDecodeError, ValidationError) as exc:
            first_violations = parse_l1_errors(exc)

        if first_draft is not None:
            first_violations = scan_review_leaks(
                draft=first_draft,
                student_code=ctx.source_code,
                language=ctx.language,
                policy_level=ctx.policy_level,
            )

        if first_draft is not None and not first_violations:
            return await _finish_draft(
                first_draft,
                triggered=False,
                retried=False,
                fallback=False,
                audit_violations=[],
                action="passed",
                event_reason="L1 结构真值与 L2 防泄露校验通过",
                event_violations=[],
                event_t0=guardrail_t0,
            )

        await self._emit_guardrail(
            emit,
            action="retry_once",
            reason="首次生成命中护栏规则，正在回注违规明细定向重试...",
            violations=first_violations,
            t0=guardrail_t0,
        )

        retry_messages = build_retry_messages(
            base_messages=base_messages,
            previous_raw_output=first_raw_json,
            violations=first_violations,
            static_res=static_res,
            sandbox_res=sandbox_res,
        )

        retry_t0 = time.perf_counter()
        try:
            second_raw_json, tok2 = await self.llm_client.complete_json(retry_messages)
            accumulated_tokens += tok2
        except UpstreamLLMError as exc2:
            if first_draft is not None:
                return await _finish_draft(
                    sanitize_with_safe_template(first_draft, first_violations),
                    triggered=True,
                    retried=True,
                    fallback=True,
                    audit_violations=first_violations,
                    action="safe_template_fallback",
                    event_reason="定向重试遇上游响应异常，已保留首轮客观诊断并启用安全模板兜底",
                    event_violations=first_violations,
                    event_t0=retry_t0,
                )
            return await _degrade(
                report_reason=f"首次 L1 校验失败且重试遇上游异常：{exc2}",
                event_reason="首次 L1 校验未通过且定向重试遇上游异常，已启用确定性降级报告",
                violations=first_violations,
                retried=True,
                event_t0=retry_t0,
            )

        second_draft: ReviewResultSchema | None = None
        second_l1_violations: list[GuardrailViolation] = []
        try:
            second_draft = parse_and_validate_review(
                second_raw_json, validation_context=validation_ctx
            )
        except (json.JSONDecodeError, ValidationError) as exc2:
            second_l1_violations = parse_l1_errors(exc2)

        if second_draft is None:
            combined_l1 = dedupe_violations(first_violations, second_l1_violations)
            if first_draft is not None:
                return await _finish_draft(
                    sanitize_with_safe_template(first_draft, first_violations),
                    triggered=True,
                    retried=True,
                    fallback=True,
                    audit_violations=combined_l1,
                    action="safe_template_fallback",
                    event_reason=(
                        "重试结果未通过 L1 结构校验，"
                        "已复用首轮有效诊断并启用苏格拉底安全模板替换引导语"
                    ),
                    event_violations=combined_l1,
                    event_t0=retry_t0,
                )
            return await _degrade(
                report_reason="连续两次生成均未通过 L1 结构或行号真值校验",
                event_reason="连续两次未通过 L1 结构与行号真值校验，已启用确定性降级报告",
                violations=combined_l1,
                retried=True,
                event_t0=retry_t0,
            )

        second_l2_violations = scan_review_leaks(
            draft=second_draft,
            student_code=ctx.source_code,
            language=ctx.language,
            policy_level=ctx.policy_level,
        )

        if not second_l2_violations:
            return await _finish_draft(
                second_draft,
                triggered=True,
                retried=True,
                fallback=False,
                audit_violations=first_violations,
                action="passed",
                event_reason="定向重试 1 次后通过全部护栏校验",
                event_violations=first_violations,
                event_t0=retry_t0,
            )

        combined_l2 = dedupe_violations(first_violations, second_l2_violations)
        return await _finish_draft(
            sanitize_with_safe_template(second_draft, second_l2_violations),
            triggered=True,
            retried=True,
            fallback=True,
            audit_violations=combined_l2,
            action="safe_template_fallback",
            event_reason="重试后仍含疑似答案泄露片段，已启用苏格拉底安全模板替换引导语",
            event_violations=second_l2_violations,
            event_t0=retry_t0,
        )

    @staticmethod
    async def _emit_final_annotations_and_summary(
        emit: EventEmitter | None,
        report: ReviewResultSchema,
        t0: float,
    ) -> None:
        """向后兼容委托至公共函数 emit_final_annotations_and_summary。"""
        await emit_final_annotations_and_summary(emit, report, t0)


async def run_review_pipeline(
    ctx: ReviewContext | dict[str, Any],
    emit: EventEmitter | None = None,
    *,
    llm_client: AsyncLLMClient | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> PipelineExecutionOutput:
    """4 步确定性评审流水线函数式便捷入口（自建 LLM 客户端在退出时自动释放连接池）。"""
    pipeline = ReviewPipeline(llm_client=llm_client, sandbox_config=sandbox_config)
    try:
        return await pipeline.execute(ctx=ctx, emit=emit)
    finally:
        if llm_client is None:
            await pipeline.llm_client.aclose()
