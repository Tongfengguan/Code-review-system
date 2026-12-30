"""学生端班级作业套题查询、实时加权进度计算与行锁整组提交服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
    SubmissionStatus,
)
from app.schemas.sets import (
    SetClassBriefDTO,
    StudentSetDetailResponse,
    StudentSetItemProgressDTO,
    StudentSetListItemResponse,
    StudentSetSubmitResponse,
)
from app.services._common import ensure_utc, lock_submission_group
from app.services.sets.domain import (
    compute_weighted_part,
    load_student_enrolled_class_ids,
    parse_item_snapshots,
    parse_uuid_or_none,
    pick_best_ai_passed_submission,
)


def build_student_set_progress(
    aset: AssignmentSet,
    student_class_ids: set[UUID],
    set_sub: SetSubmission | None,
    subs_by_asg: dict[UUID, list[Submission]],
) -> StudentSetDetailResponse:
    """纯内存计算学生单套作业的各题达标进度、加权总分与整组提交门控。"""
    now = datetime.now(UTC)
    is_deadline_passed = aset.deadline is not None and now > ensure_utc(aset.deadline)
    set_status = (
        SetSubmissionStatus(set_sub.status)
        if set_sub is not None
        else SetSubmissionStatus.IN_PROGRESS
    )
    attempt_count = set_sub.attempt_count if set_sub is not None else 0

    matched_classes = [
        SetClassBriefDTO(
            id=lk.course_class.id,
            name=lk.course_class.name,
            class_code=lk.course_class.class_code,
        )
        for lk in sorted(aset.class_links, key=lambda x: x.course_class.name)
        if lk.class_id in student_class_ids
    ]

    snap_by_asg = parse_item_snapshots(set_sub.item_snapshots if set_sub is not None else None)
    is_locked_view = set_status in (
        SetSubmissionStatus.PENDING_TEACHER,
        SetSubmissionStatus.CORRECT,
    )

    items_dto: list[StudentSetItemProgressDTO] = []
    ai_passed_count = 0
    raw_ai_weighted_total = 0.0
    missing_requirements: list[str] = []

    sorted_items = sorted(aset.items, key=lambda x: x.sort_order)
    for idx, it in enumerate(sorted_items, start=1):
        asg = it.assignment
        item_subs = subs_by_asg.get(asg.id, [])
        latest_sub = max(item_subs, key=lambda s: s.version_no) if item_subs else None
        best_sub = pick_best_ai_passed_submission(item_subs)
        snap = snap_by_asg.get(str(asg.id))

        needs_revision = (
            set_status == SetSubmissionStatus.RETURNED and bool(snap.needs_revision)
            if snap is not None
            else False
        )

        # 若整套已提交待终审或已通过，以冻结快照为准；否则以当前最高 AI 达标提交为准
        if is_locked_view and snap is not None:
            best_ai_score: float | None = float(snap.ai_score)
            best_sub_id = parse_uuid_or_none(snap.submission_id)
            best_ver = snap.version_no
            is_passed = True
            item_final_score = snap.final_score
            needs_revision = False
        elif best_sub is not None and best_sub.review_report is not None:
            best_ai_score = float(best_sub.review_report.ai_score)
            best_sub_id = best_sub.id
            best_ver = best_sub.version_no
            is_passed = True
            # 若曾经标记需修改但现在已经重新跑出新的 ai_passed，自动消除需修改标记
            needs_revision = False
            item_final_score = None
        else:
            best_ai_score = None
            best_sub_id = None
            best_ver = None
            is_passed = False
            item_final_score = None

        weighted_ai = (
            round(
                compute_weighted_part(
                    best_ai_score,
                    float(asg.max_score),
                    float(it.weight_percent),
                ),
                2,
            )
            if (is_passed and best_ai_score is not None)
            else 0.0
        )
        if is_passed and best_ai_score is not None:
            ai_passed_count += 1
            raw_ai_weighted_total += compute_weighted_part(
                best_ai_score,
                float(asg.max_score),
                float(it.weight_percent),
            )
        elif needs_revision:
            missing_requirements.append(
                f"第 {idx} 题《{asg.title}》已被教师打回，需修改并重新通过 AI 初审"
            )
        elif latest_sub is None:
            missing_requirements.append(f"第 {idx} 题《{asg.title}》尚未完成提交")
        else:
            missing_requirements.append(
                f"第 {idx} 题《{asg.title}》尚未达到 AI 评分要求"
                f"（需全部用例通过且 ≥ {float(asg.ai_pass_threshold):.0f} 分）"
            )

        weighted_final = (
            round(
                compute_weighted_part(
                    item_final_score, float(asg.max_score), float(it.weight_percent)
                ),
                2,
            )
            if item_final_score is not None
            else None
        )

        latest_status = (
            StudentAssignmentViewStatus(latest_sub.status)
            if latest_sub is not None
            else StudentAssignmentViewStatus.UNSUBMITTED
        )
        latest_ai_score = (
            float(latest_sub.review_report.ai_score)
            if (latest_sub is not None and latest_sub.review_report is not None)
            else None
        )

        items_dto.append(
            StudentSetItemProgressDTO(
                set_item_id=it.id,
                assignment_id=asg.id,
                title=asg.title,
                language=AssignmentLanguage(asg.language),
                entry_signature=asg.entry_signature or {},
                weight_percent=float(it.weight_percent),
                sort_order=it.sort_order,
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                is_ai_passed=is_passed,
                needs_revision=needs_revision,
                best_submission_id=best_sub_id,
                best_version_no=best_ver,
                best_ai_score=best_ai_score,
                weighted_ai_score=weighted_ai,
                final_score=item_final_score,
                weighted_final_score=weighted_final,
                latest_status=latest_status,
                latest_ai_score=latest_ai_score,
                attempt_count=len(item_subs),
            )
        )

    current_ai_weighted_score = round(min(100.0, max(0.0, raw_ai_weighted_total)), 2)
    if is_locked_view and set_sub is not None and set_sub.ai_weighted_score is not None:
        current_ai_weighted_score = float(set_sub.ai_weighted_score)

    can_submit = (
        len(sorted_items) > 0
        and ai_passed_count == len(sorted_items)
        and set_status in (SetSubmissionStatus.IN_PROGRESS, SetSubmissionStatus.RETURNED)
        and not is_deadline_passed
    )
    if is_deadline_passed and set_status in (
        SetSubmissionStatus.IN_PROGRESS,
        SetSubmissionStatus.RETURNED,
    ):
        missing_requirements.insert(0, "已超过套题截止时间，无法再提交整组作业")

    return StudentSetDetailResponse(
        id=aset.id,
        title=aset.title,
        description_md=aset.description_md,
        teacher_display_name=aset.teacher.display_name if aset.teacher else "任课教师",
        classes=matched_classes,
        deadline=aset.deadline,
        is_deadline_passed=is_deadline_passed,
        status=set_status,
        attempt_count=attempt_count,
        item_count=len(sorted_items),
        ai_passed_count=ai_passed_count,
        current_ai_weighted_score=current_ai_weighted_score,
        submitted_ai_weighted_score=(
            float(set_sub.ai_weighted_score)
            if (set_sub is not None and set_sub.ai_weighted_score is not None)
            else None
        ),
        final_weighted_score=(
            float(set_sub.final_weighted_score)
            if (set_sub is not None and set_sub.final_weighted_score is not None)
            else None
        ),
        can_submit=can_submit,
        missing_requirements=missing_requirements,
        teacher_comment=set_sub.teacher_comment if set_sub is not None else "",
        submitted_at=set_sub.submitted_at if set_sub is not None else None,
        reviewed_at=set_sub.reviewed_at if set_sub is not None else None,
        items=items_dto,
    )


async def _load_student_subs_by_asg(
    db: AsyncSession,
    student_id: UUID,
    asg_ids: list[UUID],
) -> dict[UUID, list[Submission]]:
    if not asg_ids:
        return {}
    all_subs = list(
        (
            await db.execute(
                select(Submission)
                .options(
                    defer(Submission.source_code),
                    selectinload(Submission.review_report).defer(ReviewReport.tool_evidence),
                    selectinload(Submission.review_report).defer(ReviewReport.annotations),
                    selectinload(Submission.review_report).defer(ReviewReport.summary_markdown),
                )
                .where(
                    Submission.student_id == student_id,
                    Submission.assignment_id.in_(asg_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    subs_by_asg: dict[UUID, list[Submission]] = {}
    for sub in all_subs:
        subs_by_asg.setdefault(sub.assignment_id, []).append(sub)
    return subs_by_asg


async def list_student_sets(
    db: AsyncSession,
    student: User,
) -> list[StudentSetListItemResponse]:
    """查询学生所在班级收到的全部已发布作业套题（按套题去重，展示实时进度与加权总分）。"""
    student_class_ids = await load_student_enrolled_class_ids(db, student.id)
    if not student_class_ids:
        return []

    stmt = (
        select(AssignmentSet)
        .join(AssignmentSetClass, AssignmentSet.id == AssignmentSetClass.set_id)
        .options(
            selectinload(AssignmentSet.teacher),
            selectinload(AssignmentSet.class_links).selectinload(AssignmentSetClass.course_class),
            selectinload(AssignmentSet.items).selectinload(AssignmentSetItem.assignment),
        )
        .where(
            AssignmentSet.is_published.is_(True),
            AssignmentSetClass.class_id.in_(student_class_ids),
        )
        .order_by(AssignmentSet.created_at.desc(), AssignmentSet.id.asc())
    )
    sets = list((await db.execute(stmt)).scalars().unique().all())
    if not sets:
        return []

    set_ids = [s.id for s in sets]
    asg_ids = [it.assignment_id for s in sets for it in s.items]

    set_subs = list(
        (
            await db.execute(
                select(SetSubmission).where(
                    SetSubmission.student_id == student.id,
                    SetSubmission.set_id.in_(set_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    set_sub_map = {ss.set_id: ss for ss in set_subs}
    subs_by_asg = await _load_student_subs_by_asg(db, student.id, asg_ids)

    items_out: list[StudentSetListItemResponse] = []
    for aset in sets:
        detail = build_student_set_progress(
            aset,
            student_class_ids,
            set_sub_map.get(aset.id),
            subs_by_asg,
        )
        items_out.append(
            StudentSetListItemResponse(
                id=detail.id,
                title=detail.title,
                description_md=detail.description_md,
                teacher_display_name=detail.teacher_display_name,
                classes=detail.classes,
                deadline=detail.deadline,
                is_deadline_passed=detail.is_deadline_passed,
                item_count=detail.item_count,
                ai_passed_count=detail.ai_passed_count,
                status=detail.status,
                current_ai_weighted_score=detail.current_ai_weighted_score,
                final_weighted_score=detail.final_weighted_score,
                can_submit=detail.can_submit,
                submitted_at=detail.submitted_at,
                reviewed_at=detail.reviewed_at,
                created_at=aset.created_at,
                updated_at=aset.updated_at,
            )
        )
    return items_out


async def get_student_set_detail(
    db: AsyncSession,
    set_id: UUID,
    student: User,
) -> StudentSetDetailResponse:
    """学生查看套题详情（严格校验该生所属班级与套题发布范围匹配）。"""
    student_class_ids = await load_student_enrolled_class_ids(db, student.id)
    stmt = (
        select(AssignmentSet)
        .options(
            selectinload(AssignmentSet.teacher),
            selectinload(AssignmentSet.class_links).selectinload(AssignmentSetClass.course_class),
            selectinload(AssignmentSet.items).selectinload(AssignmentSetItem.assignment),
        )
        .where(
            AssignmentSet.id == set_id,
            AssignmentSet.is_published.is_(True),
        )
    )
    aset = (await db.execute(stmt)).scalar_one_or_none()
    if aset is None or not any(lk.class_id in student_class_ids for lk in aset.class_links):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="目标作业套题不存在或未向你所在的班级发布",
        )

    set_sub = (
        await db.execute(
            select(SetSubmission).where(
                SetSubmission.set_id == aset.id,
                SetSubmission.student_id == student.id,
            )
        )
    ).scalar_one_or_none()
    subs_by_asg = await _load_student_subs_by_asg(
        db, student.id, [it.assignment_id for it in aset.items]
    )

    return build_student_set_progress(aset, student_class_ids, set_sub, subs_by_asg)


async def submit_student_set(
    db: AsyncSession,
    set_id: UUID,
    student: User,
) -> StudentSetSubmitResponse:
    """学生提交整组作业：行锁强校验全题 AI 达标，取历史最高分计算加权总分并送入教师核验台。"""
    student_class_ids = await load_student_enrolled_class_ids(db, student.id)
    stmt = (
        select(AssignmentSet)
        .options(
            selectinload(AssignmentSet.class_links),
            selectinload(AssignmentSet.items).selectinload(AssignmentSetItem.assignment),
        )
        .where(
            AssignmentSet.id == set_id,
            AssignmentSet.is_published.is_(True),
        )
    )
    aset = (await db.execute(stmt)).scalar_one_or_none()
    if aset is None or not any(lk.class_id in student_class_ids for lk in aset.class_links):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="目标作业套题不存在或未向你所在的班级发布",
        )

    now = datetime.now(UTC)
    if aset.deadline is not None and now > ensure_utc(aset.deadline):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="已超过套题截止时间，无法提交整组作业",
        )

    sorted_items = sorted(aset.items, key=lambda x: x.sort_order)
    if not sorted_items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该作业套题尚未配置题目",
        )

    # 先锁定已有 set_submission 行，再按固定 assignment_id 升序加组级行锁（杜绝 AB-BA 死锁）
    set_sub = (
        await db.execute(
            select(SetSubmission)
            .where(
                SetSubmission.set_id == aset.id,
                SetSubmission.student_id == student.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if set_sub is not None and set_sub.status == SetSubmissionStatus.PENDING_TEACHER.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该套作业已提交并处于待教师终审状态，请勿重复提交",
        )
    if set_sub is not None and set_sub.status == SetSubmissionStatus.CORRECT.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该套作业已通过教师终审，不可重复提交",
        )

    asg_ids_ordered = sorted([it.assignment_id for it in sorted_items])
    locked_subs_by_asg: dict[UUID, list[Submission]] = {}
    for asg_id in asg_ids_ordered:
        locked_subs_by_asg[asg_id] = await lock_submission_group(
            db, asg_id, student.id, populate_existing=True
        )

    # 拦截套题内仍在途执行的 ai_reviewing 提交，防止与整组冻结产生状态机竞态（H-03）
    reviewing_titles = [
        it.assignment.title
        for it in sorted_items
        if any(
            s.status == SubmissionStatus.AI_REVIEWING.value
            for s in locked_subs_by_asg.get(it.assignment_id, [])
        )
    ]
    if reviewing_titles:
        titles_str = "、".join(reviewing_titles)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"以下题目正在进行 AI 初审，请待评审结束后再整组提交：{titles_str}",
        )

    if set_sub is None:
        set_sub = SetSubmission(
            set_id=aset.id,
            student_id=student.id,
            status=SetSubmissionStatus.IN_PROGRESS.value,
            attempt_count=0,
            item_snapshots=[],
            teacher_comment="",
            created_at=now,
            updated_at=now,
        )
        db.add(set_sub)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="整组提交发生并发冲突，请刷新后重试",
            ) from exc

    all_sub_ids = [s.id for grp in locked_subs_by_asg.values() for s in grp]
    subs_with_rep_map: dict[UUID, Submission] = {}
    if all_sub_ids:
        loaded_subs = list(
            (
                await db.execute(
                    select(Submission)
                    .options(
                        defer(Submission.source_code),
                        selectinload(Submission.review_report).defer(ReviewReport.tool_evidence),
                        selectinload(Submission.review_report).defer(ReviewReport.annotations),
                        selectinload(Submission.review_report).defer(ReviewReport.summary_markdown),
                    )
                    .where(Submission.id.in_(all_sub_ids))
                )
            )
            .scalars()
            .all()
        )
        subs_with_rep_map = {s.id: s for s in loaded_subs}

    missing_titles: list[str] = []
    snapshots: list[dict[str, Any]] = []
    raw_weighted_sum = 0.0

    for it in sorted_items:
        asg = it.assignment
        grp = [subs_with_rep_map.get(s.id, s) for s in locked_subs_by_asg.get(asg.id, [])]
        best = pick_best_ai_passed_submission(grp)
        if best is None or best.review_report is None:
            missing_titles.append(asg.title)
            continue

        ai_score = float(best.review_report.ai_score)
        if ai_score < float(asg.ai_pass_threshold):
            missing_titles.append(asg.title)
            continue

        raw_part = compute_weighted_part(ai_score, float(asg.max_score), float(it.weight_percent))
        raw_weighted_sum += raw_part
        snapshots.append(
            {
                "set_item_id": str(it.id),
                "assignment_id": str(asg.id),
                "title": asg.title,
                "weight_percent": float(it.weight_percent),
                "max_score": float(asg.max_score),
                "submission_id": str(best.id),
                "version_no": best.version_no,
                "ai_score": ai_score,
                "final_score": None,
                "needs_revision": False,
            }
        )

    if missing_titles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "尚未满足整组提交条件，以下题目未完成或 AI 评分未达到要求："
                + "、".join(missing_titles)
            ),
        )

    ai_weighted_total = round(min(100.0, max(0.0, raw_weighted_sum)), 2)
    set_sub.status = SetSubmissionStatus.PENDING_TEACHER.value
    set_sub.attempt_count = int(set_sub.attempt_count or 0) + 1
    set_sub.ai_weighted_score = ai_weighted_total
    set_sub.final_weighted_score = None
    set_sub.item_snapshots = snapshots
    set_sub.submitted_at = now
    set_sub.updated_at = now

    await db.commit()
    await db.refresh(set_sub)

    return StudentSetSubmitResponse(
        set_submission_id=set_sub.id,
        set_id=aset.id,
        status=SetSubmissionStatus(set_sub.status),
        attempt_count=set_sub.attempt_count,
        ai_weighted_score=float(set_sub.ai_weighted_score or 0.0),
        submitted_at=set_sub.submitted_at or now,
        message=f"整组作业已提交教师人工核验台，AI 历史最高分加权总分 {ai_weighted_total:.2f} 分",
    )
