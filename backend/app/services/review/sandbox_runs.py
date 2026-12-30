"""0-LLM 沙箱试运行服务（学生公开试运行、自定义输入自测、教师参考答案验题与自定义核验运行）。"""

from __future__ import annotations

import time
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import AssignmentLanguage
from app.schemas.submissions import (
    DryRunRequest,
    DryRunResponse,
    StudentCustomRunRequest,
    StudentCustomRunResponse,
)
from app.schemas.teacher import (
    TeacherCustomRunRequest,
    TeacherCustomRunResponse,
    TeacherVerifyCasesRequest,
    TeacherVerifyCasesResponse,
)
from app.services._common import get_published_assignment
from app.services.review.runtime import (
    coerce_programming_language,
    default_filename_for_language,
    get_sandbox_test_runner,
    parse_entry_signature,
    parse_test_cases,
    validate_filename_matches_language,
)
from review_engine.redaction import build_infra_error_sandbox_result
from review_engine.sandbox_runner import SANDBOX_INFRA_ERROR_MSG, SandboxRuntimeConfig
from review_engine.schemas import (
    EntrySignatureSpec,
    ProgrammingLanguage,
    SandboxTestCaseSpec,
    StaticAnalysisResult,
)
from review_engine.static_analyzer import analyze_static


async def _run_static_preflight(
    *,
    source_code: str,
    language: ProgrammingLanguage,
    entry_signature: EntrySignatureSpec | None,
    filename: str,
    sandbox_config: SandboxRuntimeConfig,
) -> StaticAnalysisResult:
    """统一执行 0-LLM 静态语法与入口签名预检。"""
    return await analyze_static(
        source_code=source_code,
        language=language,
        entry_signature=entry_signature,
        filename=filename,
        timeout_sec=float(sandbox_config.timeout_sec),
        sandbox_config=sandbox_config,
    )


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
        validate_filename_matches_language(req.filename, lang_str)

        lang = coerce_programming_language(lang_str)
        entry_sig = parse_entry_signature(lang_str, asg.entry_signature)
        test_cases = parse_test_cases(asg.test_cases_config)
        asg_uuid = asg.id

    sandbox_cfg = settings.to_sandbox_config()
    static_res = await _run_static_preflight(
        source_code=req.source_code,
        language=lang,
        entry_signature=entry_sig,
        filename=req.filename,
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

    run_sandbox = get_sandbox_test_runner()
    sandbox_res = await run_sandbox(
        source_code=req.source_code,
        filename=req.filename,
        test_cases=test_cases,
        language=lang,
        entry_signature=entry_sig,
        public_only=True,
        timeout_sec=sandbox_cfg.timeout_sec,
        sandbox_config=sandbox_cfg,
    )

    return DryRunResponse(
        assignment_id=asg_uuid,
        language=AssignmentLanguage(lang_str),
        static_check=static_res,
        sandbox_result=sandbox_res,
        short_circuited=sandbox_res.status == "compile_error",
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
        validate_filename_matches_language(req.filename, lang_str)

        lang = coerce_programming_language(lang_str)
        entry_sig = parse_entry_signature(lang_str, asg.entry_signature)
        asg_uuid = asg.id

    sandbox_cfg = settings.to_sandbox_config()
    static_res = await _run_static_preflight(
        source_code=req.source_code,
        language=lang,
        entry_signature=entry_sig,
        filename=req.filename,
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

    run_sandbox = get_sandbox_test_runner()
    sandbox_res = await run_sandbox(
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
    lang = coerce_programming_language(lang_str)
    filename = default_filename_for_language(lang)
    entry_sig = parse_entry_signature(lang_str, req.entry_signature)
    test_cases = list(req.test_cases_config)
    total_cnt = len(test_cases)

    sandbox_cfg = settings.to_sandbox_config()
    t0 = time.perf_counter()
    static_res = await _run_static_preflight(
        source_code=req.reference_solution,
        language=lang,
        entry_signature=entry_sig,
        filename=filename,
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

    run_sandbox = get_sandbox_test_runner()
    sandbox_res = await run_sandbox(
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
        lang = coerce_programming_language(lang_str)
        entry_sig = parse_entry_signature(lang_str, asg.entry_signature)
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
    run_sandbox = get_sandbox_test_runner()
    sandbox_res = await run_sandbox(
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
    matched_expected: bool | None = None
    if has_expected:
        matched_expected = bool(first_case.passed) if first_case is not None else False

    return TeacherCustomRunResponse(
        submission_id=sub_uuid,
        language=AssignmentLanguage(lang_str),
        status=sandbox_res.status,
        duration_ms=sandbox_res.duration_ms,
        matched_expected=matched_expected,
        actual=first_case.actual if first_case is not None else None,
        stdout=sandbox_res.stdout,
        stderr=sandbox_res.stderr,
        error=first_case.error if first_case is not None else None,
        error_line=first_case.error_line if first_case is not None else None,
    )
