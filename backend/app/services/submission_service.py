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
from app.services._common import (
    compute_report_hidden_status,
    get_published_assignment,
    is_public_training_assignment,
)
from review_engine.redaction import (
    collect_hidden_case_tokens,
    normalize_newlines,
    project_student_sandbox_summary,
    scrub_annotation_dict,
    scrub_hidden_text,
    scrub_violation_dicts,
)
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    HiddenTestCoarseStatus,
    compute_hidden_test_status,
)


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
    hidden_id_set, _, _ = collect_hidden_case_tokens(assignment_test_cases)
    effective_hidden_total = max(hidden_total_count, len(hidden_id_set))

    if not raw_evidence or not isinstance(raw_evidence, dict):
        hidden_status = compute_hidden_test_status(
            hidden_passed_count, effective_hidden_total, evaluated=False
        )
        return StudentToolEvidenceDTO(static={}, tests=None), hidden_status

    static_block = copy.deepcopy(raw_evidence.get("static") or {})
    tests_block = raw_evidence.get("tests")
    if not isinstance(tests_block, dict):
        hidden_status = compute_hidden_test_status(
            hidden_passed_count, effective_hidden_total, evaluated=False
        )
        return StudentToolEvidenceDTO(static=static_block, tests=None), hidden_status

    hidden_status = compute_hidden_test_status(
        hidden_passed_count, effective_hidden_total, evaluated=True
    )
    student_tests = project_student_sandbox_summary(
        tests_block,
        assignment_test_cases,
        public_passed_override=public_passed_count,
        public_total_override=public_total_count,
        hidden_status_override=hidden_status,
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
    asg = await get_published_assignment(db, assignment_id, student=student)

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

    items: list[SubmissionHistoryItemResponse] = []
    for sub in subs:
        rep = sub.review_report
        tr = sub.teacher_review
        hidden_status = compute_report_hidden_status(rep, asg) if rep is not None else None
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

    base_norm = normalize_newlines(base_sub.source_code)
    target_norm = normalize_newlines(target_sub.source_code)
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

    common_fields: dict[str, Any] = {
        "report_id": rep.id,
        "submission_id": sub.id,
        "assignment_id": sub.assignment_id,
        "student_id": sub.student_id,
        "version_no": sub.version_no,
        "filename": sub.filename,
        "language": AssignmentLanguage(asg.language),
        "is_public_training": is_public_training_assignment(asg),
        "source_code": sub.source_code,
        "code_sha256": sub.code_sha256.strip(),
        "status": SubmissionStatus(sub.status),
        "model_name": rep.model_name,
        "ai_score": float(rep.ai_score),
        "ai_pass_threshold": float(asg.ai_pass_threshold),
        "passed_ai_gate": rep.passed_ai_gate,
        "public_passed_count": rep.public_passed_count,
        "public_total_count": rep.public_total_count,
        "short_circuited": rep.short_circuited,
        "signature_gated": rep.signature_gated,
        "is_degraded": rep.is_degraded,
        "total_tokens": rep.total_tokens,
        "latency_ms": rep.latency_ms,
        "teacher_review": tr_dto,
        "created_at": rep.created_at,
    }

    if current_user.role == UserRole.STUDENT.value:
        _, hidden_ids, hidden_names = collect_hidden_case_tokens(asg.test_cases_config)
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
            student_guardrail["violations"] = scrub_violation_dicts(
                student_guardrail["violations"], hidden_ids, hidden_names
            )

        student_annotations = [
            scrub_annotation_dict(raw_ann, hidden_ids, hidden_names)
            for raw_ann in (rep.annotations or [])
            if isinstance(raw_ann, dict)
        ]
        student_rubrics = [
            {
                **raw_rub,
                **(
                    {"rationale": scrub_hidden_text(raw_rub["rationale"], hidden_ids, hidden_names)}
                    if isinstance(raw_rub.get("rationale"), str)
                    else {}
                ),
            }
            for raw_rub in (rep.rubric_scores or [])
            if isinstance(raw_rub, dict)
        ]

        return StudentReviewReportDetailResponse(
            **common_fields,
            hidden_test_status=hidden_status,
            rubric_scores=student_rubrics,
            annotations=student_annotations,
            tool_evidence=student_evidence,
            guardrail_audit=student_guardrail,
            summary_markdown=scrub_hidden_text(rep.summary_markdown, hidden_ids, hidden_names),
        )

    if current_user.role in (UserRole.TEACHER.value, UserRole.ADMIN.value):
        teacher_evidence = _build_teacher_tool_evidence(rep.tool_evidence, asg.test_cases_config)
        return TeacherReviewReportDetailResponse(
            **common_fields,
            test_pass_rate=float(rep.test_pass_rate),
            hidden_passed_count=rep.hidden_passed_count,
            hidden_total_count=rep.hidden_total_count,
            rubric_scores=rep.rubric_scores or [],
            annotations=rep.annotations or [],
            tool_evidence=teacher_evidence,
            guardrail_audit=rep.guardrail_audit or {},
            summary_markdown=rep.summary_markdown,
        )

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="权限不足：当前角色无权查看评审报告详情",
    )
