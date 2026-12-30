"""0 LLM 公开用例试运行、两段短事务 POST-SSE 流式初审编排与后台僵尸态巡检服务。

核心工程与安全红线：
1. 接口 9 (dry-run)：严格 0 LLM 调用、不写入 submissions 表、强制 public_only=True 仅跑公开用例；
   即使作业已过 deadline，只要 is_published=True 仍允许学生在线自测公开用例。
2. 接口 10 (submissions/stream)：
   - 并发信号量前置：在开启短事务 1 与创建 StreamingResponse 前带超时获取 REVIEW_CONCURRENCY_SEM，
     满载直接抛 429，不产生任何脏提交记录；
   - 短事务 1：校验已发布、扩展名、UTC 截止时间、行锁校验 correct 锁定与 ai_reviewing 并发冲突，
     落库 status='ai_reviewing' 后立即关闭 AsyncSession 释放连接；
   - 流式运行期：严格 0 DB 连接占用，后台运行 ReviewPipeline.execute，每 15s 无事件发送
     ': keep-alive\\n\\n' 心跳，高频检测 request.is_disconnected() 及时取消任务；
   - 短事务 2：落库 review_reports；若过审达标，必须先对旧 pending_teacher 行加
     SELECT ... FOR UPDATE 置为 superseded 并执行 await db.flush()，再将当前提交更新为
     pending_teacher，否则置 ai_rejected；
   - 异常与断连补偿：finally 块通过 asyncio.shield 补偿短事务确保异常或中断的
     ai_reviewing 复位为 failed，并 100% 归还并发信号量。
3. 后台巡检：按 UTC 时间精准回收超过 3 分钟的僵尸 ai_reviewing 记录并清理超 60s 的沙箱孤儿容器。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
import weakref
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import anyio
from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import (
    AsyncSessionLocal,
)
from app.core.database import (
    get_db_session_factory as get_db_session_factory,
)
from app.models.assignment import Assignment
from app.models.assignment_set import AssignmentSetItem, SetSubmission
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentScope,
    SetSubmissionStatus,
    SubmissionStatus,
)
from app.schemas.submissions import (
    DryRunRequest,
    DryRunResponse,
    SSEDonePayload,
    SSEErrorPayload,
    SSEEventFrame,
    SSEStageProgressPayload,
    StudentCustomRunRequest,
    StudentCustomRunResponse,
    SubmissionStreamRequest,
)
from app.schemas.teacher import (
    TeacherCustomRunRequest,
    TeacherCustomRunResponse,
    TeacherVerifyCasesRequest,
    TeacherVerifyCasesResponse,
)
from app.services._common import (
    ensure_utc as _ensure_utc,
)
from app.services._common import (
    get_published_assignment,
    is_public_training_assignment,
    lock_submission_group,
)
from review_engine.llm_client import AsyncLLMClient
from review_engine.pipeline import ReviewPipeline
from review_engine.redaction import (
    build_infra_error_sandbox_result,
    collect_hidden_case_tokens,
    project_student_sandbox_summary,
    scrub_annotation_dict,
    scrub_hidden_text,
    scrub_violation_dicts,
)
from review_engine.sandbox_runner import (
    SANDBOX_INFRA_ERROR_MSG,
    cleanup_orphan_containers,
    cleanup_stale_runtime_dirs,
    run_tests_in_sandbox,
)
from review_engine.schemas import (
    CodeAnnotation,
    EntrySignatureSpec,
    GuardrailAudit,
    PipelineExecutionOutput,
    PipelineStepName,
    PolicyLevel,
    ProgrammingLanguage,
    ReviewContext,
    ReviewResultSchema,
    RubricDimensionSpec,
    RubricItemScore,
    SandboxTestCaseSpec,
    StageEvent,
    StageEventType,
    ToolEvidenceBundle,
    compute_hidden_test_status,
    evaluate_ai_gate,
)
from review_engine.static_analyzer import analyze_static

logger = logging.getLogger(__name__)

# 可在离线单测中通过 monkeypatch 快速调整的时序阈值（生产保持默认常量）
REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC: float = 1.5
SSE_HEARTBEAT_INTERVAL_SEC: float = 15.0
SSE_POLL_INTERVAL_SEC: float = 0.25

_EXPECTED_EXTENSIONS: dict[str, tuple[str, ...]] = {
    AssignmentLanguage.PYTHON.value: (".py",),
    AssignmentLanguage.C.value: (".c",),
    AssignmentLanguage.CPP.value: (".cpp",),
}

_LOOP_REVIEW_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    tuple[int, asyncio.Semaphore],
] = weakref.WeakKeyDictionary()

_LLMClientConfigKey = tuple[str, str, str, float, int]
_LOOP_LLM_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    tuple[_LLMClientConfigKey, AsyncLLMClient],
] = weakref.WeakKeyDictionary()
_PENDING_LLM_CLOSE_TASKS: set[asyncio.Task[None]] = set()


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


def _current_llm_config_key() -> _LLMClientConfigKey:
    return (
        settings.LLM_API_KEY,
        settings.LLM_BASE_URL,
        settings.LLM_MODEL,
        float(settings.LLM_TIMEOUT_SEC),
        int(settings.LLM_MAX_RETRIES),
    )


def _create_llm_client_from_settings() -> AsyncLLMClient:
    return AsyncLLMClient(
        api_key=settings.LLM_API_KEY if settings.LLM_API_KEY else None,
        base_url=settings.LLM_BASE_URL,
        model=settings.LLM_MODEL,
        timeout=settings.LLM_TIMEOUT_SEC,
        max_retries=settings.LLM_MAX_RETRIES,
    )


def get_shared_llm_client() -> AsyncLLMClient:
    """按当前事件循环复用单例 AsyncLLMClient，避免每请求泄漏 AsyncOpenAI 连接池。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return _create_llm_client_from_settings()

    cfg_key = _current_llm_config_key()
    cached = _LOOP_LLM_CLIENTS.get(loop)
    if cached is not None and cached[0] == cfg_key:
        client = cached[1]
        if client.openai_client is not None or not cfg_key[0]:
            return client

    if cached is not None:
        old_client = cached[1]
        close_task = loop.create_task(old_client.aclose())
        _PENDING_LLM_CLOSE_TASKS.add(close_task)
        close_task.add_done_callback(_PENDING_LLM_CLOSE_TASKS.discard)

    new_client = _create_llm_client_from_settings()
    _LOOP_LLM_CLIENTS[loop] = (cfg_key, new_client)
    return new_client


async def close_shared_llm_clients() -> None:
    """在 FastAPI lifespan 关闭阶段释放当前事件循环缓存的 AsyncOpenAI 连接池。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    cached = _LOOP_LLM_CLIENTS.pop(loop, None)
    if cached is not None:
        await cached[1].aclose()


def get_review_pipeline() -> ReviewPipeline:
    """可覆盖的 4 步 AI 评审流水线依赖（生产环境直连真实 DeepSeek API，严禁内置伪造模型）。"""
    return ReviewPipeline(
        llm_client=get_shared_llm_client(),
        sandbox_config=settings.to_sandbox_config(),
    )


def get_review_concurrency_semaphore() -> asyncio.Semaphore:
    """按当前事件循环获取全局流式初审并发限流信号量（兼容生产单循环与 pytest 多循环）。"""
    loop = asyncio.get_running_loop()
    limit = max(1, int(settings.REVIEW_CONCURRENCY_LIMIT))
    cached = _LOOP_REVIEW_SEMAPHORES.get(loop)
    if cached is None or cached[0] != limit:
        sem = asyncio.Semaphore(limit)
        _LOOP_REVIEW_SEMAPHORES[loop] = (limit, sem)
        return sem
    return cached[1]


def _validate_filename_matches_language(filename: str, language: str) -> None:
    """校验请求源码文件扩展名与作业目标编程语言严格一致，不匹配返回 400。"""
    allowed_exts = _EXPECTED_EXTENSIONS.get(language)
    if not allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的作业编程语言: {language}",
        )
    lower_name = filename.strip().lower()
    if not any(lower_name.endswith(ext) for ext in allowed_exts):
        expected_str = " / ".join(allowed_exts)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"源码文件名 '{filename}' 的扩展名与作业语言 '{language}' 不匹配"
                f"（期望扩展名: {expected_str}）"
            ),
        )


def _parse_entry_signature(
    language: str,
    raw_sig: dict[str, Any] | EntrySignatureSpec | None,
) -> EntrySignatureSpec | None:
    """仅当语言为 python 且配置非空时构造 EntrySignatureSpec，C/C++ 一律返回 None。"""
    if language != AssignmentLanguage.PYTHON.value or not raw_sig:
        return None
    if isinstance(raw_sig, EntrySignatureSpec):
        return raw_sig
    if isinstance(raw_sig, dict) and raw_sig.get("name"):
        return EntrySignatureSpec.model_validate(raw_sig)
    return None


def _parse_test_cases(raw_cases: list[dict[str, Any]] | None) -> list[SandboxTestCaseSpec]:
    return [
        tc if isinstance(tc, SandboxTestCaseSpec) else SandboxTestCaseSpec.model_validate(tc)
        for tc in (raw_cases or [])
    ]


def _parse_rubric_specs(raw_rubric: list[dict[str, Any]] | None) -> list[RubricDimensionSpec]:
    return [
        item
        if isinstance(item, RubricDimensionSpec)
        else RubricDimensionSpec.model_validate(item)
        for item in (raw_rubric or [])
    ]


def _sanitize_sse_event_payload_for_student(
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


# ==============================================================================
# 1. 接口 9：0 LLM 公开用例一键试运行 (POST /api/v1/assignments/{id}/dry-run)
# ==============================================================================


async def run_assignment_dry_run(
    session_factory: async_sessionmaker[AsyncSession],
    assignment_id: UUID,
    req: DryRunRequest,
    *,
    student: User | None = None,
) -> DryRunResponse:
    """执行 0 LLM 公开用例一键试运行（不写 submissions 表，短会话查完配置即释连接再跑沙箱）。"""
    async with session_factory() as db:
        asg = await get_published_assignment(db, assignment_id, student=student)
        lang_str = asg.language
        _validate_filename_matches_language(req.filename, lang_str)

        lang: ProgrammingLanguage = (
            "python" if lang_str == "python" else ("c" if lang_str == "c" else "cpp")
        )
        entry_sig = _parse_entry_signature(lang_str, asg.entry_signature)
        test_cases = _parse_test_cases(asg.test_cases_config)
        asg_uuid = asg.id

    sandbox_cfg = settings.to_sandbox_config()
    static_res = await analyze_static(
        source_code=req.source_code,
        language=lang,
        entry_signature=entry_sig,
        filename=req.filename,
        timeout_sec=float(sandbox_cfg.timeout_sec),
        sandbox_config=sandbox_cfg,
    )

    if static_res.infra_error:
        pub_cases = [tc for tc in test_cases if tc.is_public]
        return DryRunResponse(
            assignment_id=asg_uuid,
            language=AssignmentLanguage(lang_str),
            static_check=static_res,
            sandbox_result=build_infra_error_sandbox_result(pub_cases, SANDBOX_INFRA_ERROR_MSG),
            short_circuited=False,
            signature_gated=False,
            total_tokens=0,
        )

    if not static_res.syntax_valid or static_res.signature_mismatch:
        return DryRunResponse(
            assignment_id=asg_uuid,
            language=AssignmentLanguage(lang_str),
            static_check=static_res,
            sandbox_result=None,
            short_circuited=not static_res.syntax_valid,
            signature_gated=bool(static_res.signature_mismatch),
            total_tokens=0,
        )

    sandbox_res = await run_tests_in_sandbox(
        source_code=req.source_code,
        filename=req.filename,
        test_cases=test_cases,
        language=lang,
        entry_signature=entry_sig,
        public_only=True,
        timeout_sec=sandbox_cfg.timeout_sec,
        sandbox_config=sandbox_cfg,
    )

    is_link_compile_err = sandbox_res.status == "compile_error"
    return DryRunResponse(
        assignment_id=asg_uuid,
        language=AssignmentLanguage(lang_str),
        static_check=static_res,
        sandbox_result=sandbox_res,
        short_circuited=is_link_compile_err,
        signature_gated=False,
        total_tokens=0,
    )


async def run_assignment_custom_run(
    session_factory: async_sessionmaker[AsyncSession],
    assignment_id: UUID,
    req: StudentCustomRunRequest,
    *,
    student: User,
) -> StudentCustomRunResponse:
    """学生端自定义输入 0 LLM 沙箱自测（不写库、不触碰任何隐藏用例，短会话释连接后再跑沙箱）。"""
    async with session_factory() as db:
        asg = await get_published_assignment(db, assignment_id, student=student)
        lang_str = asg.language
        _validate_filename_matches_language(req.filename, lang_str)

        lang: ProgrammingLanguage = (
            "python" if lang_str == "python" else ("c" if lang_str == "c" else "cpp")
        )
        entry_sig = _parse_entry_signature(lang_str, asg.entry_signature)
        asg_uuid = asg.id

    sandbox_cfg = settings.to_sandbox_config()
    static_res = await analyze_static(
        source_code=req.source_code,
        language=lang,
        entry_signature=entry_sig,
        filename=req.filename,
        timeout_sec=float(sandbox_cfg.timeout_sec),
        sandbox_config=sandbox_cfg,
    )

    if static_res.infra_error:
        return StudentCustomRunResponse(
            assignment_id=asg_uuid,
            language=AssignmentLanguage(lang_str),
            static_check=static_res,
            status="infra_error",
            duration_ms=0,
            stderr=SANDBOX_INFRA_ERROR_MSG,
            error=SANDBOX_INFRA_ERROR_MSG,
            short_circuited=False,
            signature_gated=False,
            total_tokens=0,
        )

    if not static_res.syntax_valid or static_res.signature_mismatch:
        return StudentCustomRunResponse(
            assignment_id=asg_uuid,
            language=AssignmentLanguage(lang_str),
            static_check=static_res,
            status=None,
            duration_ms=0,
            short_circuited=not static_res.syntax_valid,
            signature_gated=bool(static_res.signature_mismatch),
            total_tokens=0,
        )

    has_expected = req.expected_output is not None
    custom_case = SandboxTestCaseSpec(
        case_id="student_custom",
        name="学生自定义调试样例",
        is_public=True,
        input=req.custom_input,
        expected=req.expected_output if has_expected else "",
    )

    sandbox_res = await run_tests_in_sandbox(
        source_code=req.source_code,
        filename=req.filename,
        test_cases=[custom_case],
        language=lang,
        entry_signature=entry_sig,
        public_only=True,
        timeout_sec=sandbox_cfg.timeout_sec,
        sandbox_config=sandbox_cfg,
    )

    first_case = sandbox_res.case_results[0] if sandbox_res.case_results else None
    matched_expected: bool | None = None
    if has_expected:
        matched_expected = bool(first_case.passed) if first_case is not None else False

    return StudentCustomRunResponse(
        assignment_id=asg_uuid,
        language=AssignmentLanguage(lang_str),
        static_check=static_res,
        status=sandbox_res.status,
        duration_ms=sandbox_res.duration_ms,
        matched_expected=matched_expected,
        actual=first_case.actual if first_case is not None else None,
        stdout=sandbox_res.stdout,
        stderr=sandbox_res.stderr,
        error=first_case.error if first_case is not None else None,
        error_line=first_case.error_line if first_case is not None else None,
        short_circuited=sandbox_res.status == "compile_error",
        signature_gated=False,
        total_tokens=0,
    )


async def run_teacher_verify_cases(
    req: TeacherVerifyCasesRequest,
) -> TeacherVerifyCasesResponse:
    """教师出题阶段：用标准参考答案在加固沙箱中试跑全部公开与隐藏用例（0 LLM，不落库）。"""
    lang_str = req.language.value
    lang: ProgrammingLanguage = (
        "python" if lang_str == "python" else ("c" if lang_str == "c" else "cpp")
    )
    filename = (
        "solution.py"
        if lang == "python"
        else ("solution.c" if lang == "c" else "solution.cpp")
    )
    entry_sig = _parse_entry_signature(lang_str, req.entry_signature)
    test_cases = list(req.test_cases_config)
    total_cnt = len(test_cases)

    sandbox_cfg = settings.to_sandbox_config()
    t0 = time.perf_counter()
    static_res = await analyze_static(
        source_code=req.reference_solution,
        language=lang,
        entry_signature=entry_sig,
        filename=filename,
        timeout_sec=float(sandbox_cfg.timeout_sec),
        sandbox_config=sandbox_cfg,
    )

    if static_res.infra_error:
        return TeacherVerifyCasesResponse(
            language=req.language,
            static_check=static_res,
            sandbox_result=build_infra_error_sandbox_result(test_cases, SANDBOX_INFRA_ERROR_MSG),
            short_circuited=False,
            signature_gated=False,
            all_passed=False,
            passed_count=0,
            total_count=total_cnt,
            duration_ms=max(0, int((time.perf_counter() - t0) * 1000)),
        )

    if not static_res.syntax_valid or static_res.signature_mismatch:
        return TeacherVerifyCasesResponse(
            language=req.language,
            static_check=static_res,
            sandbox_result=None,
            short_circuited=not static_res.syntax_valid,
            signature_gated=bool(static_res.signature_mismatch),
            all_passed=False,
            passed_count=0,
            total_count=total_cnt,
            duration_ms=max(0, int((time.perf_counter() - t0) * 1000)),
        )

    sandbox_res = await run_tests_in_sandbox(
        source_code=req.reference_solution,
        filename=filename,
        test_cases=test_cases,
        language=lang,
        entry_signature=entry_sig,
        public_only=False,
        timeout_sec=sandbox_cfg.timeout_sec,
        sandbox_config=sandbox_cfg,
    )
    elapsed_ms = max(sandbox_res.duration_ms, int((time.perf_counter() - t0) * 1000))
    passed_cnt = sandbox_res.passed_count
    all_passed = (
        sandbox_res.status == "ok"
        and total_cnt > 0
        and passed_cnt == total_cnt
    )
    return TeacherVerifyCasesResponse(
        language=req.language,
        static_check=static_res,
        sandbox_result=sandbox_res,
        short_circuited=sandbox_res.status == "compile_error",
        signature_gated=False,
        all_passed=all_passed,
        passed_count=passed_cnt,
        total_count=total_cnt,
        duration_ms=elapsed_ms,
    )


async def run_teacher_custom_test(
    session_factory: async_sessionmaker[AsyncSession],
    submission_id: UUID,
    teacher: User,
    req: TeacherCustomRunRequest,
) -> TeacherCustomRunResponse:
    """教师端使用自定义输入在加固沙箱内运行学生提交代码（0 LLM、不写库，短会话释连接后跑沙箱）。"""
    async with session_factory() as db:
        sub_res = await db.execute(
            select(Submission)
            .options(selectinload(Submission.assignment))
            .where(Submission.id == submission_id)
        )
        sub = sub_res.scalar_one_or_none()
        if sub is None or sub.assignment is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="目标提交记录不存在",
            )
        if sub.assignment.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：仅作业归属教师可运行该学生的提交代码",
            )

        asg = sub.assignment
        lang_str = asg.language
        lang: ProgrammingLanguage = (
            "python" if lang_str == "python" else ("c" if lang_str == "c" else "cpp")
        )
        entry_sig = _parse_entry_signature(lang_str, asg.entry_signature)
        source_code = sub.source_code
        filename = sub.filename
        sub_uuid = sub.id

    has_expected = req.expected_output is not None
    custom_case = SandboxTestCaseSpec(
        case_id="teacher_custom",
        name="教师自定义测试样例",
        is_public=True,
        input=req.custom_input,
        expected=req.expected_output if has_expected else "",
    )

    sandbox_cfg = settings.to_sandbox_config()
    sandbox_res = await run_tests_in_sandbox(
        source_code=source_code,
        filename=filename,
        test_cases=[custom_case],
        language=lang,
        entry_signature=entry_sig,
        public_only=True,
        timeout_sec=sandbox_cfg.timeout_sec,
        sandbox_config=sandbox_cfg,
    )

    first_case = sandbox_res.case_results[0] if sandbox_res.case_results else None
    actual_val = first_case.actual if first_case is not None else None
    case_error = first_case.error if first_case is not None else None
    case_error_line = first_case.error_line if first_case is not None else None

    effective_status = sandbox_res.status
    matched_expected: bool | None = None
    if has_expected:
        matched_expected = bool(first_case.passed) if first_case is not None else False

    return TeacherCustomRunResponse(
        submission_id=sub_uuid,
        language=AssignmentLanguage(lang_str),
        status=effective_status,
        duration_ms=sandbox_res.duration_ms,
        matched_expected=matched_expected,
        actual=actual_val,
        stdout=sandbox_res.stdout,
        stderr=sandbox_res.stderr,
        error=case_error,
        error_line=case_error_line,
    )


# ==============================================================================
# 2. 接口 10：两段短事务 POST-SSE 流式初审编排
# ==============================================================================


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

        _validate_filename_matches_language(req.filename, asg.language)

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

        if effective_deadline is not None and now_utc > _ensure_utc(effective_deadline):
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

        lang: ProgrammingLanguage = (
            "python"
            if asg.language == "python"
            else ("c" if asg.language == "c" else "cpp")
        )
        policy: PolicyLevel = (
            "guided_hint" if asg.policy_level == "guided_hint" else "strict_socratic"
        )
        review_ctx = ReviewContext(
            assignment_title=asg.title,
            description_md=asg.description_md,
            language=lang,
            filename=req.filename,
            source_code=req.source_code,
            entry_signature=_parse_entry_signature(asg.language, asg.entry_signature),
            rubric_config=_parse_rubric_specs(asg.rubric_config),
            test_cases=_parse_test_cases(asg.test_cases_config),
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


async def _find_reusable_cached_review_output(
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
        _ensure_utc(cached_rep.created_at) < _ensure_utc(asg_updated_at)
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


async def _emit_cached_pipeline_events(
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

    await ReviewPipeline._emit_final_annotations_and_summary(emit, report, t0)
    updated_report = report.model_copy(update={"total_tokens": 0, "latency_ms": _ms()})
    return PipelineExecutionOutput(
        report=updated_report,
        tool_evidence=cached_output.tool_evidence,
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


async def _execute_public_training_judge(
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
    static_res = await analyze_static(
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
        await ReviewPipeline._emit_final_annotations_and_summary(emit, rep, t0)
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
    sandbox_res = await run_tests_in_sandbox(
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
    await ReviewPipeline._emit_final_annotations_and_summary(emit, rep, t0)
    return PipelineExecutionOutput(
        report=rep,
        tool_evidence=ToolEvidenceBundle(static=static_res, tests=sandbox_res),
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
                        submission_id=sub.id,
                        model_name="sandbox-judge" if prepared.is_public_training else model_name,
                        report=report,
                        tool_evidence=tool_evidence,
                        passed_ai_gate=False,
                        authoritative_pass_rate=authoritative_pass_rate,
                        pub_passed=pub_passed,
                        pub_total=pub_total,
                        hid_passed=hid_passed,
                        hid_total=hid_total,
                        created_at=now_utc,
                    )
                )
                await db.commit()
            correct_exists = None
            newer_active_exists = None
        elif prepared.is_public_training:
            correct_exists = None
            newer_active_exists = None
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
                    submission_id=sub.id,
                    model_name="sandbox-judge",
                    report=report,
                    tool_evidence=tool_evidence,
                    passed_ai_gate=is_ac,
                    authoritative_pass_rate=authoritative_pass_rate,
                    pub_passed=pub_passed,
                    pub_total=pub_total,
                    hid_passed=hid_passed,
                    hid_total=hid_total,
                    created_at=now_utc,
                )
            )
            if is_ac:
                # 若此前已有 AC 或旧待审记录，先将旧记录置为 superseded 并 flush 以释放唯一索引槽位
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
            correct_exists = next(
                (s.id for s in group_subs if s.status == SubmissionStatus.CORRECT.value),
                None,
            )
            newer_active_exists = next(
                (
                    s.id
                    for s in group_subs
                    if s.version_no > sub.version_no
                    and s.status
                    in (SubmissionStatus.PENDING_TEACHER.value, SubmissionStatus.CORRECT.value)
                ),
                None,
            )
            set_state_blocked = False
            if prepared.is_set_item and locked_set_sub is not None:
                if locked_set_sub.status in (
                    SetSubmissionStatus.PENDING_TEACHER.value,
                    SetSubmissionStatus.CORRECT.value,
                ):
                    set_state_blocked = True
                elif (
                    locked_set_sub.status == SetSubmissionStatus.RETURNED.value
                    and locked_set_sub.reviewed_at is not None
                    and _ensure_utc(sub.created_at) < _ensure_utc(locked_set_sub.reviewed_at)
                ):
                    # 套题在途评审期间已被教师打回，旧版在途提交不得晋升 ai_passed 绕过重做
                    set_state_blocked = True

            effective_passed_ai_gate = (
                raw_passed_ai_gate
                and (correct_exists is None)
                and (newer_active_exists is None)
                and (not set_state_blocked)
            )

            db.add(
                _build_review_report_orm(
                    submission_id=sub.id,
                    model_name=model_name,
                    report=report,
                    tool_evidence=tool_evidence,
                    passed_ai_gate=effective_passed_ai_gate,
                    authoritative_pass_rate=authoritative_pass_rate,
                    pub_passed=pub_passed,
                    pub_total=pub_total,
                    hid_passed=hid_passed,
                    hid_total=hid_total,
                    created_at=now_utc,
                )
            )

            if effective_passed_ai_gate:
                if prepared.is_set_item:
                    # 套题单题 AI 达标后暂存为 ai_passed（不覆盖旧 ai_passed，以保留历次最高分；
                    # 也不直接进入单题教师队列，待整组达标后由学生统一提交整套进核验台）
                    final_status = SubmissionStatus.AI_PASSED
                    if prepared.set_id is not None and locked_set_sub is None:
                        # PostgreSQL ON CONFLICT DO NOTHING 保证多标签并发达标时幂等无竞态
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
                        # 先 flush 释放部分唯一索引 uq_sub_one_pending_per_stu 槽位
                        await db.flush()
                    final_status = SubmissionStatus.PENDING_TEACHER
            elif (
                correct_exists is not None or newer_active_exists is not None or set_state_blocked
            ) and raw_passed_ai_gate:
                final_status = SubmissionStatus.SUPERSEDED
            elif gate.outcome == "failed":
                final_status = SubmissionStatus.FAILED
            else:
                final_status = SubmissionStatus.AI_REJECTED

            sub.status = final_status.value
            sub.updated_at = now_utc
            await db.commit()

    if stale_status_preserved:
        done_msg = "本次提交在评审完成前已超时中止或状态已变更，保持原状态不变且未覆盖后续提交"
    elif prepared.is_public_training:
        if effective_passed_ai_gate:
            done_msg = "AC · 全部公开与隐藏样例通过！公开日常训练直接判定通过（免教师核验）"
        elif final_status == SubmissionStatus.FAILED:
            done_msg = "沙箱评测环境暂时异常，本次未判定，请稍后重试"
        else:
            done_msg = "WA · 存在未通过的测试用例或语法/运行错误，请排查后重新评测"
    elif effective_passed_ai_gate:
        if prepared.is_set_item:
            done_msg = (
                f"全量确定性测试通过且 AI 初审建议分达标"
                f"（{report.overall_score:.1f} >= {prepared.ai_pass_threshold:.1f}），"
                "本题已标为「AI 已达标」（套题计分自动取本题历次达标最高分）。"
                "完成套题内全部题目后即可在套题页提交整组作业"
            )
        else:
            done_msg = (
                f"全量确定性测试通过且 AI 初审建议分达标"
                f"（{report.overall_score:.1f} >= {prepared.ai_pass_threshold:.1f}），"
                "已自动流转至教师人工终审队列"
            )
    elif (correct_exists is not None or newer_active_exists is not None) and raw_passed_ai_gate:
        done_msg = (
            "本题在评审期间已存在更新待审版本或已通过教师终审锁定，当前提交已归档为被覆盖版本"
        )
    elif gate.reason_code in ("short_circuited", "signature_gated"):
        done_msg = "命中前置语法/编译或入口函数签名门控（0 Token 短路），请修复后重新提交"
    elif gate.reason_code == "review_degraded":
        done_msg = (
            "AI 评审服务触发降级，未能完成完整初审校验，"
            "本次提交未通过初审并标记为 failed，请稍后重试"
        )
    elif gate.reason_code in (
        "missing_test_results",
        "sandbox_infra_error",
        "incomplete_test_results",
    ):
        done_msg = (
            "沙箱测试结果缺失或基础设施异常，无法完成确定性验证，"
            "本次提交已标记为 failed，请稍后重试"
        )
    elif gate.reason_code in (
        "sandbox_tests_failed",
        "sandbox_compile_error",
        "sandbox_timeout",
        "sandbox_oom",
        "sandbox_runtime_error",
    ):
        done_msg = (
            f"未通过确定性测试用例门槛（AI 建议分 {report.overall_score:.1f} 不可覆盖测试失败），"
            "请根据行级启发引导排查公开与隐藏边界后重新提交"
        )
    else:
        done_msg = (
            f"全量测试用例已通过，但 AI 建议分 {report.overall_score:.1f} 未达过审门槛 "
            f"({prepared.ai_pass_threshold:.1f})，请根据代码质量与启发引导优化后重新提交"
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


_BG_COMPENSATION_TASKS: set[asyncio.Task[Any]] = set()


async def _shielded_mark_failed(
    session_factory: async_sessionmaker[AsyncSession],
    submission_id: UUID,
) -> None:
    """在 AnyIO 屏蔽取消作用域与强引用任务中执行失败补偿事务（H-02），防取消打断与 GC 丢失。"""
    task = asyncio.create_task(mark_submission_failed_tx(session_factory, submission_id))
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
) -> AsyncGenerator[str, None]:
    """零数据库占库 POST-SSE 事件流异步生成器（含 15s 心跳、断连取消、短事务 2 与异常兜底）。"""
    t0 = time.perf_counter()
    seq = 0
    terminal_committed = False
    compensated = False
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
                return await _execute_public_training_judge(
                    prepared.review_context,
                    emit=_on_stage_event,
                    sandbox_config=sb_cfg,
                    t0=t0,
                )
            if cached_output is not None:
                return await _emit_cached_pipeline_events(cached_output, _on_stage_event, t0)
            return await pipeline.execute(prepared.review_context, emit=_on_stage_event)
        finally:
            await queue.put(None)

    async def _cancel_and_compensate() -> None:
        nonlocal compensated
        with anyio.CancelScope(shield=True):
            if pipeline_task is not None and not pipeline_task.done():
                pipeline_task.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.wait_for(asyncio.shield(pipeline_task), timeout=5.0)
            if not terminal_committed and not compensated:
                with contextlib.suppress(BaseException):
                    await _shielded_mark_failed(session_factory, prepared.submission_id)
                compensated = True

    try:
        try:
            cached_output = await _find_reusable_cached_review_output(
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

            elapsed_idle = time.monotonic() - last_activity
            wait_sec = min(
                SSE_POLL_INTERVAL_SEC,
                max(0.01, SSE_HEARTBEAT_INTERVAL_SEC - elapsed_idle),
            )
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=wait_sec)
            except TimeoutError:
                if (time.monotonic() - last_activity) >= SSE_HEARTBEAT_INTERVAL_SEC:
                    yield ": keep-alive\n\n"
                    last_activity = time.monotonic()
                continue

            if ev is None:
                break

            current_step = ev.step_name
            seq += 1
            student_safe_payload = _sanitize_sse_event_payload_for_student(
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
            compensated = True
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
        terminal_committed = True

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


# ==============================================================================
# 3. Lifespan 3 分钟 UTC 僵尸态回收与 60s 沙箱孤儿容器后台巡检
# ==============================================================================


async def recover_zombie_reviews(
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    max_age_sec: int | None = None,
    *,
    now_utc: datetime | None = None,
) -> int:
    """严格按 UTC 时间差批量回收超过 max_age_sec（默认 180s）的僵尸 ai_reviewing 记录。"""
    effective_age = (
        int(settings.ZOMBIE_REVIEW_TIMEOUT_SEC) if max_age_sec is None else int(max_age_sec)
    )
    ref_utc = _ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)
    cutoff = ref_utc - timedelta(seconds=effective_age)

    async with session_factory() as db:
        stmt = (
            update(Submission)
            .where(
                Submission.status == SubmissionStatus.AI_REVIEWING.value,
                Submission.created_at < cutoff,
            )
            .values(
                status=SubmissionStatus.FAILED.value,
                updated_at=ref_utc,
            )
            .returning(Submission.id)
        )
        recovered_ids = (await db.execute(stmt)).scalars().all()
        await db.commit()
        count = len(recovered_ids)

    if count > 0:
        logger.warning("已自动回收 %d 条超时僵尸 ai_reviewing 提交记录（置为 failed）", count)
    return count


async def run_periodic_maintenance_loop(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    interval_sec: float = 60.0,
    zombie_max_age_sec: int | None = None,
    orphan_max_age_sec: int | None = None,
) -> None:
    """后台定时巡检协程：周期性回收僵尸评审记录与存活超限的 educode.sandbox=true 孤儿容器。"""
    sleep_sec = max(0.05, float(interval_sec))
    effective_orphan_age = (
        int(settings.ORPHAN_CONTAINER_MAX_AGE_SEC)
        if orphan_max_age_sec is None
        else int(orphan_max_age_sec)
    )

    try:
        while True:
            await asyncio.sleep(sleep_sec)
            try:
                await recover_zombie_reviews(
                    session_factory=session_factory,
                    max_age_sec=zombie_max_age_sec,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("后台巡检回收僵尸评审记录失败: %s", exc)

            try:
                removed = await cleanup_orphan_containers(max_age_sec=effective_orphan_age)
                if removed > 0:
                    logger.warning("后台巡检已强制清理 %d 个超时沙箱孤儿容器", removed)
                removed_dirs, freed_bytes = await cleanup_stale_runtime_dirs(
                    max_age_sec=effective_orphan_age,
                    runtime_dir=settings.runtime_dir,
                )
                if removed_dirs > 0:
                    logger.warning(
                        "后台巡检已清理 %d 个过期沙箱临时目录（释放 %d 字节）",
                        removed_dirs,
                        freed_bytes,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("后台巡检清理沙箱孤儿容器与临时目录失败: %s", exc)
    except asyncio.CancelledError:
        logger.debug("后台维护巡检协程已优雅停止")
        raise
