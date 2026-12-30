"""教师端作业套题列表、创建、编辑（含活动后权重约束）与删除服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
)
from app.models.course_class import ClassStudent
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    SetSubmissionStatus,
    SubmissionStatus,
)
from app.schemas.sets import (
    AssignmentSetCreateRequest,
    AssignmentSetUpdateRequest,
    SetClassBriefDTO,
    SetItemWeightPatchDTO,
    TeacherSetDetailResponse,
    TeacherSetItemDetailDTO,
    TeacherSetItemPassRateDTO,
    TeacherSetListItemResponse,
)
from app.services._common import count_test_cases, ensure_utc
from app.services.sets.domain import (
    clone_bank_problem_to_set_item,
    get_teacher_owned_set,
    has_set_student_activity,
    load_ready_bank_problems,
    pick_pass_rate_extremes,
    validate_teacher_classes,
)


def _build_teacher_set_detail(
    aset: AssignmentSet,
    *,
    has_student_submissions: bool,
) -> TeacherSetDetailResponse:
    classes = [
        SetClassBriefDTO(
            id=lk.course_class.id,
            name=lk.course_class.name,
            class_code=lk.course_class.class_code,
        )
        for lk in sorted(aset.class_links, key=lambda x: x.course_class.name)
    ]
    items_dto: list[TeacherSetItemDetailDTO] = []
    for it in sorted(aset.items, key=lambda x: x.sort_order):
        asg = it.assignment
        pub_cnt, hid_cnt = count_test_cases(asg.test_cases_config)
        items_dto.append(
            TeacherSetItemDetailDTO(
                id=it.id,
                assignment_id=it.assignment_id,
                source_problem_id=it.source_problem_id,
                title=asg.title,
                language=AssignmentLanguage(asg.language),
                entry_signature=asg.entry_signature or {},
                weight_percent=float(it.weight_percent),
                sort_order=it.sort_order,
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                public_case_count=pub_cnt,
                hidden_case_count=hid_cnt,
            )
        )
    return TeacherSetDetailResponse(
        id=aset.id,
        teacher_id=aset.teacher_id,
        title=aset.title,
        description_md=aset.description_md,
        deadline=aset.deadline,
        is_published=aset.is_published,
        classes=classes,
        items=items_dto,
        has_student_submissions=has_student_submissions,
        created_at=aset.created_at,
        updated_at=aset.updated_at,
    )


def _resolve_existing_set_item(
    patch: SetItemWeightPatchDTO,
    items_by_id: dict[UUID, AssignmentSetItem],
    items_by_src: dict[UUID, AssignmentSetItem],
) -> AssignmentSetItem | None:
    """按 set_item_id 优先、source_problem_id 其次匹配套题已有题目项。"""
    if patch.set_item_id and patch.set_item_id in items_by_id:
        return items_by_id[patch.set_item_id]
    if patch.source_problem_id and patch.source_problem_id in items_by_src:
        return items_by_src[patch.source_problem_id]
    return None


async def _update_items_without_activity(
    db: AsyncSession,
    aset: AssignmentSet,
    teacher: User,
    req: AssignmentSetUpdateRequest,
    *,
    deadline_utc: datetime | None,
    now: datetime,
) -> set[UUID]:
    """尚无学生作答记录：支持自由重选题目、调整权重与顺序（并清理旧快照副本）。"""
    assert req.items is not None
    items_by_id = {it.id: it for it in aset.items}
    items_by_src = {
        it.source_problem_id: it for it in aset.items if it.source_problem_id is not None
    }

    needed_new_src_ids: list[UUID] = []
    for patch in req.items:
        if _resolve_existing_set_item(patch, items_by_id, items_by_src) is not None:
            continue
        if patch.source_problem_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="新增题目项必须指定 source_problem_id",
            )
        needed_new_src_ids.append(patch.source_problem_id)

    prob_map = (
        await load_ready_bank_problems(db, teacher, needed_new_src_ids)
        if needed_new_src_ids
        else {}
    )

    kept_item_ids: set[UUID] = set()
    for idx, patch in enumerate(req.items):
        existing = _resolve_existing_set_item(patch, items_by_id, items_by_src)
        if existing is not None:
            if existing.id in kept_item_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="套题题目列表存在重复项，请去重后重试",
                )
            kept_item_ids.add(existing.id)
            existing.weight_percent = round(float(patch.weight_percent), 2)
            existing.sort_order = idx
            existing.assignment.is_published = req.is_published
            existing.assignment.deadline = deadline_utc
            existing.assignment.updated_at = now
        else:
            assert patch.source_problem_id is not None
            src = prob_map[patch.source_problem_id]
            cloned_asg = clone_bank_problem_to_set_item(
                src,
                is_published=req.is_published,
                deadline=deadline_utc,
                now=now,
            )
            db.add(cloned_asg)
            await db.flush()
            db.add(
                AssignmentSetItem(
                    set_id=aset.id,
                    assignment_id=cloned_asg.id,
                    source_problem_id=src.id,
                    weight_percent=round(float(patch.weight_percent), 2),
                    sort_order=idx,
                )
            )

    removed_item_ids: set[UUID] = set()
    for it in list(aset.items):
        if it.id not in kept_item_ids:
            removed_item_ids.add(it.id)
            old_asg = it.assignment
            await db.delete(it)
            if old_asg is not None:
                await db.delete(old_asg)
    return removed_item_ids


def _update_items_with_activity(
    aset: AssignmentSet,
    req: AssignmentSetUpdateRequest,
) -> None:
    """已有学生作答：允许更新已有题目的权重与排序，禁止增删题目破坏作答记录。"""
    assert req.items is not None
    items_by_id = {it.id: it for it in aset.items}
    items_by_src = {
        it.source_problem_id: it for it in aset.items if it.source_problem_id is not None
    }
    matched_ids: set[UUID] = set()
    for idx, patch in enumerate(req.items):
        target = _resolve_existing_set_item(patch, items_by_id, items_by_src)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该套题已有学生作答记录，不可增删题目；仅支持修改标题、截止时间、发布班级或调整现有题权重",
            )
        if target.id in matched_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="套题题目列表存在重复项，请确保每道题仅出现一次",
            )
        matched_ids.add(target.id)
        target.weight_percent = round(float(patch.weight_percent), 2)
        target.sort_order = idx
    if len(matched_ids) != len(aset.items):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该套题已有学生作答记录，不可移除已有题目",
        )
    final_weight_sum = round(sum(float(it.weight_percent) for it in aset.items), 2)
    if abs(final_weight_sum - 100.0) > 0.01:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"更新后套题权重总和必须等于 100%（当前为 {final_weight_sum:.2f}%）",
        )


async def list_teacher_sets(
    db: AsyncSession,
    teacher: User,
    *,
    class_id: UUID | None = None,
    is_published: bool | None = None,
    keyword: str | None = None,
) -> list[TeacherSetListItemResponse]:
    """查询当前教师创建的作业套题列表，并聚合覆盖学生人数与单题通过率极值。"""
    stmt = (
        select(AssignmentSet)
        .options(
            selectinload(AssignmentSet.class_links).selectinload(AssignmentSetClass.course_class),
            selectinload(AssignmentSet.items).selectinload(AssignmentSetItem.assignment),
            selectinload(AssignmentSet.set_submissions),
        )
        .where(AssignmentSet.teacher_id == teacher.id)
        .order_by(AssignmentSet.updated_at.desc(), AssignmentSet.id.asc())
    )
    if is_published is not None:
        stmt = stmt.where(AssignmentSet.is_published.is_(is_published))
    if class_id is not None:
        stmt = stmt.join(AssignmentSetClass, AssignmentSet.id == AssignmentSetClass.set_id).where(
            AssignmentSetClass.class_id == class_id
        )

    sets = list((await db.execute(stmt)).scalars().unique().all())
    kw = (keyword or "").strip().lower()
    if kw:
        sets = [
            s
            for s in sets
            if kw in s.title.lower()
            or any(kw in lk.course_class.name.lower() for lk in s.class_links)
        ]
    if not sets:
        return []

    all_class_ids = {lk.class_id for s in sets for lk in s.class_links}
    students_by_class: dict[UUID, set[UUID]] = {}
    if all_class_ids:
        cs_rows = (
            await db.execute(
                select(ClassStudent.class_id, ClassStudent.student_id).where(
                    ClassStudent.class_id.in_(all_class_ids)
                )
            )
        ).all()
        for cid, sid in cs_rows:
            students_by_class.setdefault(cid, set()).add(sid)

    all_asg_ids = {it.assignment_id for s in sets for it in s.items}
    all_student_ids = {sid for stu_set in students_by_class.values() for sid in stu_set}
    attempted_by_asg: dict[UUID, set[UUID]] = {}
    passed_by_asg: dict[UUID, set[UUID]] = {}
    if all_asg_ids and all_student_ids:
        sub_rows = (
            await db.execute(
                select(
                    Submission.assignment_id,
                    Submission.student_id,
                    Submission.status,
                ).where(
                    Submission.assignment_id.in_(all_asg_ids),
                    Submission.student_id.in_(all_student_ids),
                )
            )
        ).all()
        for aid, sid, st_val in sub_rows:
            attempted_by_asg.setdefault(aid, set()).add(sid)
            if st_val in (
                SubmissionStatus.AI_PASSED.value,
                SubmissionStatus.CORRECT.value,
            ):
                passed_by_asg.setdefault(aid, set()).add(sid)

    result: list[TeacherSetListItemResponse] = []
    for aset in sets:
        enrolled_students: set[UUID] = set()
        classes_brief: list[SetClassBriefDTO] = []
        for lk in sorted(aset.class_links, key=lambda x: x.course_class.name):
            enrolled_students.update(students_by_class.get(lk.class_id, set()))
            classes_brief.append(
                SetClassBriefDTO(
                    id=lk.course_class.id,
                    name=lk.course_class.name,
                    class_code=lk.course_class.class_code,
                )
            )

        subs = aset.set_submissions
        submitted_cnt = sum(
            1
            for s in subs
            if s.status
            in (
                SetSubmissionStatus.PENDING_TEACHER.value,
                SetSubmissionStatus.CORRECT.value,
                SetSubmissionStatus.RETURNED.value,
            )
            or s.attempt_count > 0
        )
        pending_cnt = sum(
            1 for s in subs if s.status == SetSubmissionStatus.PENDING_TEACHER.value
        )
        correct_cnt = sum(1 for s in subs if s.status == SetSubmissionStatus.CORRECT.value)

        total_stu_cnt = len(enrolled_students)
        item_rates: list[TeacherSetItemPassRateDTO] = []
        for it in sorted(aset.items, key=lambda x: x.sort_order):
            p_set = passed_by_asg.get(it.assignment_id, set()) & enrolled_students
            a_set = attempted_by_asg.get(it.assignment_id, set()) & enrolled_students
            rate = round(len(p_set) / total_stu_cnt, 4) if total_stu_cnt > 0 else 0.0
            item_rates.append(
                TeacherSetItemPassRateDTO(
                    assignment_id=it.assignment_id,
                    title=it.assignment.title if it.assignment is not None else "套题题目",
                    sort_order=it.sort_order,
                    weight_percent=float(it.weight_percent),
                    passed_count=len(p_set),
                    attempted_count=len(a_set),
                    total_students=total_stu_cnt,
                    pass_rate=rate,
                )
            )
        highest_item, lowest_item = pick_pass_rate_extremes(item_rates)

        result.append(
            TeacherSetListItemResponse(
                id=aset.id,
                teacher_id=aset.teacher_id,
                title=aset.title,
                description_md=aset.description_md,
                deadline=aset.deadline,
                is_published=aset.is_published,
                classes=classes_brief,
                item_count=len(aset.items),
                total_students=total_stu_cnt,
                submitted_count=submitted_cnt,
                pending_teacher_count=pending_cnt,
                correct_count=correct_cnt,
                highest_pass_rate_item=highest_item,
                lowest_pass_rate_item=lowest_item,
                created_at=aset.created_at,
                updated_at=aset.updated_at,
            )
        )
    return result


async def create_teacher_set(
    db: AsyncSession,
    teacher: User,
    req: AssignmentSetCreateRequest,
) -> TeacherSetDetailResponse:
    """从教师私有题库克隆快照题目并按百分比权重创建套题。"""
    now = datetime.now(UTC)
    deadline_utc = ensure_utc(req.deadline) if req.deadline is not None else None
    classes = await validate_teacher_classes(db, teacher, req.class_ids)
    prob_map = await load_ready_bank_problems(
        db,
        teacher,
        [it.source_problem_id for it in req.items],
    )

    new_set = AssignmentSet(
        teacher_id=teacher.id,
        title=req.title.strip(),
        description_md=req.description_md.strip(),
        deadline=deadline_utc,
        is_published=req.is_published,
        created_at=now,
        updated_at=now,
    )
    db.add(new_set)
    await db.flush()

    for cls in classes:
        db.add(AssignmentSetClass(set_id=new_set.id, class_id=cls.id, assigned_at=now))

    for idx, item_in in enumerate(req.items):
        src = prob_map[item_in.source_problem_id]
        cloned_asg = clone_bank_problem_to_set_item(
            src,
            is_published=req.is_published,
            deadline=deadline_utc,
            now=now,
        )
        db.add(cloned_asg)
        await db.flush()
        db.add(
            AssignmentSetItem(
                set_id=new_set.id,
                assignment_id=cloned_asg.id,
                source_problem_id=src.id,
                weight_percent=round(float(item_in.weight_percent), 2),
                sort_order=item_in.sort_order if item_in.sort_order > 0 else idx,
            )
        )

    await db.commit()
    loaded = await get_teacher_owned_set(db, new_set.id, teacher)
    return _build_teacher_set_detail(loaded, has_student_submissions=False)


async def get_teacher_set_detail(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> TeacherSetDetailResponse:
    """获取教师套题完整配置（目标班级、各题百分比权重及作答锁定状态）。"""
    aset = await get_teacher_owned_set(db, set_id, teacher)
    has_activity = await has_set_student_activity(db, aset)
    return _build_teacher_set_detail(aset, has_student_submissions=has_activity)


async def update_teacher_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
    req: AssignmentSetUpdateRequest,
) -> TeacherSetDetailResponse:
    """更新套题基础信息、发布状态、关联班级与题目权重配置。"""
    aset = await get_teacher_owned_set(db, set_id, teacher)
    now = datetime.now(UTC)
    deadline_utc = ensure_utc(req.deadline) if req.deadline is not None else None
    classes = await validate_teacher_classes(db, teacher, req.class_ids)
    has_activity = await has_set_student_activity(db, aset)

    aset.title = req.title.strip()
    aset.description_md = req.description_md.strip()
    aset.deadline = deadline_utc
    aset.is_published = req.is_published
    aset.updated_at = now

    new_class_ids = {c.id for c in classes}
    existing_links_by_cid = {lk.class_id: lk for lk in aset.class_links}
    for cid, lk in list(existing_links_by_cid.items()):
        if cid not in new_class_ids:
            await db.delete(lk)
    for cid in new_class_ids:
        if cid not in existing_links_by_cid:
            db.add(AssignmentSetClass(set_id=aset.id, class_id=cid, assigned_at=now))

    removed_item_ids: set[UUID] = set()
    if req.items is not None:
        if not has_activity:
            removed_item_ids = await _update_items_without_activity(
                db, aset, teacher, req, deadline_utc=deadline_utc, now=now
            )
        else:
            _update_items_with_activity(aset, req)

    for it in aset.items:
        if it.id in removed_item_ids or it.assignment is None:
            continue
        it.assignment.is_published = req.is_published
        it.assignment.deadline = deadline_utc
        it.assignment.updated_at = now

    await db.commit()
    reloaded = await get_teacher_owned_set(db, aset.id, teacher)
    has_act_after = await has_set_student_activity(db, reloaded)
    return _build_teacher_set_detail(reloaded, has_student_submissions=has_act_after)


async def delete_teacher_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> None:
    """删除作业套题及其快照题目副本（不影响私有题库原题）。"""
    aset = await get_teacher_owned_set(db, set_id, teacher)
    snapshot_assignments = [it.assignment for it in aset.items if it.assignment is not None]
    await db.delete(aset)
    await db.flush()
    for snap in snapshot_assignments:
        await db.delete(snap)
    await db.commit()
