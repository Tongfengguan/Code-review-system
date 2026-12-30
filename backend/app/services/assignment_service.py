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
from app.models.assignment_set import AssignmentSet, AssignmentSetItem, SetSubmission
from app.models.submission import Submission
from app.models.user import User
from app.schemas.assignments import (
    AssignmentCreateRequest,
    AssignmentListItemResponse,
    AssignmentUpdateRequest,
    PublicTestCaseDTO,
    StudentAssignmentDetailResponse,
    StudentAssignmentSetContextDTO,
    StudentSetSiblingNavDTO,
    TeacherAssignmentDetailResponse,
)
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    AssignmentScope,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    UserRole,
)
from app.services._common import (
    ensure_utc as _ensure_utc,
)
from app.services._common import (
    get_assignment_for_user_access,
    get_teacher_owned_assignment,
    is_public_training_assignment,
)
from review_engine.redaction import normalize_newlines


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
            my_ai_score = None
            my_final_score = None
            if is_locked:
                my_status = StudentAssignmentViewStatus.CORRECT
            elif my_status != StudentAssignmentViewStatus.UNSUBMITTED:
                my_status = StudentAssignmentViewStatus.AI_REJECTED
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

    if current_user.role == UserRole.TEACHER.value:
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
    set_context: StudentAssignmentSetContextDTO | None = None
    effective_deadline = asg.deadline
    if asg.scope == AssignmentScope.SET_ITEM.value:
        item_row = (
            await db.execute(
                select(AssignmentSetItem)
                .options(
                    selectinload(AssignmentSetItem.assignment_set)
                    .selectinload(AssignmentSet.items)
                    .selectinload(AssignmentSetItem.assignment)
                )
                .where(AssignmentSetItem.assignment_id == asg.id)
            )
        ).scalar_one_or_none()
        if item_row is not None and item_row.assignment_set is not None:
            aset = item_row.assignment_set
            effective_deadline = aset.deadline
            ss = (
                await db.execute(
                    select(SetSubmission).where(
                        SetSubmission.set_id == aset.id,
                        SetSubmission.student_id == current_user.id,
                    )
                )
            ).scalar_one_or_none()
            set_st = (
                SetSubmissionStatus(ss.status)
                if ss is not None
                else SetSubmissionStatus.IN_PROGRESS
            )
            is_set_locked = set_st in (
                SetSubmissionStatus.PENDING_TEACHER,
                SetSubmissionStatus.CORRECT,
            )
            snap_by_asg: dict[str, dict[str, Any]] = {}
            if ss is not None and isinstance(ss.item_snapshots, list):
                for entry in ss.item_snapshots:
                    if isinstance(entry, dict) and entry.get("assignment_id"):
                        snap_by_asg[str(entry["assignment_id"])] = entry

            sib_ids = [it.assignment_id for it in aset.items]
            sib_subs = list(
                (
                    await db.execute(
                        select(Submission)
                        .options(selectinload(Submission.review_report))
                        .where(
                            Submission.student_id == current_user.id,
                            Submission.assignment_id.in_(sib_ids),
                            Submission.status.in_(
                                [SubmissionStatus.AI_PASSED.value, SubmissionStatus.CORRECT.value]
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            best_score_by_asg: dict[UUID, float] = {}
            for s in sib_subs:
                if s.review_report is None:
                    continue
                sc = float(s.review_report.ai_score)
                prev_best = best_score_by_asg.get(s.assignment_id)
                if prev_best is None or sc > prev_best:
                    best_score_by_asg[s.assignment_id] = sc

            siblings_nav: list[StudentSetSiblingNavDTO] = []
            for sib in sorted(aset.items, key=lambda x: x.sort_order):
                snap = snap_by_asg.get(str(sib.assignment_id))
                sib_passed = is_set_locked or (sib.assignment_id in best_score_by_asg)
                sib_rev = (
                    set_st == SetSubmissionStatus.RETURNED
                    and not sib_passed
                    and bool(snap.get("needs_revision", False))
                    if snap
                    else False
                )
                siblings_nav.append(
                    StudentSetSiblingNavDTO(
                        assignment_id=sib.assignment_id,
                        title=sib.assignment.title,
                        weight_percent=float(sib.weight_percent),
                        is_ai_passed=sib_passed,
                        needs_revision=sib_rev,
                    )
                )

            cur_snap = snap_by_asg.get(str(asg.id))
            cur_passed = is_set_locked or (asg.id in best_score_by_asg)
            cur_best_score = (
                float(cur_snap["ai_score"])
                if (is_set_locked and cur_snap and cur_snap.get("ai_score") is not None)
                else best_score_by_asg.get(asg.id)
            )
            cur_rev = (
                set_st == SetSubmissionStatus.RETURNED
                and not cur_passed
                and bool(cur_snap.get("needs_revision", False))
                if cur_snap
                else False
            )
            set_context = StudentAssignmentSetContextDTO(
                set_id=aset.id,
                set_title=aset.title,
                weight_percent=float(item_row.weight_percent),
                set_status=set_st,
                is_set_locked=is_set_locked,
                is_ai_passed=cur_passed,
                needs_revision=cur_rev,
                best_ai_passed_score=cur_best_score,
                siblings=siblings_nav,
            )

    is_deadline_passed = (effective_deadline is not None) and (
        datetime.now(UTC) >= _ensure_utc(effective_deadline)
    )
    raw_ref = (asg.reference_solution or "").strip()
    has_ref = bool(raw_ref)
    can_view_ref = has_ref and (is_deadline_passed or is_locked_correct)

    is_pub_train = is_public_training_assignment(asg)
    if is_pub_train:
        my_ai_score = None
        my_final_score = None
        if is_locked_correct:
            my_status = StudentAssignmentViewStatus.CORRECT
        elif my_status != StudentAssignmentViewStatus.UNSUBMITTED:
            my_status = StudentAssignmentViewStatus.AI_REJECTED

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
        "description_md": req.description_md,
        "language": req.language.value,
        "starter_code": req.starter_code,
        "reference_solution": (
            normalize_newlines(req.reference_solution)
            if req.reference_solution and req.reference_solution.strip()
            else None
        ),
        "entry_signature": _dump_entry_signature(req.entry_signature, req.language),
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
