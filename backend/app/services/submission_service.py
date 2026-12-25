"""学生提交历史列表、双版本 Unified Diff 对比与评审报告详情服务。"""

from __future__ import annotations

import copy
import difflib
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    SubmissionStatus,
    TeacherDecision,
    UserRole,
)
from app.schemas.submissions import (
    StudentReviewReportDetailResponse,
    StudentToolEvidenceDTO,
    SubmissionDiffResponse,
    SubmissionHistoryItemResponse,
    TeacherReviewReportDetailResponse,
    TeacherReviewSummaryDTO,
)
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    HiddenTestCoarseStatus,
    PublicCaseExecutionResult,
    StudentSandboxSummary,
    compute_hidden_test_status,
)


def _extract_hidden_case_tokens(
    assignment_test_cases: list[dict[str, Any]] | None,
) -> tuple[set[str], list[str], list[str]]:
    """从题目配置提取隐藏用例 ID 集合与名称列表（按长度降序，便于安全清洗）。"""
    hidden_id_set: set[str] = set()
    hidden_names: list[str] = []
    for c in assignment_test_cases or []:
        if isinstance(c, dict) and not bool(c.get("is_public", True)):
            cid = str(c.get("case_id") or "").strip()
            if cid:
                hidden_id_set.add(cid)
            cname = str(c.get("name") or "").strip()
            if cname and len(cname) >= 2:
                hidden_names.append(cname)
    hidden_ids_sorted = sorted(hidden_id_set, key=len, reverse=True)
    hidden_names_sorted = sorted(set(hidden_names), key=len, reverse=True)
    return hidden_id_set, hidden_ids_sorted, hidden_names_sorted


def _scrub_hidden_tokens(text: str, hidden_ids: list[str], hidden_names: list[str]) -> str:
    if not text or (not hidden_ids and not hidden_names):
        return text
    cleaned = text
    for cid in hidden_ids:
        cleaned = cleaned.replace(f"sandbox:{cid}", "sandbox:hidden_boundary")
        cleaned = cleaned.replace(cid, "隐藏边界用例")
    for cname in hidden_names:
        cleaned = cleaned.replace(cname, "隐藏边界用例")
    return cleaned


def _build_student_tool_evidence(
    raw_evidence: dict[str, Any] | None,
    assignment_test_cases: list[dict[str, Any]] | None,
    *,
    hidden_passed_count: int,
    hidden_total_count: int,
    public_passed_count: int,
    public_total_count: int,
) -> tuple[StudentToolEvidenceDTO, HiddenTestCoarseStatus]:
    """将数据库落库的完整工具取证投影为学生端安全 DTO：物理剥离全部隐藏用例明细与精确计数。"""
    hidden_id_set, _, _ = _extract_hidden_case_tokens(assignment_test_cases)
    effective_hidden_total = max(hidden_total_count, len(hidden_id_set))

    if not raw_evidence or not isinstance(raw_evidence, dict):
        hidden_status = compute_hidden_test_status(
            hidden_passed_count,
            effective_hidden_total,
            evaluated=False,
        )
        return StudentToolEvidenceDTO(static={}, tests=None), hidden_status

    static_block = copy.deepcopy(raw_evidence.get("static") or {})
    tests_block = raw_evidence.get("tests")
    if not isinstance(tests_block, dict):
        hidden_status = compute_hidden_test_status(
            hidden_passed_count,
            effective_hidden_total,
            evaluated=False,
        )
        return StudentToolEvidenceDTO(static=static_block, tests=None), hidden_status

    hidden_status = compute_hidden_test_status(
        hidden_passed_count,
        effective_hidden_total,
        evaluated=True,
    )

    raw_cases = tests_block.get("public_case_results")
    if raw_cases is None:
        raw_cases = tests_block.get("case_results")

    public_case_results: list[PublicCaseExecutionResult] = []
    if isinstance(raw_cases, list):
        for cr in raw_cases:
            if not isinstance(cr, dict):
                continue
            cid = str(cr.get("case_id", ""))
            is_pub = bool(cr.get("is_public", True)) and (cid not in hidden_id_set)
            if not is_pub:
                continue
            public_case_results.append(
                PublicCaseExecutionResult(
                    case_id=cid,
                    is_public=True,
                    passed=bool(cr.get("passed", False)),
                    input=cr.get("input"),
                    expected=cr.get("expected"),
                    actual=cr.get("actual"),
                    error=cr.get("error"),
                    error_line=cr.get("error_line"),
                )
            )

    student_tests = StudentSandboxSummary(
        ok=bool(tests_block.get("ok", False)),
        status=tests_block.get("status", "runtime_error"),
        duration_ms=max(0, int(tests_block.get("duration_ms", 0) or 0)),
        public_passed=max(0, int(public_passed_count)),
        public_total=max(0, int(public_total_count)),
        hidden_test_status=hidden_status,
        stdout=str(tests_block.get("stdout") or ""),
        stderr=str(tests_block.get("stderr") or ""),
        public_case_results=public_case_results,
    )
    return StudentToolEvidenceDTO(static=static_block, tests=student_tests), hidden_status


def _build_teacher_tool_evidence(
    raw_evidence: dict[str, Any] | None,
    assignment_test_cases: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """面向归属教师动态回填隐藏用例 input 与 expected（数据库存储与隐藏 actual 保持脱敏）。"""
    if not raw_evidence or not isinstance(raw_evidence, dict):
        return {}

    evidence_copy: dict[str, Any] = copy.deepcopy(raw_evidence)
    tests_block = evidence_copy.get("tests")
    if not isinstance(tests_block, dict):
        return evidence_copy

    raw_cases = tests_block.get("case_results")
    if not isinstance(raw_cases, list):
        return evidence_copy

    cfg_by_id: dict[str, dict[str, Any]] = {
        str(c["case_id"]): c
        for c in (assignment_test_cases or [])
        if isinstance(c, dict) and c.get("case_id") is not None
    }

    for cr in raw_cases:
        if not isinstance(cr, dict) or bool(cr.get("is_public", True)):
            continue
        cfg = cfg_by_id.get(str(cr.get("case_id", "")))
        if cfg is None:
            continue
        if cr.get("input") == HIDDEN_CASE_REDACTED or "input" not in cr:
            cr["input"] = copy.deepcopy(cfg.get("input"))
        if cr.get("expected") == HIDDEN_CASE_REDACTED or "expected" not in cr:
            cr["expected"] = copy.deepcopy(cfg.get("expected"))

    return evidence_copy


async def list_my_submissions(
    db: AsyncSession,
    assignment_id: UUID,
    student: User,
) -> list[SubmissionHistoryItemResponse]:
    """返回当前登录学生在该作业下的全部历史提交版本（按 version_no DESC）。"""
    asg_res = await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    asg = asg_res.scalar_one_or_none()
    if asg is None or not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在或尚未发布")

    stmt = (
        select(Submission)
        .options(
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review),
        )
        .where(
            Submission.assignment_id == assignment_id,
            Submission.student_id == student.id,
        )
        .order_by(Submission.version_no.desc())
    )
    subs = (await db.execute(stmt)).scalars().all()

    configured_hidden_total = sum(
        1
        for c in (asg.test_cases_config or [])
        if isinstance(c, dict) and not bool(c.get("is_public", True))
    )

    items: list[SubmissionHistoryItemResponse] = []
    for sub in subs:
        rep = sub.review_report
        tr = sub.teacher_review
        hidden_status: HiddenTestCoarseStatus | None = None
        if rep is not None:
            tests_evaluated = isinstance(rep.tool_evidence, dict) and (
                rep.tool_evidence.get("tests") is not None
            )
            hidden_status = compute_hidden_test_status(
                rep.hidden_passed_count,
                max(rep.hidden_total_count, configured_hidden_total),
                evaluated=tests_evaluated,
            )
        items.append(
            SubmissionHistoryItemResponse(
                id=sub.id,
                assignment_id=sub.assignment_id,
                version_no=sub.version_no,
                filename=sub.filename,
                code_sha256=sub.code_sha256.strip(),
                status=SubmissionStatus(sub.status),
                ai_score=float(rep.ai_score) if rep is not None else None,
                passed_ai_gate=rep.passed_ai_gate if rep is not None else None,
                public_passed_count=rep.public_passed_count if rep is not None else None,
                public_total_count=rep.public_total_count if rep is not None else None,
                hidden_test_status=hidden_status,
                short_circuited=rep.short_circuited if rep is not None else False,
                signature_gated=rep.signature_gated if rep is not None else False,
                is_degraded=rep.is_degraded if rep is not None else False,
                final_score=(
                    float(tr.final_score)
                    if (tr is not None and tr.final_score is not None)
                    else None
                ),
                teacher_decision=TeacherDecision(tr.decision) if tr is not None else None,
                teacher_comment=tr.teacher_comment if tr is not None else None,
                reviewed_at=tr.reviewed_at if tr is not None else None,
                created_at=sub.created_at,
                updated_at=sub.updated_at,
            )
        )
    return items


async def get_submissions_diff(
    db: AsyncSession,
    base_id: UUID,
    target_id: UUID,
    current_user: User,
) -> SubmissionDiffResponse:
    """生成同一作业两个提交版本的标准 unified_diff，越权访问返回 403。"""
    stmt = (
        select(Submission)
        .options(selectinload(Submission.assignment))
        .where(Submission.id.in_([base_id, target_id]))
    )
    rows = (await db.execute(stmt)).scalars().all()
    sub_map = {s.id: s for s in rows}

    base_sub = sub_map.get(base_id)
    target_sub = sub_map.get(target_id)
    if base_sub is None or target_sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="对比的提交记录不存在")

    if current_user.role == UserRole.STUDENT.value and (
        base_sub.student_id != current_user.id or target_sub.student_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="无权对比非本人的提交版本",
        )

    if base_sub.assignment_id != target_sub.assignment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比的两个提交版本必须属于同一道作业",
        )

    asg = base_sub.assignment
    if current_user.role == UserRole.STUDENT.value and not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在或尚未发布")
    if current_user.role == UserRole.TEACHER.value and asg.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权对比其他教师作业的提交版本",
        )

    base_norm = base_sub.source_code.replace("\r\n", "\n")
    target_norm = target_sub.source_code.replace("\r\n", "\n")
    diff_lines = list(
        difflib.unified_diff(
            base_norm.splitlines(),
            target_norm.splitlines(),
            fromfile=f"v{base_sub.version_no}/{base_sub.filename}",
            tofile=f"v{target_sub.version_no}/{target_sub.filename}",
            lineterm="",
        )
    )
    unified_diff = "\n".join(diff_lines) + ("\n" if diff_lines else "")

    return SubmissionDiffResponse(
        assignment_id=asg.id,
        language=AssignmentLanguage(asg.language),
        filename=target_sub.filename,
        base_submission_id=base_sub.id,
        base_version_no=base_sub.version_no,
        base_source_code=base_sub.source_code,
        target_submission_id=target_sub.id,
        target_version_no=target_sub.version_no,
        target_source_code=target_sub.source_code,
        unified_diff=unified_diff,
    )


async def get_submission_report_detail(
    db: AsyncSession,
    submission_id: UUID,
    current_user: User,
) -> StudentReviewReportDetailResponse | TeacherReviewReportDetailResponse:
    """查询评审报告详情：学生返回零隐藏明细与粗粒度状态 DTO，教师返回完整核验 DTO。"""
    stmt = (
        select(Submission)
        .options(
            selectinload(Submission.assignment),
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review).selectinload(TeacherReview.teacher),
        )
        .where(Submission.id == submission_id)
    )
    sub = (await db.execute(stmt)).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="提交记录不存在")

    if current_user.role == UserRole.STUDENT.value and sub.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="无权查看非本人的评审报告",
        )
    if current_user.role == UserRole.TEACHER.value and sub.assignment.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权查看其他教师作业的评审报告",
        )

    rep = sub.review_report
    if rep is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="该提交尚未生成评审报告",
        )

    asg = sub.assignment
    tr_dto: TeacherReviewSummaryDTO | None = None
    if sub.teacher_review is not None:
        tr = sub.teacher_review
        tr_dto = TeacherReviewSummaryDTO(
            id=tr.id,
            submission_id=tr.submission_id,
            teacher_id=tr.teacher_id,
            teacher_display_name=tr.teacher.display_name if tr.teacher is not None else None,
            decision=TeacherDecision(tr.decision),
            final_score=float(tr.final_score) if tr.final_score is not None else None,
            teacher_comment=tr.teacher_comment,
            reviewed_at=tr.reviewed_at,
        )

    if current_user.role == UserRole.STUDENT.value:
        _, hidden_ids, hidden_names = _extract_hidden_case_tokens(asg.test_cases_config)
        student_evidence, hidden_status = _build_student_tool_evidence(
            rep.tool_evidence,
            asg.test_cases_config,
            hidden_passed_count=rep.hidden_passed_count,
            hidden_total_count=rep.hidden_total_count,
            public_passed_count=rep.public_passed_count,
            public_total_count=rep.public_total_count,
        )
        student_guardrail: dict[str, Any] = dict(rep.guardrail_audit or {})
        if isinstance(student_guardrail.get("violations"), list):
            student_guardrail["violations"] = [
                {
                    **v,
                    "matched_excerpt": "",
                    "reason": _scrub_hidden_tokens(
                        str(v.get("reason", "")), hidden_ids, hidden_names
                    ),
                }
                if isinstance(v, dict)
                else v
                for v in student_guardrail["violations"]
            ]

        student_annotations: list[dict[str, Any]] = []
        for raw_ann in rep.annotations or []:
            if isinstance(raw_ann, dict):
                ann_copy = dict(raw_ann)
                for field in ("evidence_source", "title", "diagnosis", "socratic_hint"):
                    if isinstance(ann_copy.get(field), str):
                        ann_copy[field] = _scrub_hidden_tokens(
                            ann_copy[field], hidden_ids, hidden_names
                        )
                student_annotations.append(ann_copy)

        student_rubrics: list[dict[str, Any]] = []
        for raw_rub in rep.rubric_scores or []:
            if isinstance(raw_rub, dict):
                rub_copy = dict(raw_rub)
                if isinstance(rub_copy.get("rationale"), str):
                    rub_copy["rationale"] = _scrub_hidden_tokens(
                        rub_copy["rationale"], hidden_ids, hidden_names
                    )
                student_rubrics.append(rub_copy)

        student_summary = _scrub_hidden_tokens(
            rep.summary_markdown, hidden_ids, hidden_names
        )

        return StudentReviewReportDetailResponse(
            report_id=rep.id,
            submission_id=sub.id,
            assignment_id=sub.assignment_id,
            student_id=sub.student_id,
            version_no=sub.version_no,
            filename=sub.filename,
            language=AssignmentLanguage(asg.language),
            source_code=sub.source_code,
            code_sha256=sub.code_sha256.strip(),
            status=SubmissionStatus(sub.status),
            model_name=rep.model_name,
            ai_score=float(rep.ai_score),
            ai_pass_threshold=float(asg.ai_pass_threshold),
            passed_ai_gate=rep.passed_ai_gate,
            public_passed_count=rep.public_passed_count,
            public_total_count=rep.public_total_count,
            hidden_test_status=hidden_status,
            rubric_scores=student_rubrics,
            annotations=student_annotations,
            tool_evidence=student_evidence,
            guardrail_audit=student_guardrail,
            summary_markdown=student_summary,
            short_circuited=rep.short_circuited,
            signature_gated=rep.signature_gated,
            is_degraded=rep.is_degraded,
            total_tokens=rep.total_tokens,
            latency_ms=rep.latency_ms,
            teacher_review=tr_dto,
            created_at=rep.created_at,
        )

    teacher_evidence = _build_teacher_tool_evidence(
        rep.tool_evidence,
        asg.test_cases_config,
    )
    return TeacherReviewReportDetailResponse(
        report_id=rep.id,
        submission_id=sub.id,
        assignment_id=sub.assignment_id,
        student_id=sub.student_id,
        version_no=sub.version_no,
        filename=sub.filename,
        language=AssignmentLanguage(asg.language),
        source_code=sub.source_code,
        code_sha256=sub.code_sha256.strip(),
        status=SubmissionStatus(sub.status),
        model_name=rep.model_name,
        ai_score=float(rep.ai_score),
        ai_pass_threshold=float(asg.ai_pass_threshold),
        passed_ai_gate=rep.passed_ai_gate,
        test_pass_rate=float(rep.test_pass_rate),
        public_passed_count=rep.public_passed_count,
        public_total_count=rep.public_total_count,
        hidden_passed_count=rep.hidden_passed_count,
        hidden_total_count=rep.hidden_total_count,
        rubric_scores=rep.rubric_scores or [],
        annotations=rep.annotations or [],
        tool_evidence=teacher_evidence,
        guardrail_audit=rep.guardrail_audit or {},
        summary_markdown=rep.summary_markdown,
        short_circuited=rep.short_circuited,
        signature_gated=rep.signature_gated,
        is_degraded=rep.is_degraded,
        total_tokens=rep.total_tokens,
        latency_ms=rep.latency_ms,
        teacher_review=tr_dto,
        created_at=rep.created_at,
    )
