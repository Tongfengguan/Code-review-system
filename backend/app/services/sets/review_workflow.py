"""教师端人工核验台：套题整组核验队列、详情与行锁终审裁决服务。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    SetSubmissionStatus,
    SubmissionStatus,
    TeacherDecision,
)
from app.schemas.sets import (
    TeacherSetReviewDecisionRequest,
    TeacherSetReviewDecisionResponse,
    TeacherSetReviewDetailResponse,
    TeacherSetReviewItemDetailDTO,
    TeacherSetReviewQueueItemDTO,
    TeacherSetReviewQueueResponse,
)
from app.services._common import get_teacher_owned_class, lock_submission_group
from app.services.sets.domain import (
    compute_weighted_part,
    load_student_class_names_for_sets,
    parse_item_snapshots,
    parse_uuid_or_none,
)

logger = logging.getLogger(__name__)


async def list_teacher_set_review_queue(
    db: AsyncSession,
    teacher: User,
    *,
    class_id: UUID | None = None,
    set_id: UUID | None = None,
    status_param: str | None = SetSubmissionStatus.PENDING_TEACHER.value,
    page: int = 1,
    page_size: int = 20,
) -> TeacherSetReviewQueueResponse:
    """分页拉取教师套题整组人工核验队列（支持按班级、套题与状态筛选）。"""
    base_filters: list[Any] = [AssignmentSet.teacher_id == teacher.id]

    if set_id is not None:
        aset = (
            await db.execute(select(AssignmentSet).where(AssignmentSet.id == set_id))
        ).scalar_one_or_none()
        if aset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标套题不存在")
        if aset.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权查看其他教师套题的核验队列",
            )
        base_filters.append(SetSubmission.set_id == set_id)

    if class_id is not None:
        await get_teacher_owned_class(
            db,
            class_id,
            teacher,
            forbidden_detail="权限不足：无权查看其他教师班级的核验队列",
        )
        stu_subq = select(ClassStudent.student_id).where(ClassStudent.class_id == class_id)
        set_subq = select(AssignmentSetClass.set_id).where(AssignmentSetClass.class_id == class_id)
        base_filters.append(SetSubmission.student_id.in_(stu_subq))
        base_filters.append(SetSubmission.set_id.in_(set_subq))

    filters = [*base_filters, SetSubmission.status != SetSubmissionStatus.IN_PROGRESS.value]
    clean_status = (status_param or "").strip()
    if not clean_status or clean_status == "all":
        pass
    elif clean_status == "reviewed":
        filters.append(
            SetSubmission.status.in_(
                [SetSubmissionStatus.CORRECT.value, SetSubmissionStatus.RETURNED.value]
            )
        )
    else:
        try:
            enum_st = SetSubmissionStatus(clean_status)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"非法的套题核验状态筛选值: {clean_status}",
            ) from exc
        filters.append(SetSubmission.status == enum_st.value)

    total = int(
        (
            await db.execute(
                select(func.count(SetSubmission.id))
                .join(AssignmentSet, SetSubmission.set_id == AssignmentSet.id)
                .where(*filters)
            )
        ).scalar_one()
        or 0
    )

    pending_filters = [
        *base_filters,
        SetSubmission.status == SetSubmissionStatus.PENDING_TEACHER.value,
    ]
    pending_total = int(
        (
            await db.execute(
                select(func.count(SetSubmission.id))
                .join(AssignmentSet, SetSubmission.set_id == AssignmentSet.id)
                .where(*pending_filters)
            )
        ).scalar_one()
        or 0
    )

    page_rows = list(
        (
            await db.execute(
                select(SetSubmission)
                .join(AssignmentSet, SetSubmission.set_id == AssignmentSet.id)
                .options(
                    selectinload(SetSubmission.assignment_set).selectinload(AssignmentSet.items),
                    selectinload(SetSubmission.student),
                )
                .where(*filters)
                .order_by(SetSubmission.submitted_at.asc().nulls_last(), SetSubmission.id.asc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )

    cls_names_map = await load_student_class_names_for_sets(
        db,
        teacher.id,
        {r.student_id for r in page_rows},
    )

    items_out = [
        TeacherSetReviewQueueItemDTO(
            set_submission_id=r.id,
            set_id=r.set_id,
            set_title=r.assignment_set.title,
            student_id=r.student_id,
            student_display_name=r.student.display_name,
            student_no=r.student.student_no,
            class_names=cls_names_map.get((r.set_id, r.student_id), []),
            status=SetSubmissionStatus(r.status),
            attempt_count=r.attempt_count,
            item_count=len(r.assignment_set.items),
            ai_weighted_score=float(r.ai_weighted_score or 0.0),
            final_weighted_score=(
                float(r.final_weighted_score) if r.final_weighted_score is not None else None
            ),
            teacher_comment=r.teacher_comment,
            submitted_at=r.submitted_at,
            reviewed_at=r.reviewed_at,
        )
        for r in page_rows
    ]

    return TeacherSetReviewQueueResponse(
        total=total,
        page=page,
        page_size=page_size,
        pending_total_count=pending_total,
        items=items_out,
    )


async def get_teacher_set_review_detail(
    db: AsyncSession,
    set_submission_id: UUID,
    teacher: User,
) -> TeacherSetReviewDetailResponse:
    """获取整套提交核验工作台详情（含各题权重、绑定提交 ID 与上一版本 Diff ID）。"""
    ss = (
        await db.execute(
            select(SetSubmission)
            .options(
                selectinload(SetSubmission.assignment_set)
                .selectinload(AssignmentSet.items)
                .selectinload(AssignmentSetItem.assignment),
                selectinload(SetSubmission.student),
            )
            .where(SetSubmission.id == set_submission_id)
        )
    ).scalar_one_or_none()
    if ss is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="目标整组提交记录不存在",
        )
    if ss.assignment_set.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权查看其他教师套题的核验详情",
        )

    cls_names_map = await load_student_class_names_for_sets(db, teacher.id, {ss.student_id})
    snap_by_asg = parse_item_snapshots(ss.item_snapshots)

    sub_version_pairs: list[tuple[UUID, int]] = []
    for it in ss.assignment_set.items:
        snap = snap_by_asg.get(str(it.assignment_id))
        if snap is not None and snap.version_no is not None and snap.version_no > 1:
            sub_version_pairs.append((it.assignment_id, snap.version_no))

    prev_map: dict[UUID, UUID] = {}
    if sub_version_pairs:
        clauses = [
            and_(
                Submission.assignment_id == aid,
                Submission.student_id == ss.student_id,
                Submission.version_no < ver,
            )
            for aid, ver in sub_version_pairs
        ]
        prev_rows = (
            await db.execute(
                select(Submission.id, Submission.assignment_id, Submission.version_no)
                .where(or_(*clauses))
                .order_by(Submission.version_no.desc())
            )
        ).all()
        rows_by_asg: dict[UUID, list[tuple[int, UUID]]] = {}
        for pr in prev_rows:
            rows_by_asg.setdefault(pr.assignment_id, []).append((int(pr.version_no), pr.id))
        for aid, ver in sub_version_pairs:
            for pver, pid in rows_by_asg.get(aid, ()):
                if pver < ver:
                    prev_map[aid] = pid
                    break

    items_dto: list[TeacherSetReviewItemDetailDTO] = []
    for it in sorted(ss.assignment_set.items, key=lambda x: x.sort_order):
        asg = it.assignment
        snap = snap_by_asg.get(str(asg.id))
        ai_sc = float(snap.ai_score) if snap is not None else 0.0
        final_sc = snap.final_score if snap is not None else None
        sub_id = parse_uuid_or_none(snap.submission_id if snap is not None else None)
        ver_no = snap.version_no if snap is not None else None
        items_dto.append(
            TeacherSetReviewItemDetailDTO(
                set_item_id=it.id,
                assignment_id=asg.id,
                title=asg.title,
                language=AssignmentLanguage(asg.language),
                weight_percent=float(it.weight_percent),
                sort_order=it.sort_order,
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                submission_id=sub_id,
                version_no=ver_no,
                ai_score=ai_sc,
                final_score=final_sc,
                weighted_ai_score=round(
                    compute_weighted_part(ai_sc, float(asg.max_score), float(it.weight_percent)),
                    2,
                ),
                needs_revision=bool(snap.needs_revision) if snap is not None else False,
                prev_submission_id=prev_map.get(asg.id),
            )
        )

    return TeacherSetReviewDetailResponse(
        set_submission_id=ss.id,
        set_id=ss.set_id,
        set_title=ss.assignment_set.title,
        student_id=ss.student_id,
        student_display_name=ss.student.display_name,
        student_no=ss.student.student_no,
        class_names=cls_names_map.get((ss.set_id, ss.student_id), []),
        status=SetSubmissionStatus(ss.status),
        attempt_count=ss.attempt_count,
        ai_weighted_score=float(ss.ai_weighted_score or 0.0),
        final_weighted_score=(
            float(ss.final_weighted_score) if ss.final_weighted_score is not None else None
        ),
        teacher_comment=ss.teacher_comment,
        submitted_at=ss.submitted_at,
        reviewed_at=ss.reviewed_at,
        items=items_dto,
    )


async def _approve_set_submission(
    db: AsyncSession,
    ss: SetSubmission,
    sorted_items: list[AssignmentSetItem],
    locked_subs_by_asg: dict[UUID, list[Submission]],
    snap_by_asg: dict[str, dict[str, Any]],
    teacher: User,
    req: TeacherSetReviewDecisionRequest,
    now: datetime,
) -> None:
    override_map = {x.assignment_id: float(x.final_score) for x in req.item_scores}
    new_snapshots: list[dict[str, Any]] = []
    raw_final_sum = 0.0

    # 一次性批量加载已有 TeacherReview 消除循环内 N+1 查询（M-07）
    target_sub_ids_to_check: list[UUID] = []
    for it in sorted_items:
        snap_tmp = snap_by_asg.get(str(it.assignment.id))
        if snap_tmp and snap_tmp.get("submission_id"):
            target_sub_ids_to_check.append(UUID(str(snap_tmp["submission_id"])))
    existing_tr_map: dict[UUID, TeacherReview] = {}
    if target_sub_ids_to_check:
        tr_rows = (
            await db.execute(
                select(TeacherReview).where(
                    TeacherReview.submission_id.in_(target_sub_ids_to_check)
                )
            )
        ).scalars().all()
        existing_tr_map = {tr.submission_id: tr for tr in tr_rows}

    clean_comment = req.teacher_comment.strip()
    for it in sorted_items:
        asg = it.assignment
        snap = snap_by_asg.get(str(asg.id))
        if snap is None or not snap.get("submission_id"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"套题快照数据不完整，缺少题目《{asg.title}》的绑定提交",
            )
        item_ai = float(snap.get("ai_score", 0.0))
        item_final = override_map.get(asg.id, item_ai)
        item_max = float(snap.get("max_score", asg.max_score))
        if item_final < 0 or item_final > item_max:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"题目《{asg.title}》核定分 {item_final} 超出允许范围 "
                    f"[0, {item_max}]"
                ),
            )

        # 优先使用提交时冻结快照中的权重，防止待审期间调整权重引起分值漂移（M-05）
        effective_weight = float(snap.get("weight_percent", it.weight_percent))
        raw_final_sum += compute_weighted_part(item_final, item_max, effective_weight)
        snap["final_score"] = round(item_final, 2)
        snap["needs_revision"] = False
        new_snapshots.append(snap)

        # 同步将对应单题提交标为 correct 并写入 TeacherReview，保持个人中心与题解权限联动一致
        target_sub_id = UUID(str(snap["submission_id"]))
        grp = locked_subs_by_asg.get(asg.id, [])
        target_sub = next((s for s in grp if s.id == target_sub_id), None)
        if target_sub is not None:
            target_sub.status = SubmissionStatus.CORRECT.value
            target_sub.updated_at = now
            existing_tr = existing_tr_map.get(target_sub.id)
            if existing_tr is None:
                db.add(
                    TeacherReview(
                        submission_id=target_sub.id,
                        teacher_id=teacher.id,
                        decision=TeacherDecision.CORRECT.value,
                        final_score=round(item_final, 2),
                        teacher_comment=clean_comment,
                        reviewed_at=now,
                    )
                )
            else:
                existing_tr.decision = TeacherDecision.CORRECT.value
                existing_tr.final_score = round(item_final, 2)
                existing_tr.teacher_comment = clean_comment
                existing_tr.reviewed_at = now

    ss.status = SetSubmissionStatus.CORRECT.value
    ss.final_weighted_score = round(min(100.0, max(0.0, raw_final_sum)), 2)
    ss.item_snapshots = new_snapshots
    ss.teacher_id = teacher.id
    ss.teacher_comment = clean_comment
    ss.reviewed_at = now
    ss.updated_at = now


def _return_set_submission(
    ss: SetSubmission,
    sorted_items: list[AssignmentSetItem],
    item_asg_ids: list[UUID],
    locked_subs_by_asg: dict[UUID, list[Submission]],
    snap_by_asg: dict[str, dict[str, Any]],
    teacher: User,
    req: TeacherSetReviewDecisionRequest,
    now: datetime,
) -> None:
    valid_asg_set = set(item_asg_ids)
    revision_set = set(req.revision_assignment_ids)
    if not revision_set.issubset(valid_asg_set):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="指定需修改的题目不属于当前套题",
        )

    # 对勾选需重做的题目：将该生之前的 ai_passed 提交标为 returned，迫使其重新修改并通过 AI 达标
    for rev_asg_id in revision_set:
        for sub in locked_subs_by_asg.get(rev_asg_id, []):
            if sub.status == SubmissionStatus.AI_PASSED.value:
                sub.status = SubmissionStatus.RETURNED.value
                sub.updated_at = now

    new_snapshots: list[dict[str, Any]] = []
    for it in sorted_items:
        snap = snap_by_asg.get(str(it.assignment_id)) or {
            "set_item_id": str(it.id),
            "assignment_id": str(it.assignment_id),
            "title": it.assignment.title,
            "weight_percent": float(it.weight_percent),
            "max_score": float(it.assignment.max_score),
        }
        snap["final_score"] = None
        snap["needs_revision"] = it.assignment_id in revision_set
        new_snapshots.append(snap)

    ss.status = SetSubmissionStatus.RETURNED.value
    ss.final_weighted_score = None
    ss.item_snapshots = new_snapshots
    ss.teacher_id = teacher.id
    ss.teacher_comment = req.teacher_comment.strip()
    ss.reviewed_at = now
    ss.updated_at = now


async def submit_teacher_set_review_decision(
    db: AsyncSession,
    set_submission_id: UUID,
    teacher: User,
    req: TeacherSetReviewDecisionRequest,
) -> TeacherSetReviewDecisionResponse:
    """教师对整组作业执行行锁人工终审：支持采纳/微调单题分自动算加权总分通过，或勾选需修改题打回。"""
    ss = (
        await db.execute(
            select(SetSubmission)
            .options(
                selectinload(SetSubmission.assignment_set)
                .selectinload(AssignmentSet.items)
                .selectinload(AssignmentSetItem.assignment),
            )
            .where(SetSubmission.id == set_submission_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if ss is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="目标整组提交记录不存在",
        )
    aset = ss.assignment_set
    if aset.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权终审其他教师套题的提交记录",
        )
    if ss.status != SetSubmissionStatus.PENDING_TEACHER.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前整组提交状态为 '{ss.status}'（非待终审状态），不可重复裁决",
        )

    sorted_items = sorted(aset.items, key=lambda x: x.sort_order)
    item_asg_ids = sorted([it.assignment_id for it in sorted_items])
    locked_subs_by_asg: dict[UUID, list[Submission]] = {}
    for asg_id in item_asg_ids:
        locked_subs_by_asg[asg_id] = await lock_submission_group(
            db, asg_id, ss.student_id, populate_existing=True
        )

    now = datetime.now(UTC)
    snap_by_asg: dict[str, dict[str, Any]] = {
        str(e["assignment_id"]): dict(e)
        for e in (ss.item_snapshots or [])
        if isinstance(e, dict) and e.get("assignment_id")
    }

    if req.decision == TeacherDecision.CORRECT:
        await _approve_set_submission(
            db, ss, sorted_items, locked_subs_by_asg, snap_by_asg, teacher, req, now
        )
    else:
        _return_set_submission(
            ss, sorted_items, item_asg_ids, locked_subs_by_asg, snap_by_asg, teacher, req, now
        )

    await db.commit()
    await db.refresh(ss)
    logger.info(
        "教师 %s 完成套题整组终审: set_submission_id=%s decision=%s final_weighted=%s",
        teacher.username,
        ss.id,
        req.decision.value,
        ss.final_weighted_score,
    )
    return TeacherSetReviewDecisionResponse(
        set_submission_id=ss.id,
        set_id=ss.set_id,
        student_id=ss.student_id,
        status=SetSubmissionStatus(ss.status),
        decision=req.decision,
        ai_weighted_score=float(ss.ai_weighted_score or 0.0),
        final_weighted_score=(
            float(ss.final_weighted_score) if ss.final_weighted_score is not None else None
        ),
        teacher_comment=ss.teacher_comment,
        reviewed_at=ss.reviewed_at or now,
    )
