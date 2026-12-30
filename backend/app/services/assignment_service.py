"""作业大厅查询、详情角色隔离（学生端隐藏用例物理剔除）与教师发题管理服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
    AssignmentScope,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    UserRole,
)
from app.services._common import (
    dump_entry_signature,
    get_assignment_for_user_access,
    get_teacher_owned_assignment,
    is_public_training_assignment,
)
from app.services._common import (
    ensure_utc as _ensure_utc,
)
from app.services.analytics_helpers import (
    fetch_assignment_aggregates as _fetch_assignment_aggregates,
)
from app.services.analytics_helpers import (
    fetch_student_latest_progress as _fetch_student_latest_progress,
)
from app.services.analytics_helpers import (
    project_public_training_view,
)
from app.services.sets.domain import build_student_assignment_set_context
from review_engine.redaction import normalize_newlines


async def list_assignments_for_user(
    db: AsyncSession,
    current_user: User,
) -> list[AssignmentListItemResponse]:
    """查询作业列表（自动隔离私有题库与套题快照副本：学生仅看公开/独立已发布作业，教师仅看本人公开/独立作业）。"""
    visible_scopes = (AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value)
    stmt = (
        select(Assignment)
        .where(Assignment.scope.in_(visible_scopes))
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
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
        is_pub_train = is_public_training_assignment(asg)
        my_status, my_ai_score, my_final_score, is_locked = stu_map.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        if is_pub_train:
            pending_cnt = 0
        my_status, my_ai_score, my_final_score = project_public_training_view(
            my_status,
            my_ai_score,
            my_final_score,
            is_locked,
            is_public_training=is_pub_train,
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
                is_public_training=is_pub_train,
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
        is_public_training=is_public_training_assignment(asg),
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
    asg = await get_assignment_for_user_access(
        db,
        assignment_id,
        current_user,
        teacher_forbidden_detail="权限不足：无权查看其他教师创建的作业详情",
    )

    agg_map = await _fetch_assignment_aggregates(db, [asg.id])
    passed_cnt, participant_cnt, pending_cnt = agg_map.get(asg.id, (0, 0, 0))

    if current_user.role in (UserRole.TEACHER.value, UserRole.ADMIN.value):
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

    # 若本题为套题快照项，装配套题上下文（权重、锁定状态、历次最高 AI 达标分、同套切题导航）
    set_context, effective_deadline = await build_student_assignment_set_context(
        db, asg, current_user
    )

    is_deadline_passed = (effective_deadline is not None) and (
        datetime.now(UTC) >= _ensure_utc(effective_deadline)
    )
    raw_ref = (asg.reference_solution or "").strip()
    has_ref = bool(raw_ref)
    can_view_ref = has_ref and (is_deadline_passed or is_locked_correct)

    is_pub_train = is_public_training_assignment(asg)
    my_status, my_ai_score, my_final_score = project_public_training_view(
        my_status,
        my_ai_score,
        my_final_score,
        is_locked_correct,
        is_public_training=is_pub_train,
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
        deadline=effective_deadline,
        is_published=asg.is_published,
        is_public_training=is_pub_train,
        is_deadline_passed=is_deadline_passed,
        has_reference_solution=has_ref,
        reference_solution=asg.reference_solution if can_view_ref else None,
        passed_count=passed_cnt,
        participant_count=participant_cnt,
        my_latest_status=my_status,
        my_latest_ai_score=my_ai_score,
        my_final_score=my_final_score,
        is_locked_correct=is_locked_correct,
        set_context=set_context,
        created_at=asg.created_at,
        updated_at=asg.updated_at,
    )


def _extract_assignment_fields(
    req: AssignmentCreateRequest | AssignmentUpdateRequest,
) -> dict[str, Any]:
    return {
        "title": req.title.strip(),
        "description_md": normalize_newlines(req.description_md),
        "language": req.language.value,
        "starter_code": normalize_newlines(req.starter_code),
        "reference_solution": (
            normalize_newlines(req.reference_solution)
            if req.reference_solution and req.reference_solution.strip()
            else None
        ),
        "entry_signature": dump_entry_signature(req.entry_signature, req.language),
        "rubric_config": [r.model_dump(mode="json") for r in req.rubric_config],
        "test_cases_config": [c.model_dump(mode="json") for c in req.test_cases_config],
        "ai_pass_threshold": req.ai_pass_threshold,
        "max_score": req.max_score,
        "policy_level": req.policy_level.value,
        "deadline": _ensure_utc(req.deadline) if req.deadline is not None else None,
        "is_published": req.is_published,
    }


async def create_assignment(
    db: AsyncSession,
    teacher: User,
    req: AssignmentCreateRequest,
) -> TeacherAssignmentDetailResponse:
    """教师新建发布课程作业。"""
    now = datetime.now(UTC)
    new_asg = Assignment(
        teacher_id=teacher.id,
        created_at=now,
        updated_at=now,
        **_extract_assignment_fields(req),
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
    asg = await get_teacher_owned_assignment(
        db,
        assignment_id,
        teacher,
        forbidden_detail="权限不足：无权修改其他教师创建的作业",
    )
    if asg.scope not in (AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="私有题库与套题子题请通过对应的私有题库或作业组卷接口维护",
        )
    if asg.deadline is not None and req.deadline is None:
        has_pending = (
            await db.execute(
                select(Submission.id)
                .where(
                    Submission.assignment_id == asg.id,
                    Submission.status == SubmissionStatus.PENDING_TEACHER.value,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if has_pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该作业当前仍有待人工终审提交，请先完成核验后再切换为不设截止时间",
            )
    for key, value in _extract_assignment_fields(req).items():
        setattr(asg, key, value)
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
