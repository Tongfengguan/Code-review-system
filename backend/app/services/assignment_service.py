"""作业大厅查询、详情角色隔离（学生端隐藏用例物理剔除）与教师发题管理服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.submission import Submission
from app.models.user import User
from app.schemas.assignments import (
    AssignmentCreateRequest,
    AssignmentListItemResponse,
    AssignmentUpdateRequest,
    PublicTestCaseDTO,
    StudentAssignmentDetailResponse,
    TeacherAssignmentDetailResponse,
)
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    UserRole,
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _dump_entry_signature(sig: Any, language: AssignmentLanguage) -> dict[str, Any]:
    if language != AssignmentLanguage.PYTHON or not sig:
        return {}
    if hasattr(sig, "model_dump"):
        return sig.model_dump(mode="json")
    if isinstance(sig, dict):
        return dict(sig)
    return {}


async def _fetch_assignment_aggregates(
    db: AsyncSession,
    assignment_ids: list[UUID],
) -> dict[UUID, tuple[int, int, int]]:
    """批量聚合每道作业的 (passed_count, participant_count, pending_teacher_count)。"""
    if not assignment_ids:
        return {}

    stmt = (
        select(
            Submission.assignment_id,
            func.count(
                distinct(
                    case(
                        (
                            Submission.status == SubmissionStatus.CORRECT.value,
                            Submission.student_id,
                        ),
                        else_=None,
                    )
                )
            ).label("passed_count"),
            func.count(distinct(Submission.student_id)).label("participant_count"),
            func.count(
                case(
                    (Submission.status == SubmissionStatus.PENDING_TEACHER.value, 1),
                    else_=None,
                )
            ).label("pending_teacher_count"),
        )
        .where(Submission.assignment_id.in_(assignment_ids))
        .group_by(Submission.assignment_id)
    )
    rows = (await db.execute(stmt)).all()
    return {
        row.assignment_id: (
            int(row.passed_count or 0),
            int(row.participant_count or 0),
            int(row.pending_teacher_count or 0),
        )
        for row in rows
    }


async def _fetch_student_latest_progress(
    db: AsyncSession,
    student_id: UUID,
    assignment_ids: list[UUID],
) -> dict[UUID, tuple[StudentAssignmentViewStatus, float | None, float | None, bool]]:
    """批量提取当前学生在指定作业上的最新状态、AI分、终审分及通过锁定标记。"""
    if not assignment_ids:
        return {}

    stmt = (
        select(Submission)
        .options(
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review),
        )
        .where(
            Submission.student_id == student_id,
            Submission.assignment_id.in_(assignment_ids),
        )
        .order_by(Submission.assignment_id, Submission.version_no.desc())
    )
    subs = (await db.execute(stmt)).scalars().all()

    grouped: dict[UUID, list[Submission]] = {}
    for sub in subs:
        grouped.setdefault(sub.assignment_id, []).append(sub)

    progress: dict[UUID, tuple[StudentAssignmentViewStatus, float | None, float | None, bool]] = {}
    for asg_id, stu_subs in grouped.items():
        latest = stu_subs[0]
        view_status = StudentAssignmentViewStatus(latest.status)
        latest_ai_score = (
            float(latest.review_report.ai_score) if latest.review_report is not None else None
        )
        is_locked_correct = any(s.status == SubmissionStatus.CORRECT.value for s in stu_subs)

        final_score: float | None = None
        if latest.teacher_review is not None and latest.teacher_review.final_score is not None:
            final_score = float(latest.teacher_review.final_score)
        else:
            for s in stu_subs:
                if (
                    s.status == SubmissionStatus.CORRECT.value
                    and s.teacher_review is not None
                    and s.teacher_review.final_score is not None
                ):
                    final_score = float(s.teacher_review.final_score)
                    break

        progress[asg_id] = (view_status, latest_ai_score, final_score, is_locked_correct)

    return progress


async def list_assignments_for_user(
    db: AsyncSession,
    current_user: User,
) -> list[AssignmentListItemResponse]:
    """查询作业大厅列表（学生仅看已发布作业，教师仅看本人创建的作业）。"""
    stmt = select(Assignment).order_by(Assignment.created_at.desc(), Assignment.id.asc())
    if current_user.role == UserRole.STUDENT.value:
        stmt = stmt.where(Assignment.is_published.is_(True))
    elif current_user.role == UserRole.TEACHER.value:
        stmt = stmt.where(Assignment.teacher_id == current_user.id)

    assignments = (await db.execute(stmt)).scalars().all()
    asg_ids = [a.id for a in assignments]
    agg_map = await _fetch_assignment_aggregates(db, asg_ids)
    stu_map = (
        await _fetch_student_latest_progress(db, current_user.id, asg_ids)
        if current_user.role == UserRole.STUDENT.value
        else {}
    )

    items: list[AssignmentListItemResponse] = []
    for asg in assignments:
        passed_cnt, participant_cnt, pending_cnt = agg_map.get(asg.id, (0, 0, 0))
        my_status, my_ai_score, my_final_score, _ = stu_map.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        items.append(
            AssignmentListItemResponse(
                id=asg.id,
                teacher_id=asg.teacher_id,
                title=asg.title,
                language=AssignmentLanguage(asg.language),
                entry_signature=asg.entry_signature or {},
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                policy_level=AssignmentPolicyLevel(asg.policy_level),
                deadline=asg.deadline,
                is_published=asg.is_published,
                passed_count=passed_cnt,
                participant_count=participant_cnt,
                pending_teacher_count=pending_cnt,
                my_latest_status=my_status,
                my_latest_ai_score=my_ai_score,
                my_final_score=my_final_score,
                created_at=asg.created_at,
                updated_at=asg.updated_at,
            )
        )
    return items


def _build_teacher_assignment_detail(
    asg: Assignment,
    passed_count: int = 0,
    participant_count: int = 0,
    pending_teacher_count: int = 0,
) -> TeacherAssignmentDetailResponse:
    return TeacherAssignmentDetailResponse(
        id=asg.id,
        teacher_id=asg.teacher_id,
        title=asg.title,
        description_md=asg.description_md,
        language=AssignmentLanguage(asg.language),
        starter_code=asg.starter_code,
        reference_solution=asg.reference_solution,
        entry_signature=asg.entry_signature or {},
        rubric_config=asg.rubric_config or [],
        test_cases_config=asg.test_cases_config or [],
        ai_pass_threshold=float(asg.ai_pass_threshold),
        max_score=float(asg.max_score),
        policy_level=AssignmentPolicyLevel(asg.policy_level),
        deadline=asg.deadline,
        is_published=asg.is_published,
        passed_count=passed_count,
        participant_count=participant_count,
        pending_teacher_count=pending_teacher_count,
        created_at=asg.created_at,
        updated_at=asg.updated_at,
    )


async def get_assignment_detail_for_user(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
) -> StudentAssignmentDetailResponse | TeacherAssignmentDetailResponse:
    """按角色隔离返回作业详情：学生端物理剔除全部隐藏用例及其 expected，未发布返 404。"""
    res = await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    asg = res.scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在")

    if current_user.role == UserRole.STUDENT.value and not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在或尚未发布")

    agg_map = await _fetch_assignment_aggregates(db, [asg.id])
    passed_cnt, participant_cnt, pending_cnt = agg_map.get(asg.id, (0, 0, 0))

    if current_user.role == UserRole.TEACHER.value:
        if asg.teacher_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权查看其他教师创建的作业详情",
            )
        return _build_teacher_assignment_detail(
            asg,
            passed_count=passed_cnt,
            participant_count=participant_cnt,
            pending_teacher_count=pending_cnt,
        )

    # 学生端：彻底剔除所有 is_public=False 的隐藏用例与期望输出
    raw_cases = asg.test_cases_config or []
    public_cases: list[PublicTestCaseDTO] = []
    hidden_case_count = 0
    for c in raw_cases:
        if not isinstance(c, dict):
            continue
        if bool(c.get("is_public", True)):
            public_cases.append(
                PublicTestCaseDTO(
                    case_id=str(c["case_id"]),
                    name=c.get("name"),
                    is_public=True,
                    input=c.get("input"),
                    expected=c.get("expected"),
                    description=c.get("description"),
                )
            )
        else:
            hidden_case_count += 1

    stu_map = await _fetch_student_latest_progress(db, current_user.id, [asg.id])
    my_status, my_ai_score, my_final_score, is_locked_correct = stu_map.get(
        asg.id,
        (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
    )

    is_deadline_passed = (asg.deadline is not None) and (
        datetime.now(UTC) >= _ensure_utc(asg.deadline)
    )
    raw_ref = (asg.reference_solution or "").strip()
    has_ref = bool(raw_ref)
    can_view_ref = has_ref and (
        is_deadline_passed or (asg.deadline is None and is_locked_correct)
    )

    return StudentAssignmentDetailResponse(
        id=asg.id,
        teacher_id=asg.teacher_id,
        title=asg.title,
        description_md=asg.description_md,
        language=AssignmentLanguage(asg.language),
        starter_code=asg.starter_code,
        entry_signature=asg.entry_signature or {},
        rubric_config=asg.rubric_config or [],
        public_test_cases=public_cases,
        hidden_case_count=hidden_case_count,
        ai_pass_threshold=float(asg.ai_pass_threshold),
        max_score=float(asg.max_score),
        policy_level=AssignmentPolicyLevel(asg.policy_level),
        deadline=asg.deadline,
        is_published=asg.is_published,
        is_deadline_passed=is_deadline_passed,
        has_reference_solution=has_ref,
        reference_solution=asg.reference_solution if can_view_ref else None,
        passed_count=passed_cnt,
        participant_count=participant_cnt,
        my_latest_status=my_status,
        my_latest_ai_score=my_ai_score,
        my_final_score=my_final_score,
        is_locked_correct=is_locked_correct,
        created_at=asg.created_at,
        updated_at=asg.updated_at,
    )


async def create_assignment(
    db: AsyncSession,
    teacher: User,
    req: AssignmentCreateRequest,
) -> TeacherAssignmentDetailResponse:
    """教师新建发布课程作业。"""
    now = datetime.now(UTC)
    new_asg = Assignment(
        teacher_id=teacher.id,
        title=req.title.strip(),
        description_md=req.description_md,
        language=req.language.value,
        starter_code=req.starter_code,
        reference_solution=(
            req.reference_solution.replace("\r\n", "\n").replace("\r", "\n")
            if req.reference_solution and req.reference_solution.strip()
            else None
        ),
        entry_signature=_dump_entry_signature(req.entry_signature, req.language),
        rubric_config=[r.model_dump(mode="json") for r in req.rubric_config],
        test_cases_config=[c.model_dump(mode="json") for c in req.test_cases_config],
        ai_pass_threshold=req.ai_pass_threshold,
        max_score=req.max_score,
        policy_level=req.policy_level.value,
        deadline=_ensure_utc(req.deadline) if req.deadline is not None else None,
        is_published=req.is_published,
        created_at=now,
        updated_at=now,
    )
    db.add(new_asg)
    await db.commit()
    await db.refresh(new_asg)
    return _build_teacher_assignment_detail(new_asg)


async def update_assignment(
    db: AsyncSession,
    assignment_id: UUID,
    teacher: User,
    req: AssignmentUpdateRequest,
) -> TeacherAssignmentDetailResponse:
    """教师更新已有课程作业配置（严格校验当前教师为作业归属者）。"""
    res = await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    asg = res.scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标作业不存在")
    if asg.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权修改其他教师创建的作业",
        )

    asg.title = req.title.strip()
    asg.description_md = req.description_md
    asg.language = req.language.value
    asg.starter_code = req.starter_code
    asg.reference_solution = (
        req.reference_solution.replace("\r\n", "\n").replace("\r", "\n")
        if req.reference_solution and req.reference_solution.strip()
        else None
    )
    asg.entry_signature = _dump_entry_signature(req.entry_signature, req.language)
    asg.rubric_config = [r.model_dump(mode="json") for r in req.rubric_config]
    asg.test_cases_config = [c.model_dump(mode="json") for c in req.test_cases_config]
    asg.ai_pass_threshold = req.ai_pass_threshold
    asg.max_score = req.max_score
    asg.policy_level = req.policy_level.value
    asg.deadline = _ensure_utc(req.deadline) if req.deadline is not None else None
    asg.is_published = req.is_published
    asg.updated_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(asg)

    agg_map = await _fetch_assignment_aggregates(db, [asg.id])
    passed_cnt, participant_cnt, pending_cnt = agg_map.get(asg.id, (0, 0, 0))
    return _build_teacher_assignment_detail(
        asg,
        passed_count=passed_cnt,
        participant_count=participant_cnt,
        pending_teacher_count=pending_cnt,
    )
