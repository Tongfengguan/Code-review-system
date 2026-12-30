"""两段短事务 POST-SSE 流式评审编排、异常断连补偿与终态安全响应包装器。"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import anyio
from fastapi import HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from starlette.types import Receive, Scope, Send

from app.core.config import settings
from app.models.assignment_set import AssignmentSetItem, SetSubmission
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import (
    AssignmentScope,
    SetSubmissionStatus,
    SubmissionStatus,
)
from app.schemas.submissions import (
    SSEDonePayload,
    SSEErrorPayload,
    SSEEventFrame,
    SSEStageProgressPayload,
    SubmissionStreamRequest,
)
from app.services._common import (
    ensure_utc,
    get_published_assignment,
    is_public_training_assignment,
    lock_submission_group,
)
from app.services.review.cache import (
    emit_cached_pipeline_events,
    find_reusable_cached_review_output,
)
from app.services.review.public_judge import execute_public_training_judge
from app.services.review.runtime import (
    _resolve_facade_attr,
    coerce_programming_language,
    get_sse_heartbeat_interval_sec,
    get_sse_poll_interval_sec,
    parse_entry_signature,
    parse_rubric_specs,
    parse_test_cases,
    validate_filename_matches_language,
)
from review_engine.pipeline import ReviewPipeline
from review_engine.redaction import (
    collect_hidden_case_tokens,
    project_student_sandbox_summary,
    scrub_annotation_dict,
    scrub_hidden_text,
    scrub_violation_dicts,
)
from review_engine.schemas import (
    DeterministicGateDecision,
    PipelineExecutionOutput,
    PipelineStepName,
    PolicyLevel,
    ReviewContext,
    ReviewResultSchema,
    SandboxTestCaseSpec,
    StageEvent,
    StageEventType,
    ToolEvidenceBundle,
    compute_hidden_test_status,
    evaluate_ai_gate,
)

logger = logging.getLogger(__name__)
_BG_COMPENSATION_TASKS: set[asyncio.Task[Any]] = set()


@dataclass(frozen=True, slots=True)
class PreparedStreamReview:
    """短事务 1 提交并关闭会话后传递给零占库流式阶段的纯内存快照。"""

    submission_id: UUID
    assignment_id: UUID
    student_id: UUID
    version_no: int
    ai_pass_threshold: float
    review_context: ReviewContext
    code_sha256: str = ""
    is_set_item: bool = False
    set_id: UUID | None = None
    is_public_training: bool = False


@dataclass(slots=True)
class StreamLifecycleState:
    """在流式生成器与 SafeReviewStreamingResponse 间共享的终态标记，避免正常结束重复写库。"""

    terminal_committed: bool = False
    compensated: bool = False


class SafeReviewStreamingResponse(StreamingResponse):
    """防并发信号量在早断连路径永久泄漏的流式响应包装器（正常终态落库后跳过冗余补偿写库）。"""

    def __init__(
        self,
        *args: Any,
        release_semaphore: Callable[[], None],
        session_factory: async_sessionmaker[AsyncSession],
        submission_id: UUID,
        lifecycle_state: StreamLifecycleState | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._release_semaphore = release_semaphore
        self._session_factory = session_factory
        self._submission_id = submission_id
        self._lifecycle_state = lifecycle_state or StreamLifecycleState()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                if (
                    not self._lifecycle_state.terminal_committed
                    and not self._lifecycle_state.compensated
                ):
                    mark_failed = _resolve_facade_attr(
                        "mark_submission_failed_tx", mark_submission_failed_tx
                    )
                    with anyio.CancelScope(shield=True):
                        await mark_failed(self._session_factory, self._submission_id)
                    self._lifecycle_state.compensated = True
            except Exception as exc:
                logger.warning(
                    "流式响应兜底补偿失败 (submission_id=%s): %s",
                    self._submission_id,
                    exc,
                )
            finally:
                self._release_semaphore()


def sanitize_sse_event_payload_for_student(
    ev: StageEvent,
    test_cases: list[SandboxTestCaseSpec],
) -> dict[str, Any]:
    """学生端 POST-SSE 出口纵深脱敏：确保任何事件帧均不含隐藏用例标识、逐条结果或全量计数。"""
    payload = dict(ev.payload or {})
    _, hidden_ids, hidden_names = collect_hidden_case_tokens(test_cases)

    if ev.event_type == "tool_result":
        projected = project_student_sandbox_summary(payload.get("tests"), test_cases)
        return {
            "static": payload.get("static"),
            "tests": projected.model_dump(mode="json") if projected is not None else None,
        }

    if ev.event_type == "annotation" and isinstance(payload.get("annotation"), dict):
        payload["annotation"] = scrub_annotation_dict(
            payload["annotation"], hidden_ids, hidden_names
        )
        return payload

    if ev.event_type == "summary_chunk" and isinstance(payload.get("chunk"), str):
        payload["chunk"] = scrub_hidden_text(payload["chunk"], hidden_ids, hidden_names)
        return payload

    if ev.event_type == "guardrail":
        if isinstance(payload.get("reason"), str):
            payload["reason"] = scrub_hidden_text(payload["reason"], hidden_ids, hidden_names)
        if isinstance(payload.get("violations"), list):
            payload["violations"] = scrub_violation_dicts(
                payload["violations"], hidden_ids, hidden_names
            )
        return payload

    return payload


def encode_sse_frame(
    *,
    seq: int,
    event_type: StageEventType,
    step_name: PipelineStepName,
    payload: dict[str, Any],
    duration_ms: int = 0,
    timestamp: datetime | None = None,
) -> str:
    """将标准 SSEEventFrame 序列化为符合 EventSource / POST-SSE 规范的文本帧。"""
    frame = SSEEventFrame(
        id=str(seq),
        event_type=event_type,
        step_name=step_name,
        payload=payload,
        duration_ms=max(0, int(duration_ms)),
        timestamp=timestamp if timestamp is not None else datetime.now(UTC),
    )
    return f"id: {seq}\nevent: {event_type}\ndata: {frame.model_dump_json()}\n\n"


async def create_reviewing_submission_tx1(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    assignment_id: UUID,
    student: User,
    req: SubmissionStreamRequest,
) -> PreparedStreamReview:
    """短事务 1：校验作业截止与状态锁，写入 submissions(status='ai_reviewing') 后立即关闭连接。"""
    async with session_factory() as db:
        asg = await get_published_assignment(db, assignment_id, student=student)
        validate_filename_matches_language(req.filename, asg.language)

        now_utc = datetime.now(UTC)
        is_set_item = asg.scope == AssignmentScope.SET_ITEM.value
        is_public_training = is_public_training_assignment(asg)
        owning_set_id: UUID | None = None
        effective_deadline = asg.deadline

        if is_set_item:
            item_row = (
                await db.execute(
                    select(AssignmentSetItem)
                    .options(selectinload(AssignmentSetItem.assignment_set))
                    .where(AssignmentSetItem.assignment_id == asg.id)
                )
            ).scalar_one_or_none()
            if item_row is None or item_row.assignment_set is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="作业套题不存在或已被移除",
                )
            owning_set = item_row.assignment_set
            owning_set_id = owning_set.id
            effective_deadline = owning_set.deadline

            existing_set_sub = (
                await db.execute(
                    select(SetSubmission)
                    .where(
                        SetSubmission.set_id == owning_set.id,
                        SetSubmission.student_id == student.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing_set_sub is not None and existing_set_sub.status in (
                SetSubmissionStatus.PENDING_TEACHER.value,
                SetSubmissionStatus.CORRECT.value,
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="当前作业套题已提交待教师终审或已通过，暂不可重复提交本题",
                )

        if effective_deadline is not None and now_utc > ensure_utc(effective_deadline):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="作业已过截止时间，现仅支持试运行公开用例",
            )

        existing_subs = await lock_submission_group(db, assignment_id, student.id)

        if not is_public_training and any(
            s.status == SubmissionStatus.CORRECT.value for s in existing_subs
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="本题已通过教师人工终审锁定，不可重复提交",
            )

        if any(s.status == SubmissionStatus.AI_REVIEWING.value for s in existing_subs):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="当前已有正在进行的 AI 初审任务，请勿重复提交",
            )

        next_version = max((s.version_no for s in existing_subs), default=0) + 1
        code_sha256 = hashlib.sha256(req.source_code.encode("utf-8")).hexdigest()

        sub = Submission(
            assignment_id=asg.id,
            student_id=student.id,
            version_no=next_version,
            filename=req.filename,
            source_code=req.source_code,
            code_sha256=code_sha256,
            status=SubmissionStatus.AI_REVIEWING.value,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(sub)

        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="检测到并发重复提交或终审已锁定，请刷新后重试",
            ) from exc

        lang = coerce_programming_language(asg.language)
        policy: PolicyLevel = (
            "guided_hint" if asg.policy_level == "guided_hint" else "strict_socratic"
        )
        review_ctx = ReviewContext(
            assignment_title=asg.title,
            description_md=asg.description_md,
            language=lang,
            filename=req.filename,
            source_code=req.source_code,
            entry_signature=parse_entry_signature(asg.language, asg.entry_signature),
            rubric_config=parse_rubric_specs(asg.rubric_config),
            test_cases=parse_test_cases(asg.test_cases_config),
            max_score=float(asg.max_score),
            policy_level=policy,
            sandbox_timeout_sec=max(1, min(30, int(settings.SANDBOX_TIMEOUT_SEC))),
        )

        return PreparedStreamReview(
            submission_id=sub.id,
            assignment_id=asg.id,
            student_id=student.id,
            version_no=sub.version_no,
            ai_pass_threshold=float(asg.ai_pass_threshold),
            review_context=review_ctx,
            code_sha256=code_sha256,
            is_set_item=is_set_item,
            set_id=owning_set_id,
            is_public_training=is_public_training,
        )


def _build_review_report_orm(
    *,
    submission_id: UUID,
    model_name: str,
    report: ReviewResultSchema,
    tool_evidence: ToolEvidenceBundle,
    passed_ai_gate: bool,
    authoritative_pass_rate: float,
    pub_passed: int,
    pub_total: int,
    hid_passed: int,
    hid_total: int,
    created_at: datetime,
) -> ReviewReport:
    return ReviewReport(
        submission_id=submission_id,
        model_name=(model_name or settings.LLM_MODEL)[:64],
        ai_score=round(float(report.overall_score), 2),
        passed_ai_gate=passed_ai_gate,
        test_pass_rate=authoritative_pass_rate,
        public_passed_count=pub_passed,
        public_total_count=pub_total,
        hidden_passed_count=hid_passed,
        hidden_total_count=hid_total,
        rubric_scores=[item.model_dump(mode="json") for item in report.rubric_scores],
        annotations=[ann.model_dump(mode="json") for ann in report.annotations],
        tool_evidence=tool_evidence.model_dump(mode="json"),
        guardrail_audit=report.guardrail_audit.model_dump(mode="json"),
        summary_markdown=report.summary_markdown,
        short_circuited=bool(report.short_circuited),
        signature_gated=bool(report.signature_gated),
        is_degraded=bool(report.is_degraded),
        total_tokens=int(report.total_tokens),
        latency_ms=int(report.latency_ms),
        created_at=created_at,
    )


def _compose_done_message(
    *,
    prepared: PreparedStreamReview,
    report: ReviewResultSchema,
    gate: DeterministicGateDecision,
    final_status: SubmissionStatus,
    effective_passed_ai_gate: bool,
    raw_passed_ai_gate: bool,
    stale_status_preserved: bool,
    superseded_by_newer_or_correct: bool,
    set_state_blocked: bool,
) -> str:
    if stale_status_preserved:
        return "本次提交在评审完成前已超时中止或状态已变更，保持原状态不变且未覆盖后续提交"
    if prepared.is_public_training:
        if effective_passed_ai_gate:
            return "AC · 全部公开与隐藏样例通过！公开日常训练直接判定通过（免教师核验）"
        if final_status == SubmissionStatus.FAILED:
            return "沙箱评测环境暂时异常，本次未判定，请稍后重试"
        return "WA · 存在未通过的测试用例或语法/运行错误，请排查后重新评测"
    if effective_passed_ai_gate:
        if prepared.is_set_item:
            return (
                f"全量确定性测试通过且 AI 初审建议分达标"
                f"（{report.overall_score:.1f} >= {prepared.ai_pass_threshold:.1f}），"
                "本题已标为「AI 已达标」（套题计分自动取本题历次达标最高分）。"
                "完成套题内全部题目后即可在套题页提交整组作业"
            )
        return (
            f"全量确定性测试通过且 AI 初审建议分达标"
            f"（{report.overall_score:.1f} >= {prepared.ai_pass_threshold:.1f}），"
            "已自动流转至教师人工终审队列"
        )
    if set_state_blocked and raw_passed_ai_gate:
        return "所属作业套题在评审期间已提交终审、已通过或被打回重做，当前提交已归档为被覆盖版本"
    if superseded_by_newer_or_correct and raw_passed_ai_gate:
        return "本题在评审期间已存在更新待审版本或已通过教师终审锁定，当前提交已归档为被覆盖版本"
    if gate.reason_code in ("short_circuited", "signature_gated"):
        return "命中前置语法/编译或入口函数签名门控（0 Token 短路），请修复后重新提交"
    if gate.reason_code == "review_degraded":
        return (
            "AI 评审服务触发降级，未能完成完整初审校验，"
            "本次提交未通过初审并标记为 failed，请稍后重试"
        )
    if gate.reason_code in (
        "missing_test_results",
        "sandbox_infra_error",
        "incomplete_test_results",
    ):
        return (
            "沙箱测试结果缺失或基础设施异常，无法完成确定性验证，"
            "本次提交已标记为 failed，请稍后重试"
        )
    if gate.reason_code in (
        "sandbox_tests_failed",
        "sandbox_compile_error",
        "sandbox_timeout",
        "sandbox_oom",
        "sandbox_runtime_error",
    ):
        return (
            f"未通过确定性测试用例门槛（AI 建议分 {report.overall_score:.1f} 不可覆盖测试失败），"
            "请根据行级启发引导排查公开与隐藏边界后重新提交"
        )
    return (
        f"全量测试用例已通过，但 AI 建议分 {report.overall_score:.1f} 未达过审门槛 "
        f"({prepared.ai_pass_threshold:.1f})，请根据代码质量与启发引导优化后重新提交"
    )


async def finalize_submission_review_tx2(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    prepared: PreparedStreamReview,
    output: PipelineExecutionOutput,
    model_name: str,
) -> SSEDonePayload:
    """短事务 2：按确定性门控落库报告，并按 FOR UPDATE + flush() 更新 superseded 并流转。"""
    report = output.report
    tool_evidence = output.tool_evidence

    expected_test_count = len(prepared.review_context.test_cases)
    gate = evaluate_ai_gate(
        report=report,
        tool_evidence=tool_evidence,
        ai_pass_threshold=0.0 if prepared.is_public_training else float(prepared.ai_pass_threshold),
        expected_test_count=expected_test_count,
        gate_policy="all_tests_pass",
    )
    raw_passed_ai_gate = gate.passed_ai_gate
    tests_res = tool_evidence.tests
    pub_passed, pub_total = gate.public_passed, gate.public_total
    hid_passed, hid_total = gate.hidden_passed, gate.hidden_total
    authoritative_pass_rate = (
        round(gate.total_passed / gate.total_count, 3) if gate.total_count > 0 else 0.0
    )

    superseded_submission_id: UUID | None = None
    stale_status_preserved = False
    superseded_by_newer_or_correct = False
    set_state_blocked = False

    async with session_factory() as db:
        locked_set_sub: SetSubmission | None = None
        if prepared.is_set_item and prepared.set_id is not None:
            # 严格保持与 tx1 / submit_student_set / submit_teacher_set_review_decision 一致的锁序：
            # 先锁 SetSubmission，再锁 Submission 组，根除 AB-BA 死锁并校验套题实时状态（H-03）
            locked_set_sub = (
                await db.execute(
                    select(SetSubmission)
                    .where(
                        SetSubmission.set_id == prepared.set_id,
                        SetSubmission.student_id == prepared.student_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()

        group_subs = await lock_submission_group(
            db,
            prepared.assignment_id,
            prepared.student_id,
            populate_existing=True,
        )
        sub = next((s for s in group_subs if s.id == prepared.submission_id), None)
        if sub is None:
            raise RuntimeError(f"目标提交记录不存在: {prepared.submission_id}")

        now_utc = datetime.now(UTC)
        report_common: dict[str, Any] = {
            "submission_id": sub.id,
            "report": report,
            "tool_evidence": tool_evidence,
            "authoritative_pass_rate": authoritative_pass_rate,
            "pub_passed": pub_passed,
            "pub_total": pub_total,
            "hid_passed": hid_passed,
            "hid_total": hid_total,
            "created_at": now_utc,
        }

        if sub.status != SubmissionStatus.AI_REVIEWING.value:
            stale_status_preserved = True
            effective_passed_ai_gate = False
            final_status = SubmissionStatus(sub.status)
            existing_rep = (
                await db.execute(
                    select(ReviewReport.id).where(ReviewReport.submission_id == sub.id).limit(1)
                )
            ).scalar_one_or_none()
            if existing_rep is None:
                db.add(
                    _build_review_report_orm(
                        model_name="sandbox-judge" if prepared.is_public_training else model_name,
                        passed_ai_gate=False,
                        **report_common,
                    )
                )
                await db.commit()
        elif prepared.is_public_training:
            is_infra_fail = (
                tests_res is not None and tests_res.status == "infra_error"
            ) or (
                not report.short_circuited
                and not report.signature_gated
                and (tests_res is None or gate.total_count == 0)
            )
            is_ac = (
                not is_infra_fail
                and not report.short_circuited
                and not report.signature_gated
                and tests_res is not None
                and tests_res.status == "ok"
                and expected_test_count > 0
                and gate.total_passed == expected_test_count
            )
            effective_passed_ai_gate = is_ac
            db.add(
                _build_review_report_orm(
                    model_name="sandbox-judge",
                    passed_ai_gate=is_ac,
                    **report_common,
                )
            )
            if is_ac:
                old_active = [
                    s
                    for s in group_subs
                    if s.id != sub.id
                    and s.status
                    in (SubmissionStatus.CORRECT.value, SubmissionStatus.PENDING_TEACHER.value)
                ]
                for old_s in old_active:
                    old_s.status = SubmissionStatus.SUPERSEDED.value
                    old_s.updated_at = now_utc
                    superseded_submission_id = old_s.id
                if old_active:
                    await db.flush()
                final_status = SubmissionStatus.CORRECT
            elif is_infra_fail:
                final_status = SubmissionStatus.FAILED
            else:
                final_status = SubmissionStatus.AI_REJECTED

            sub.status = final_status.value
            sub.updated_at = now_utc
            await db.commit()
        else:
            correct_exists = any(s.status == SubmissionStatus.CORRECT.value for s in group_subs)
            newer_active_exists = any(
                s.version_no > sub.version_no
                and s.status
                in (SubmissionStatus.PENDING_TEACHER.value, SubmissionStatus.CORRECT.value)
                for s in group_subs
            )
            superseded_by_newer_or_correct = correct_exists or newer_active_exists

            if prepared.is_set_item and locked_set_sub is not None:
                if locked_set_sub.status in (
                    SetSubmissionStatus.PENDING_TEACHER.value,
                    SetSubmissionStatus.CORRECT.value,
                ):
                    set_state_blocked = True
                elif (
                    locked_set_sub.status == SetSubmissionStatus.RETURNED.value
                    and locked_set_sub.reviewed_at is not None
                    and ensure_utc(sub.created_at) < ensure_utc(locked_set_sub.reviewed_at)
                ):
                    # 套题在途评审期间已被教师打回，旧版在途提交不得晋升 ai_passed 绕过重做
                    set_state_blocked = True

            effective_passed_ai_gate = (
                raw_passed_ai_gate
                and not superseded_by_newer_or_correct
                and not set_state_blocked
            )

            db.add(
                _build_review_report_orm(
                    model_name=model_name,
                    passed_ai_gate=effective_passed_ai_gate,
                    **report_common,
                )
            )

            if effective_passed_ai_gate:
                if prepared.is_set_item:
                    final_status = SubmissionStatus.AI_PASSED
                    if prepared.set_id is not None and locked_set_sub is None:
                        await db.execute(
                            pg_insert(SetSubmission)
                            .values(
                                id=uuid4(),
                                set_id=prepared.set_id,
                                student_id=prepared.student_id,
                                status=SetSubmissionStatus.IN_PROGRESS.value,
                                attempt_count=0,
                                item_snapshots=[],
                                teacher_comment="",
                                created_at=now_utc,
                                updated_at=now_utc,
                            )
                            .on_conflict_do_nothing(
                                index_elements=["set_id", "student_id"]
                            )
                        )
                else:
                    old_pending_subs = [
                        s
                        for s in group_subs
                        if s.status == SubmissionStatus.PENDING_TEACHER.value
                        and s.version_no < sub.version_no
                    ]
                    for old_sub in old_pending_subs:
                        old_sub.status = SubmissionStatus.SUPERSEDED.value
                        old_sub.updated_at = now_utc
                        superseded_submission_id = old_sub.id
                    if old_pending_subs:
                        await db.flush()
                    final_status = SubmissionStatus.PENDING_TEACHER
            elif (superseded_by_newer_or_correct or set_state_blocked) and raw_passed_ai_gate:
                final_status = SubmissionStatus.SUPERSEDED
            elif gate.outcome == "failed":
                final_status = SubmissionStatus.FAILED
            else:
                final_status = SubmissionStatus.AI_REJECTED

            sub.status = final_status.value
            sub.updated_at = now_utc
            await db.commit()

    done_msg = _compose_done_message(
        prepared=prepared,
        report=report,
        gate=gate,
        final_status=final_status,
        effective_passed_ai_gate=effective_passed_ai_gate,
        raw_passed_ai_gate=raw_passed_ai_gate,
        stale_status_preserved=stale_status_preserved,
        superseded_by_newer_or_correct=superseded_by_newer_or_correct,
        set_state_blocked=set_state_blocked,
    )

    configured_hidden_total = sum(
        1 for tc in prepared.review_context.test_cases if not tc.is_public
    )
    tests_evaluated = (tests_res is not None) and (
        gate.reason_code
        not in ("missing_test_results", "sandbox_infra_error", "incomplete_test_results")
    )
    hidden_status = compute_hidden_test_status(
        hid_passed,
        max(hid_total, configured_hidden_total),
        evaluated=tests_evaluated,
    )
    _, hidden_ids, hidden_names = collect_hidden_case_tokens(prepared.review_context.test_cases)
    student_rubric_scores = [
        item.model_copy(
            update={
                "rationale": scrub_hidden_text(item.rationale, hidden_ids, hidden_names)[:400]
            }
        )
        for item in report.rubric_scores
    ]

    return SSEDonePayload(
        submission_id=prepared.submission_id,
        version_no=prepared.version_no,
        status=final_status,
        overall_score=float(report.overall_score),
        ai_pass_threshold=float(prepared.ai_pass_threshold),
        passed_ai_gate=effective_passed_ai_gate,
        public_passed=pub_passed,
        public_total=pub_total,
        hidden_test_status=hidden_status,
        rubric_scores=student_rubric_scores,
        short_circuited=bool(report.short_circuited),
        signature_gated=bool(report.signature_gated),
        is_degraded=bool(report.is_degraded),
        superseded_submission_id=superseded_submission_id,
        total_tokens=int(report.total_tokens),
        latency_ms=int(report.latency_ms),
        message=done_msg,
    )


async def mark_submission_failed_tx(
    session_factory: async_sessionmaker[AsyncSession],
    submission_id: UUID,
) -> bool:
    """异常或客户端断连取消补偿短事务：将仍停留在 ai_reviewing 的记录安全复位为 failed。"""
    async with session_factory() as db:
        stmt = (
            select(Submission)
            .where(
                Submission.id == submission_id,
                Submission.status == SubmissionStatus.AI_REVIEWING.value,
            )
            .with_for_update()
        )
        sub = (await db.execute(stmt)).scalar_one_or_none()
        if sub is None:
            return False
        sub.status = SubmissionStatus.FAILED.value
        sub.updated_at = datetime.now(UTC)
        await db.commit()
        return True


async def _shielded_mark_failed(
    session_factory: async_sessionmaker[AsyncSession],
    submission_id: UUID,
) -> None:
    """在 AnyIO 屏蔽取消作用域与强引用任务中执行失败补偿事务（H-02），防取消打断与 GC 丢失。"""
    mark_failed = _resolve_facade_attr("mark_submission_failed_tx", mark_submission_failed_tx)
    task = asyncio.create_task(mark_failed(session_factory, submission_id))
    _BG_COMPENSATION_TASKS.add(task)
    task.add_done_callback(_BG_COMPENSATION_TASKS.discard)
    with anyio.CancelScope(shield=True):
        await task


async def stream_submission_review_events(
    *,
    request: Request,
    prepared: PreparedStreamReview,
    session_factory: async_sessionmaker[AsyncSession],
    pipeline: ReviewPipeline,
    release_semaphore: Callable[[], None],
    lifecycle_state: StreamLifecycleState | None = None,
) -> AsyncGenerator[str, None]:
    """零数据库占库 POST-SSE 事件流异步生成器（含 15s 心跳、断连取消、短事务 2 与异常兜底）。"""
    t0 = time.perf_counter()
    seq = 0
    state = lifecycle_state if lifecycle_state is not None else StreamLifecycleState()
    current_step: PipelineStepName = "pre_check"
    pipeline_task: asyncio.Task[PipelineExecutionOutput] | None = None
    queue: asyncio.Queue[StageEvent | None] = asyncio.Queue()

    async def _on_stage_event(ev: StageEvent) -> None:
        await queue.put(ev)

    cached_output: PipelineExecutionOutput | None = None

    async def _run_pipeline_bg() -> PipelineExecutionOutput:
        try:
            if prepared.is_public_training:
                sb_cfg = getattr(pipeline, "sandbox_config", None) or settings.to_sandbox_config()
                return await execute_public_training_judge(
                    prepared.review_context,
                    emit=_on_stage_event,
                    sandbox_config=sb_cfg,
                    t0=t0,
                )
            if cached_output is not None:
                return await emit_cached_pipeline_events(cached_output, _on_stage_event, t0)
            return await pipeline.execute(prepared.review_context, emit=_on_stage_event)
        finally:
            await queue.put(None)

    async def _cancel_and_compensate() -> None:
        with anyio.CancelScope(shield=True):
            if pipeline_task is not None and not pipeline_task.done():
                pipeline_task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(asyncio.shield(pipeline_task), timeout=5.0)
            if not state.terminal_committed and not state.compensated:
                with contextlib.suppress(BaseException):
                    await _shielded_mark_failed(session_factory, prepared.submission_id)
                state.compensated = True

    try:
        # 公开日常训练直接走 0-LLM 实时判题，不浪费一次历史缓存 DB 查询
        if not prepared.is_public_training:
            cache_finder = _resolve_facade_attr(
                "_find_reusable_cached_review_output",
                find_reusable_cached_review_output,
            )
            try:
                cached_output = await cache_finder(
                    session_factory=session_factory,
                    prepared=prepared,
                )
            except Exception as cache_exc:
                logger.warning(
                    "历史评审缓存查询失败，已自动降级回退至正常评审流水线 (submission_id=%s): %s",
                    prepared.submission_id,
                    cache_exc,
                )
                cached_output = None

        seq += 1
        init_payload = SSEStageProgressPayload(
            message="提交已创建，正在启动 4 步确定性初审流水线...",
            submission_id=prepared.submission_id,
            version_no=prepared.version_no,
        )
        yield encode_sse_frame(
            seq=seq,
            event_type="stage_progress",
            step_name="pre_check",
            payload=init_payload.model_dump(mode="json"),
            duration_ms=0,
        )

        pipeline_task = asyncio.create_task(_run_pipeline_bg())
        last_activity = time.monotonic()
        client_disconnected = False

        while True:
            if await request.is_disconnected():
                client_disconnected = True
                pipeline_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await pipeline_task
                break

            poll_sec = get_sse_poll_interval_sec()
            heartbeat_sec = get_sse_heartbeat_interval_sec()
            elapsed_idle = time.monotonic() - last_activity
            wait_sec = min(poll_sec, max(0.01, heartbeat_sec - elapsed_idle))
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=wait_sec)
            except TimeoutError:
                if (time.monotonic() - last_activity) >= heartbeat_sec:
                    yield ": keep-alive\n\n"
                    last_activity = time.monotonic()
                continue

            if ev is None:
                break

            current_step = ev.step_name
            seq += 1
            student_safe_payload = sanitize_sse_event_payload_for_student(
                ev,
                prepared.review_context.test_cases,
            )
            yield encode_sse_frame(
                seq=seq,
                event_type=ev.event_type,
                step_name=ev.step_name,
                payload=student_safe_payload,
                duration_ms=ev.duration_ms,
                timestamp=ev.timestamp,
            )
            last_activity = time.monotonic()

        if client_disconnected:
            await _shielded_mark_failed(session_factory, prepared.submission_id)
            state.compensated = True
            return

        output = await pipeline_task
        model_name = str(
            getattr(getattr(pipeline, "llm_client", None), "model", None) or settings.LLM_MODEL
        )
        done_payload = await finalize_submission_review_tx2(
            session_factory=session_factory,
            prepared=prepared,
            output=output,
            model_name=model_name,
        )
        state.terminal_committed = True

        seq += 1
        total_ms = max(0, int((time.perf_counter() - t0) * 1000))
        yield encode_sse_frame(
            seq=seq,
            event_type="done",
            step_name="done",
            payload=done_payload.model_dump(mode="json"),
            duration_ms=total_ms,
        )
    except (asyncio.CancelledError, GeneratorExit):
        await _cancel_and_compensate()
        raise
    except Exception as exc:
        logger.exception(
            "POST-SSE 评审流水线异常 (submission_id=%s): %s",
            prepared.submission_id,
            exc,
        )
        await _cancel_and_compensate()

        with contextlib.suppress(BaseException):
            if not await request.is_disconnected():
                seq += 1
                err_payload = SSEErrorPayload(
                    code="ERR_PIPELINE_FAILED",
                    message="评审流水线执行异常，提交状态已安全复位为失败，请稍后重试",
                    submission_id=prepared.submission_id,
                )
                total_ms = max(0, int((time.perf_counter() - t0) * 1000))
                yield encode_sse_frame(
                    seq=seq,
                    event_type="error",
                    step_name=current_step,
                    payload=err_payload.model_dump(mode="json"),
                    duration_ms=total_ms,
                )
    finally:
        try:
            await _cancel_and_compensate()
        finally:
            release_semaphore()
