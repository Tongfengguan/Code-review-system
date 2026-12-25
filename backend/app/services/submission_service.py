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
    ReviewReportDetailResponse,
    SubmissionDiffResponse,
    SubmissionHistoryItemResponse,
    TeacherReviewSummaryDTO,
)
from review_engine.schemas import HIDDEN_CASE_REDACTED


def _sanitize_tool_evidence_for_student(
    raw_evidence: dict[str, Any] | None,
    assignment_test_cases: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """二次纵深脱敏：确保学生视角隐藏用例输入输出均为 [HIDDEN_CASE_REDACTED]。"""
    if not raw_evidence or not isinstance(raw_evidence, dict):
        return {}

    hidden_case_ids: set[str] = set()
    for c in assignment_test_cases or []:
        if isinstance(c, dict) and not bool(c.get("is_public", True)):
            cid = c.get("case_id")
            if cid is not None:
                hidden_case_ids.add(str(cid))

    evidence = copy.deepcopy(raw_evidence)
    tests_block = evidence.get("tests")
    if isinstance(tests_block, dict):
        case_results = tests_block.get("case_results")
        if isinstance(case_results, list):
            for cr in case_results:
                if not isinstance(cr, dict):
                    continue
                cid = str(cr.get("case_id", ""))
                is_pub = bool(cr.get("is_public", True)) and (cid not in hidden_case_ids)
                if not is_pub:
                    cr["is_public"] = False
                    cr["input"] = HIDDEN_CASE_REDACTED
                    cr["expected"] = HIDDEN_CASE_REDACTED
                    cr["actual"] = HIDDEN_CASE_REDACTED
    return evidence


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

    items: list[SubmissionHistoryItemResponse] = []
    for sub in subs:
        rep = sub.review_report
        tr = sub.teacher_review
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
                test_pass_rate=float(rep.test_pass_rate) if rep is not None else None,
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
) -> ReviewReportDetailResponse:
    """查询完整 AI 初审与教师终审报告详情（越权返 403，学生端二次脱敏隐藏用例）。"""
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

    rep = sub.review_report
    if rep is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="该提交尚未生成评审报告",
        )

    asg = sub.assignment
    is_student_view = current_user.role == UserRole.STUDENT.value
    tool_evidence: dict[str, Any] = (
        _sanitize_tool_evidence_for_student(rep.tool_evidence, asg.test_cases_config)
        if is_student_view
        else (rep.tool_evidence or {})
    )
    guardrail_audit: dict[str, Any] = dict(rep.guardrail_audit or {})
    if is_student_view and isinstance(guardrail_audit.get("violations"), list):
        # matched_excerpt 可能包含护栏拦截下的疑似泄题原文，学生视角一律置空
        guardrail_audit["violations"] = [
            {**v, "matched_excerpt": ""} if isinstance(v, dict) else v
            for v in guardrail_audit["violations"]
        ]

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

    return ReviewReportDetailResponse(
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
        tool_evidence=tool_evidence,
        guardrail_audit=guardrail_audit,
        summary_markdown=rep.summary_markdown,
        short_circuited=rep.short_circuited,
        signature_gated=rep.signature_gated,
        is_degraded=rep.is_degraded,
        total_tokens=rep.total_tokens,
        latency_ms=rep.latency_ms,
        teacher_review=tr_dto,
        created_at=rep.created_at,
    )
