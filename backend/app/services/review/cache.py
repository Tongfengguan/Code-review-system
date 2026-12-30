"""同生同题同源码 0-Token 历史评审缓存查询与事件重放服务。"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.assignment import Assignment
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.schemas.enums import SubmissionStatus
from app.services._common import ensure_utc
from review_engine.report_builders import emit_final_annotations_and_summary
from review_engine.schemas import (
    CodeAnnotation,
    GuardrailAudit,
    PipelineExecutionOutput,
    ReviewResultSchema,
    RubricItemScore,
    StageEvent,
    ToolEvidenceBundle,
)

if TYPE_CHECKING:
    from app.services.review.stream_tx import PreparedStreamReview

logger = logging.getLogger(__name__)

_REUSABLE_CACHE_STATUSES: tuple[str, ...] = (
    SubmissionStatus.AI_REJECTED.value,
    SubmissionStatus.AI_PASSED.value,
    SubmissionStatus.PENDING_TEACHER.value,
    SubmissionStatus.SUPERSEDED.value,
)

_SET_ITEM_REUSABLE_CACHE_STATUSES: tuple[str, ...] = (
    SubmissionStatus.AI_REJECTED.value,
    SubmissionStatus.AI_PASSED.value,
)


async def find_reusable_cached_review_output(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    prepared: PreparedStreamReview,
) -> PipelineExecutionOutput | None:
    """短只读查询：查找同生同题同文件名同 code_sha256 的最新合规非降级历史评审报告（0 Token 复用）。

    严格过滤条件：
    1. Submission.id != 当前提交 ID；
    2. Submission.status 仅限有效完结评审态（排除 failed 与 ai_reviewing）；
    3. ReviewReport.is_degraded == False；
    4. ReviewReport.created_at >= Assignment.updated_at（防止教师改题/改用例/改阈值后命中旧缓存）。
    查询完成后立即关闭会话，流式推流阶段严格保持 0 数据库连接占用。
    """
    target_sha = (
        prepared.code_sha256
        or hashlib.sha256(prepared.review_context.source_code.encode("utf-8")).hexdigest()
    )

    async with session_factory() as db:
        stmt = (
            select(ReviewReport, Assignment.updated_at)
            .join(Submission, ReviewReport.submission_id == Submission.id)
            .join(Assignment, Assignment.id == Submission.assignment_id)
            .where(
                Submission.assignment_id == prepared.assignment_id,
                Submission.student_id == prepared.student_id,
                Submission.filename == prepared.review_context.filename,
                Submission.code_sha256 == target_sha,
                Submission.id != prepared.submission_id,
                Submission.status.in_(
                    _SET_ITEM_REUSABLE_CACHE_STATUSES
                    if prepared.is_set_item
                    else _REUSABLE_CACHE_STATUSES
                ),
                ReviewReport.is_degraded.is_(False),
                ReviewReport.created_at >= Assignment.updated_at,
            )
            .order_by(ReviewReport.created_at.desc(), Submission.version_no.desc())
            .limit(1)
        )
        row = (await db.execute(stmt)).first()

    if row is None:
        return None

    cached_rep: ReviewReport = row[0]
    asg_updated_at: datetime | None = row[1]
    if asg_updated_at is not None and (
        ensure_utc(cached_rep.created_at) < ensure_utc(asg_updated_at)
    ):
        return None

    try:
        evidence = ToolEvidenceBundle.model_validate(cached_rep.tool_evidence or {})
        raw_audit = (
            dict(cached_rep.guardrail_audit)
            if isinstance(cached_rep.guardrail_audit, dict)
            else {}
        )
        raw_audit["retried_once"] = False
        audit = GuardrailAudit.model_validate(raw_audit)
        rubrics = [
            RubricItemScore.model_validate(item) for item in (cached_rep.rubric_scores or [])
        ]
        annotations = [
            CodeAnnotation.model_validate(ann) for ann in (cached_rep.annotations or [])
        ]
        report = ReviewResultSchema(
            overall_score=float(cached_rep.ai_score),
            pass_rate=max(0.0, min(1.0, float(cached_rep.test_pass_rate))),
            rubric_scores=rubrics,
            annotations=annotations,
            summary_markdown=str(cached_rep.summary_markdown or ""),
            guardrail_audit=audit,
            short_circuited=bool(cached_rep.short_circuited),
            signature_gated=bool(cached_rep.signature_gated),
            is_degraded=False,
            total_tokens=0,
            latency_ms=0,
        )
        return PipelineExecutionOutput(report=report, tool_evidence=evidence)
    except Exception as exc:
        logger.warning("反序列化历史缓存评审报告失败，回退正常流水线执行: %s", exc)
        return None


async def emit_cached_pipeline_events(
    cached_output: PipelineExecutionOutput,
    emit: Callable[[StageEvent], Any],
    t0: float,
) -> PipelineExecutionOutput:
    """对命中的历史合规报告按标准顺序推送 SSE 阶段事件（跳过沙箱与 LLM 调用）。"""

    def _ms() -> int:
        return max(0, int((time.perf_counter() - t0) * 1000))

    static_ev = cached_output.tool_evidence.static
    static_dump = (
        static_ev.model_dump(mode="json")
        if hasattr(static_ev, "model_dump")
        else dict(static_ev or {})
    )
    tests_ev = cached_output.tool_evidence.tests
    tests_dump = (
        tests_ev.model_dump(mode="json")
        if hasattr(tests_ev, "model_dump")
        else (dict(tests_ev) if isinstance(tests_ev, dict) else None)
    )

    await emit(
        StageEvent(
            event_type="stage_progress",
            step_name="pre_check",
            payload={"message": "检测到同代码有效历史评审，正在复用静态取证结果（0 Token）..."},
            duration_ms=_ms(),
        )
    )
    await emit(
        StageEvent(
            event_type="tool_result",
            step_name="pre_check",
            payload={"static": static_dump, "tests": None},
            duration_ms=_ms(),
        )
    )

    report = cached_output.report
    if not (report.short_circuited or report.signature_gated):
        if tests_dump is not None:
            await emit(
                StageEvent(
                    event_type="stage_progress",
                    step_name="sandbox_test",
                    payload={"message": "正在同步沙箱测试结果摘要（0 Token 缓存复用）..."},
                    duration_ms=_ms(),
                )
            )
            await emit(
                StageEvent(
                    event_type="tool_result",
                    step_name="sandbox_test",
                    payload={"static": static_dump, "tests": tests_dump},
                    duration_ms=_ms(),
                )
            )
        await emit(
            StageEvent(
                event_type="stage_progress",
                step_name="guardrail",
                payload={"message": "历史评审报告已通过防答案泄露护栏核验（0 Token 复用）..."},
                duration_ms=_ms(),
            )
        )
        await emit(
            StageEvent(
                event_type="guardrail",
                step_name="guardrail",
                payload={
                    "action": "passed",
                    "reason": "命中同源码历史有效评审缓存（0 Token 复用）",
                    "violations": [],
                },
                duration_ms=_ms(),
            )
        )

    await emit_final_annotations_and_summary(emit, report, t0)
    updated_report = report.model_copy(update={"total_tokens": 0, "latency_ms": _ms()})
    return PipelineExecutionOutput(
        report=updated_report,
        tool_evidence=cached_output.tool_evidence,
    )
