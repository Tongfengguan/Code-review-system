"""作业套题组卷、加权总分计算、学生整组提交门控与教师整套核验服务。"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent, CourseClass
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentScope,
    BankProblemStatus,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
)
from app.schemas.sets import (
    AssignmentSetCreateRequest,
    AssignmentSetUpdateRequest,
    SetClassBriefDTO,
    StudentSetDetailResponse,
    StudentSetItemProgressDTO,
    StudentSetListItemResponse,
    StudentSetSubmitResponse,
    TeacherSetDetailResponse,
    TeacherSetItemDetailDTO,
    TeacherSetItemPassRateDTO,
    TeacherSetListItemResponse,
    TeacherSetReviewDecisionRequest,
    TeacherSetReviewDecisionResponse,
    TeacherSetReviewDetailResponse,
    TeacherSetReviewItemDetailDTO,
    TeacherSetReviewQueueItemDTO,
    TeacherSetReviewQueueResponse,
    TeacherSetRubricWeaknessDTO,
    TeacherSetStatsItemHeaderDTO,
    TeacherSetStatsResponse,
    TeacherSetStudentItemScoreDTO,
    TeacherSetStudentRowDTO,
    TeacherSetTopFailedCaseDTO,
)
from app.services._common import ensure_utc, lock_submission_group


def _count_cases(raw_cases: list[dict[str, Any]] | None) -> tuple[int, int]:
    pub = 0
    hid = 0
    for c in raw_cases or []:
        if isinstance(c, dict):
            if bool(c.get("is_public", True)):
                pub += 1
            else:
                hid += 1
    return pub, hid


def compute_weighted_part(score: float, max_score: float, weight_percent: float) -> float:
    """按百分制归一化计算单题加权贡献分：(score / max_score) * weight_percent。"""
    if max_score <= 0:
        return 0.0
    return (float(score) / float(max_score)) * float(weight_percent)


def pick_best_ai_passed_submission(subs: list[Submission]) -> Submission | None:
    """选取历次 AI 达标提交中 AI 评分最高的版本（同分取最新版本号）。"""
    qualified = [
        s
        for s in subs
        if s.status in (SubmissionStatus.AI_PASSED.value, SubmissionStatus.CORRECT.value)
        and s.review_report is not None
    ]
    if not qualified:
        return None
    return max(
        qualified,
        key=lambda s: (
            float(s.review_report.ai_score) if s.review_report is not None else -1.0,
            s.version_no,
        ),
    )


def _clone_bank_problem_to_set_item(
    bank_prob: Assignment,
    *,
    is_published: bool,
    deadline: datetime | None,
    now: datetime,
) -> Assignment:
    """从私有题库原题快照复制一份独立题目实例（scope='set_item'），确保修改原题不影响套题。"""
    return Assignment(
        teacher_id=bank_prob.teacher_id,
        title=bank_prob.title,
        description_md=bank_prob.description_md,
        language=bank_prob.language,
        starter_code=bank_prob.starter_code,
        reference_solution=bank_prob.reference_solution,
        entry_signature=copy.deepcopy(bank_prob.entry_signature or {}),
        rubric_config=copy.deepcopy(bank_prob.rubric_config or []),
        test_cases_config=copy.deepcopy(bank_prob.test_cases_config or []),
        ai_pass_threshold=float(bank_prob.ai_pass_threshold),
        max_score=float(bank_prob.max_score),
        policy_level=bank_prob.policy_level,
        deadline=deadline,
        is_published=is_published,
        scope=AssignmentScope.SET_ITEM.value,
        bank_status=BankProblemStatus.READY.value,
        source_problem_id=bank_prob.id,
        created_at=now,
        updated_at=now,
    )


async def _get_teacher_owned_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> AssignmentSet:
    stmt = (
        select(AssignmentSet)
        .options(
            selectinload(AssignmentSet.class_links).selectinload(AssignmentSetClass.course_class),
            selectinload(AssignmentSet.items).selectinload(AssignmentSetItem.assignment),
        )
        .where(AssignmentSet.id == set_id)
    )
    aset = (await db.execute(stmt)).scalar_one_or_none()
    if aset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标作业套题不存在")
    if aset.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权管理其他教师创建的作业套题",
        )
    return aset


async def _validate_teacher_classes(
    db: AsyncSession,
    teacher: User,
    class_ids: list[UUID],
) -> list[CourseClass]:
    if not class_ids:
        return []
    unique_ids = list(dict.fromkeys(class_ids))
    classes = list(
        (
            await db.execute(
                select(CourseClass).where(
                    CourseClass.id.in_(unique_ids),
                    CourseClass.teacher_id == teacher.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if len(classes) != len(unique_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="部分所选班级不存在或不属于当前教师",
        )
    return classes


async def _load_ready_bank_problems(
    db: AsyncSession,
    teacher: User,
    problem_ids: list[UUID],
) -> dict[UUID, Assignment]:
    unique_ids = list(dict.fromkeys(problem_ids))
    probs = list(
        (
            await db.execute(
                select(Assignment).where(
                    Assignment.id.in_(unique_ids),
                    Assignment.teacher_id == teacher.id,
                    Assignment.scope == AssignmentScope.BANK.value,
                )
            )
        )
        .scalars()
        .all()
    )
    prob_map = {p.id: p for p in probs}
    if len(prob_map) != len(unique_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="部分所选题目不存在或不属于当前教师的私有题库",
        )
    not_ready = [p.title for p in probs if p.bank_status != BankProblemStatus.READY.value]
    if not_ready:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "以下题库题目尚处于「编辑中」状态，请编辑完成并标记就绪后再组卷："
                f"{', '.join(not_ready)}"
            ),
        )
    return prob_map


async def _has_set_student_activity(db: AsyncSession, aset: AssignmentSet) -> bool:
    set_sub_cnt = int(
        (
            await db.execute(
                select(func.count(SetSubmission.id)).where(SetSubmission.set_id == aset.id)
            )
        ).scalar_one()
        or 0
    )
    if set_sub_cnt > 0:
        return True
    asg_ids = [it.assignment_id for it in aset.items]
    if not asg_ids:
        return False
    sub_cnt = int(
        (
            await db.execute(
                select(func.count(Submission.id)).where(Submission.assignment_id.in_(asg_ids))
            )
        ).scalar_one()
        or 0
    )
    return sub_cnt > 0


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
        pub_cnt, hid_cnt = _count_cases(asg.test_cases_config)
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


def _pick_pass_rate_extremes(
    item_rates: list[TeacherSetItemPassRateDTO],
) -> tuple[TeacherSetItemPassRateDTO | None, TeacherSetItemPassRateDTO | None]:
    """从套题各题通过率列表中选出通过率最高与最低的题目。"""
    if not item_rates:
        return None, None
    highest = max(
        item_rates,
        key=lambda x: (x.pass_rate, x.passed_count, -x.sort_order),
    )
    lowest = min(
        item_rates,
        key=lambda x: (x.pass_rate, x.passed_count, x.sort_order),
    )
    return highest, lowest


async def list_teacher_sets(
    db: AsyncSession,
    teacher: User,
    *,
    class_id: UUID | None = None,
    is_published: bool | None = None,
    keyword: str | None = None,
) -> list[TeacherSetListItemResponse]:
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

    # 批量加载所涉班级下的去重学生集合，用于计算每套题覆盖总人数及每题通过率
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

        # 计算套题内各题在本套覆盖学生范围内的通过率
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
        highest_item, lowest_item = _pick_pass_rate_extremes(item_rates)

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
    now = datetime.now(UTC)
    deadline_utc = ensure_utc(req.deadline) if req.deadline is not None else None
    classes = await _validate_teacher_classes(db, teacher, req.class_ids)
    prob_map = await _load_ready_bank_problems(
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
        db.add(
            AssignmentSetClass(
                set_id=new_set.id,
                class_id=cls.id,
                assigned_at=now,
            )
        )

    for idx, item_in in enumerate(req.items):
        src = prob_map[item_in.source_problem_id]
        cloned_asg = _clone_bank_problem_to_set_item(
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
    loaded = await _get_teacher_owned_set(db, new_set.id, teacher)
    return _build_teacher_set_detail(loaded, has_student_submissions=False)


async def get_teacher_set_detail(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> TeacherSetDetailResponse:
    aset = await _get_teacher_owned_set(db, set_id, teacher)
    has_activity = await _has_set_student_activity(db, aset)
    return _build_teacher_set_detail(aset, has_student_submissions=has_activity)


async def update_teacher_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
    req: AssignmentSetUpdateRequest,
) -> TeacherSetDetailResponse:
    aset = await _get_teacher_owned_set(db, set_id, teacher)
    now = datetime.now(UTC)
    deadline_utc = ensure_utc(req.deadline) if req.deadline is not None else None
    classes = await _validate_teacher_classes(db, teacher, req.class_ids)
    has_activity = await _has_set_student_activity(db, aset)

    aset.title = req.title.strip()
    aset.description_md = req.description_md.strip()
    aset.deadline = deadline_utc
    aset.is_published = req.is_published
    aset.updated_at = now

    # 同步目标班级列表（增删差集）
    new_class_ids = {c.id for c in classes}
    existing_links_by_cid = {lk.class_id: lk for lk in aset.class_links}
    for cid, lk in list(existing_links_by_cid.items()):
        if cid not in new_class_ids:
            await db.delete(lk)
    for cid in new_class_ids:
        if cid not in existing_links_by_cid:
            db.add(AssignmentSetClass(set_id=aset.id, class_id=cid, assigned_at=now))

    # 若携带 items 更新
    removed_item_ids: set[UUID] = set()
    if req.items is not None:
        if not has_activity:
            # 尚无学生作答记录：支持自由重选题目、调整权重与顺序（并清理旧快照副本）
            existing_items_by_id = {it.id: it for it in aset.items}
            existing_items_by_src = {
                it.source_problem_id: it for it in aset.items if it.source_problem_id is not None
            }

            needed_new_src_ids: list[UUID] = []
            for patch in req.items:
                if patch.set_item_id and patch.set_item_id in existing_items_by_id:
                    continue
                if patch.source_problem_id and patch.source_problem_id in existing_items_by_src:
                    continue
                if patch.source_problem_id is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="新增题目项必须指定 source_problem_id",
                    )
                needed_new_src_ids.append(patch.source_problem_id)

            prob_map = (
                await _load_ready_bank_problems(db, teacher, needed_new_src_ids)
                if needed_new_src_ids
                else {}
            )

            kept_item_ids: set[UUID] = set()
            for idx, patch in enumerate(req.items):
                existing = None
                if patch.set_item_id and patch.set_item_id in existing_items_by_id:
                    existing = existing_items_by_id[patch.set_item_id]
                elif patch.source_problem_id and patch.source_problem_id in existing_items_by_src:
                    existing = existing_items_by_src[patch.source_problem_id]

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
                    cloned_asg = _clone_bank_problem_to_set_item(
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

            for it in list(aset.items):
                if it.id not in kept_item_ids:
                    removed_item_ids.add(it.id)
                    old_asg = it.assignment
                    await db.delete(it)
                    if old_asg is not None:
                        await db.delete(old_asg)
        else:
            # 已有学生作答：允许更新已有题目的权重与排序，禁止增删题目破坏作答记录
            existing_items_by_id = {it.id: it for it in aset.items}
            existing_items_by_src = {
                it.source_problem_id: it for it in aset.items if it.source_problem_id is not None
            }
            matched_ids: set[UUID] = set()
            for idx, patch in enumerate(req.items):
                target = None
                if patch.set_item_id and patch.set_item_id in existing_items_by_id:
                    target = existing_items_by_id[patch.set_item_id]
                elif patch.source_problem_id and patch.source_problem_id in existing_items_by_src:
                    target = existing_items_by_src[patch.source_problem_id]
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

    # 同步所有保留项的发布状态与截止时间（跳过已标记删除项，避免对已删对象产生多余 UPDATE）
    for it in aset.items:
        if it.id in removed_item_ids or it.assignment is None:
            continue
        it.assignment.is_published = req.is_published
        it.assignment.deadline = deadline_utc
        it.assignment.updated_at = now

    await db.commit()
    reloaded = await _get_teacher_owned_set(db, aset.id, teacher)
    has_act_after = await _has_set_student_activity(db, reloaded)
    return _build_teacher_set_detail(reloaded, has_student_submissions=has_act_after)


async def delete_teacher_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> None:
    aset = await _get_teacher_owned_set(db, set_id, teacher)
    snapshot_assignments = [it.assignment for it in aset.items if it.assignment is not None]
    await db.delete(aset)
    await db.flush()
    for snap in snapshot_assignments:
        await db.delete(snap)
    await db.commit()


# ---------------------------------------------------------------------------
# 学生端套题查询、进度聚合与整组提交门控
# ---------------------------------------------------------------------------


async def _load_student_enrolled_class_ids(db: AsyncSession, student_id: UUID) -> set[UUID]:
    rows = (
        await db.execute(
            select(ClassStudent.class_id).where(ClassStudent.student_id == student_id)
        )
    ).scalars().all()
    return set(rows)


async def _build_student_set_progress(
    db: AsyncSession,
    aset: AssignmentSet,
    student: User,
    student_class_ids: set[UUID],
    set_sub: SetSubmission | None,
    subs_by_asg: dict[UUID, list[Submission]],
) -> StudentSetDetailResponse:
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

    snap_by_asg: dict[str, dict[str, Any]] = {}
    if set_sub is not None and isinstance(set_sub.item_snapshots, list):
        for entry in set_sub.item_snapshots:
            if isinstance(entry, dict) and entry.get("assignment_id"):
                snap_by_asg[str(entry["assignment_id"])] = entry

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

        is_locked_view = set_status in (
            SetSubmissionStatus.PENDING_TEACHER,
            SetSubmissionStatus.CORRECT,
        )
        needs_revision = (
            set_status == SetSubmissionStatus.RETURNED
            and bool(snap.get("needs_revision", False)) if snap else False
        )

        # 若整套已提交待终审或已通过，以冻结快照为准；否则以当前最高 AI 达标提交为准
        if is_locked_view and snap is not None:
            best_ai_score = float(snap.get("ai_score", 0.0))
            best_sub_id = UUID(str(snap["submission_id"])) if snap.get("submission_id") else None
            best_ver = int(snap["version_no"]) if snap.get("version_no") is not None else None
            is_passed = True
            item_final_score = (
                float(snap["final_score"]) if snap.get("final_score") is not None else None
            )
            needs_revision = False
        else:
            if best_sub is not None and best_sub.review_report is not None:
                best_ai_score = float(best_sub.review_report.ai_score)
                best_sub_id = best_sub.id
                best_ver = best_sub.version_no
                is_passed = True
                # 若曾经标记需修改但现在已经重新跑出新的 ai_passed，自动消除需修改标记
                needs_revision = False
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
        else:
            if needs_revision:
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
    if set_status in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT) and (
        set_sub is not None and set_sub.ai_weighted_score is not None
    ):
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


async def list_student_sets(
    db: AsyncSession,
    student: User,
) -> list[StudentSetListItemResponse]:
    """查询学生所在班级收到的全部已发布作业套题（按套题去重，展示实时进度与加权总分）。"""
    student_class_ids = await _load_student_enrolled_class_ids(db, student.id)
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

    subs_by_asg: dict[UUID, list[Submission]] = {}
    if asg_ids:
        all_subs = list(
            (
                await db.execute(
                    select(Submission)
                    .options(selectinload(Submission.review_report))
                    .where(
                        Submission.student_id == student.id,
                        Submission.assignment_id.in_(asg_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        for sub in all_subs:
            subs_by_asg.setdefault(sub.assignment_id, []).append(sub)

    items_out: list[StudentSetListItemResponse] = []
    for aset in sets:
        detail = await _build_student_set_progress(
            db,
            aset,
            student,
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
    student_class_ids = await _load_student_enrolled_class_ids(db, student.id)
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

    asg_ids = [it.assignment_id for it in aset.items]
    subs_by_asg: dict[UUID, list[Submission]] = {}
    if asg_ids:
        all_subs = list(
            (
                await db.execute(
                    select(Submission)
                    .options(selectinload(Submission.review_report))
                    .where(
                        Submission.student_id == student.id,
                        Submission.assignment_id.in_(asg_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        for sub in all_subs:
            subs_by_asg.setdefault(sub.assignment_id, []).append(sub)

    return await _build_student_set_progress(
        db,
        aset,
        student,
        student_class_ids,
        set_sub,
        subs_by_asg,
    )


async def submit_student_set(
    db: AsyncSession,
    set_id: UUID,
    student: User,
) -> StudentSetSubmitResponse:
    """学生提交整组作业：行锁强校验全题 AI 达标，取历史最高分计算加权总分并送入教师核验台。"""
    student_class_ids = await _load_student_enrolled_class_ids(db, student.id)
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

    # 先锁定或校验已有 set_submission 行，再按固定 assignment_id 升序加组级行锁（杜绝 AB-BA 死锁）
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
        group = await lock_submission_group(db, asg_id, student.id, populate_existing=True)
        locked_subs_by_asg[asg_id] = group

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

    # 全部前置检查完毕后再按需创建 SetSubmission，避免无效提交抢占唯一键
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

    # 批量加载 review_report
    all_sub_ids = [s.id for grp in locked_subs_by_asg.values() for s in grp]
    subs_with_rep_map: dict[UUID, Submission] = {}
    if all_sub_ids:
        loaded_subs = list(
            (
                await db.execute(
                    select(Submission)
                    .options(selectinload(Submission.review_report))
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


# ---------------------------------------------------------------------------
# 教师端：套题分班学情统计 + 套题人工核验队列 / 详情 / 裁决
# ---------------------------------------------------------------------------


async def get_teacher_set_stats(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
    *,
    class_id: UUID | None = None,
    status_filter: SetSubmissionStatus | None = None,
    keyword: str | None = None,
) -> TeacherSetStatsResponse:
    aset = await _get_teacher_owned_set(db, set_id, teacher)
    assigned_classes = [
        lk.course_class for lk in sorted(aset.class_links, key=lambda x: x.course_class.name)
    ]
    assigned_class_ids = {c.id for c in assigned_classes}

    if class_id is not None and class_id not in assigned_class_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="所选班级未分配此作业套题",
        )

    target_class_ids = [class_id] if class_id is not None else list(assigned_class_ids)
    class_name_map = {c.id: c.name for c in assigned_classes}

    student_map: dict[UUID, User] = {}
    student_class_names: dict[UUID, list[str]] = {}
    if target_class_ids:
        mem_rows = list(
            (
                await db.execute(
                    select(ClassStudent)
                    .options(selectinload(ClassStudent.student))
                    .where(ClassStudent.class_id.in_(target_class_ids))
                )
            )
            .scalars()
            .all()
        )
        for m in mem_rows:
            student_map[m.student_id] = m.student
            cname = class_name_map.get(m.class_id, "")
            if cname:
                lst = student_class_names.setdefault(m.student_id, [])
                if cname not in lst:
                    lst.append(cname)

    students_sorted = sorted(
        student_map.values(),
        key=lambda u: ((u.student_no or u.username or ""), u.display_name),
    )
    student_ids = [u.id for u in students_sorted]
    sorted_items = sorted(aset.items, key=lambda x: x.sort_order)
    asg_ids = [it.assignment_id for it in sorted_items]

    set_sub_map: dict[UUID, SetSubmission] = {}
    if student_ids:
        ss_rows = list(
            (
                await db.execute(
                    select(SetSubmission).where(
                        SetSubmission.set_id == aset.id,
                        SetSubmission.student_id.in_(student_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        set_sub_map = {ss.student_id: ss for ss in ss_rows}

    subs_by_stu_asg: dict[tuple[UUID, UUID], list[Submission]] = {}
    if student_ids and asg_ids:
        sub_rows = list(
            (
                await db.execute(
                    select(Submission)
                    .options(selectinload(Submission.review_report))
                    .where(
                        Submission.student_id.in_(student_ids),
                        Submission.assignment_id.in_(asg_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        for sub in sub_rows:
            subs_by_stu_asg.setdefault((sub.student_id, sub.assignment_id), []).append(sub)

    all_rows: list[TeacherSetStudentRowDTO] = []
    submitted_cnt = 0
    pending_cnt = 0
    correct_cnt = 0
    returned_cnt = 0
    in_progress_cnt = 0
    ai_scores_for_avg: list[float] = []
    final_scores_for_avg: list[float] = []

    # 跨题高频失败用例与 AI Rubric 维度失分薄弱项聚合
    case_meta_by_asg: dict[tuple[UUID, str], dict[str, Any]] = {}
    rubric_meta_by_asg: dict[tuple[UUID, str], dict[str, Any]] = {}
    for it in sorted_items:
        asg = it.assignment
        for idx, c in enumerate(asg.test_cases_config or []):
            if isinstance(c, dict) and "case_id" in c:
                cid = str(c["case_id"])
                case_meta_by_asg[(asg.id, cid)] = {
                    "assignment_title": asg.title,
                    "name": c.get("name"),
                    "is_public": bool(c.get("is_public", True)),
                    "order": idx,
                }
        for r in asg.rubric_config or []:
            if isinstance(r, dict) and "item_id" in r:
                rid = str(r["item_id"])
                rubric_meta_by_asg[(asg.id, rid)] = {
                    "assignment_title": asg.title,
                    "title": str(r.get("title") or rid),
                    "max_score": float(r.get("max_score") or 0.0),
                }

    set_case_fail: dict[tuple[UUID, str], int] = {}
    set_case_eval: dict[tuple[UUID, str], int] = {}
    set_case_dyn_meta: dict[tuple[UUID, str], dict[str, Any]] = {}
    set_rubric_sum: dict[tuple[UUID, str], float] = {}
    set_rubric_cnt: dict[tuple[UUID, str], int] = {}
    set_rubric_dyn: dict[tuple[UUID, str], dict[str, Any]] = {}

    for stu in students_sorted:
        ss = set_sub_map.get(stu.id)
        st = SetSubmissionStatus(ss.status) if ss is not None else SetSubmissionStatus.IN_PROGRESS
        if st == SetSubmissionStatus.PENDING_TEACHER:
            pending_cnt += 1
            submitted_cnt += 1
        elif st == SetSubmissionStatus.CORRECT:
            correct_cnt += 1
            submitted_cnt += 1
        elif st == SetSubmissionStatus.RETURNED:
            returned_cnt += 1
            submitted_cnt += 1
        else:
            in_progress_cnt += 1

        snap_by_asg: dict[str, dict[str, Any]] = {}
        if ss is not None and isinstance(ss.item_snapshots, list):
            for entry in ss.item_snapshots:
                if isinstance(entry, dict) and entry.get("assignment_id"):
                    snap_by_asg[str(entry["assignment_id"])] = entry

        item_scores_dto: list[TeacherSetStudentItemScoreDTO] = []
        stu_ai_passed = 0
        raw_ai_sum = 0.0
        for it in sorted_items:
            asg = it.assignment
            grp = subs_by_stu_asg.get((stu.id, asg.id), [])
            latest = max(grp, key=lambda s: s.version_no) if grp else None
            best = pick_best_ai_passed_submission(grp)
            snap = snap_by_asg.get(str(asg.id))

            if latest is not None and latest.review_report is not None:
                rep = latest.review_report
                evidence = rep.tool_evidence if isinstance(rep.tool_evidence, dict) else {}
                tests_obj = evidence.get("tests") if isinstance(evidence, dict) else None
                case_results = (
                    tests_obj.get("case_results") if isinstance(tests_obj, dict) else None
                )
                if isinstance(case_results, list):
                    seen_cids: set[str] = set()
                    for cr in case_results:
                        if not isinstance(cr, dict) or "case_id" not in cr:
                            continue
                        cid = str(cr["case_id"])
                        if cid in seen_cids:
                            continue
                        seen_cids.add(cid)
                        ckey = (asg.id, cid)
                        set_case_eval[ckey] = set_case_eval.get(ckey, 0) + 1
                        if not bool(cr.get("passed", False)):
                            set_case_fail[ckey] = set_case_fail.get(ckey, 0) + 1
                        if ckey not in set_case_dyn_meta:
                            set_case_dyn_meta[ckey] = {
                                "assignment_title": asg.title,
                                "name": cr.get("name"),
                                "is_public": bool(cr.get("is_public", True)),
                                "order": 9999,
                            }

                if (
                    isinstance(rep.rubric_scores, list)
                    and not rep.short_circuited
                    and not rep.is_degraded
                ):
                    for rs in rep.rubric_scores:
                        if not isinstance(rs, dict) or "item_id" not in rs:
                            continue
                        rid = str(rs["item_id"])
                        rkey = (asg.id, rid)
                        raw_sc = rs.get("awarded_score")
                        if raw_sc is None:
                            raw_sc = rs.get("score")
                        sc_val = float(raw_sc or 0.0)
                        max_val = float(rs.get("max_score") or 0.0)
                        if max_val <= 0:
                            max_val = float(rubric_meta_by_asg.get(rkey, {}).get("max_score", 0.0))
                        if max_val > 0:
                            set_rubric_sum[rkey] = set_rubric_sum.get(rkey, 0.0) + sc_val
                            set_rubric_cnt[rkey] = set_rubric_cnt.get(rkey, 0) + 1
                            if rkey not in set_rubric_dyn:
                                set_rubric_dyn[rkey] = {
                                    "assignment_title": asg.title,
                                    "title": str(rs.get("title") or rid),
                                    "max_score": max_val,
                                }

            snap_sub_id: UUID | None = None
            if snap and snap.get("submission_id"):
                try:
                    snap_sub_id = UUID(str(snap["submission_id"]))
                except ValueError:
                    snap_sub_id = None

            if st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT) and snap:
                b_ai = float(snap.get("ai_score", 0.0))
                f_sc = float(snap["final_score"]) if snap.get("final_score") is not None else None
                passed = True
                resolved_best_sub_id = snap_sub_id or (best.id if best is not None else None)
            else:
                b_ai = (
                    float(best.review_report.ai_score)
                    if (best is not None and best.review_report is not None)
                    else None
                )
                f_sc = None
                passed = b_ai is not None
                resolved_best_sub_id = best.id if best is not None else None

            if passed and b_ai is not None:
                stu_ai_passed += 1
                part = compute_weighted_part(b_ai, float(asg.max_score), float(it.weight_percent))
                raw_ai_sum += part
                w_sc = round(
                    compute_weighted_part(
                        f_sc if f_sc is not None else b_ai,
                        float(asg.max_score),
                        float(it.weight_percent),
                    ),
                    2,
                )
            else:
                w_sc = 0.0

            item_scores_dto.append(
                TeacherSetStudentItemScoreDTO(
                    assignment_id=asg.id,
                    is_ai_passed=passed,
                    best_ai_score=b_ai,
                    final_score=f_sc,
                    weighted_score=w_sc,
                    latest_status=(
                        StudentAssignmentViewStatus(latest.status)
                        if latest is not None
                        else StudentAssignmentViewStatus.UNSUBMITTED
                    ),
                    latest_submission_id=latest.id if latest is not None else None,
                    best_submission_id=resolved_best_sub_id,
                )
            )

        ai_w = (
            float(ss.ai_weighted_score)
            if (
                ss is not None
                and ss.ai_weighted_score is not None
                and st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT)
            )
            else round(min(100.0, max(0.0, raw_ai_sum)), 2)
        )
        final_w = (
            float(ss.final_weighted_score)
            if (ss is not None and ss.final_weighted_score is not None)
            else None
        )
        if st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT):
            ai_scores_for_avg.append(ai_w)
        if final_w is not None:
            final_scores_for_avg.append(final_w)

        all_rows.append(
            TeacherSetStudentRowDTO(
                student_id=stu.id,
                display_name=stu.display_name,
                student_no=stu.student_no,
                class_names=sorted(student_class_names.get(stu.id, [])),
                set_submission_id=ss.id if ss is not None else None,
                status=st,
                ai_passed_count=stu_ai_passed,
                item_count=len(sorted_items),
                ai_weighted_score=ai_w,
                final_weighted_score=final_w,
                submitted_at=ss.submitted_at if ss is not None else None,
                reviewed_at=ss.reviewed_at if ss is not None else None,
                item_scores=item_scores_dto,
            )
        )

    filtered_rows = all_rows
    if status_filter is not None:
        filtered_rows = [r for r in filtered_rows if r.status == status_filter]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        filtered_rows = [
            r
            for r in filtered_rows
            if kw in r.display_name.lower()
            or (r.student_no is not None and kw in r.student_no.lower())
        ]

    # 聚合跨题 Top 5 高频失败测试用例
    failed_case_rank: list[tuple[int, float, int, str, TeacherSetTopFailedCaseDTO]] = []
    for (aid, cid), fail_cnt in set_case_fail.items():
        if fail_cnt <= 0:
            continue
        eval_cnt = max(fail_cnt, set_case_eval.get((aid, cid), fail_cnt))
        fail_rate = round(fail_cnt / eval_cnt, 4)
        meta = case_meta_by_asg.get((aid, cid)) or set_case_dyn_meta.get((aid, cid)) or {}
        dto = TeacherSetTopFailedCaseDTO(
            assignment_id=aid,
            assignment_title=str(meta.get("assignment_title") or ""),
            case_id=cid,
            name=meta.get("name"),
            is_public=bool(meta.get("is_public", True)),
            fail_count=fail_cnt,
            evaluated_count=eval_cnt,
            fail_rate=fail_rate,
        )
        failed_case_rank.append((-fail_cnt, -fail_rate, int(meta.get("order", 9999)), cid, dto))
    failed_case_rank.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    top_failed_cases = [item[4] for item in failed_case_rank[:5]]

    # 聚合 AI Rubric 维度薄弱项（按平均得分率升序取 Top 6）
    rubric_rank: list[tuple[float, int, str, TeacherSetRubricWeaknessDTO]] = []
    for (aid, rid), total_sc in set_rubric_sum.items():
        cnt = set_rubric_cnt.get((aid, rid), 0)
        if cnt <= 0:
            continue
        meta = rubric_meta_by_asg.get((aid, rid)) or set_rubric_dyn.get((aid, rid)) or {}
        max_sc = float(meta.get("max_score") or 0.0)
        if max_sc <= 0:
            continue
        avg_sc = round(total_sc / cnt, 2)
        avg_rate = round(min(1.0, max(0.0, avg_sc / max_sc)), 4)
        dto = TeacherSetRubricWeaknessDTO(
            assignment_id=aid,
            assignment_title=str(meta.get("assignment_title") or ""),
            item_id=rid,
            title=str(meta.get("title") or rid),
            avg_score=avg_sc,
            max_score=max_sc,
            avg_rate=avg_rate,
            sample_count=cnt,
        )
        rubric_rank.append((avg_rate, -cnt, rid, dto))
    rubric_rank.sort(key=lambda x: (x[0], x[1], x[2]))
    rubric_weaknesses = [item[3] for item in rubric_rank[:6]]

    # 统计每道题的通过人数、尝试人数、通过率及通过率最高/最低题目
    total_stu_cnt = len(students_sorted)
    passed_cnt_by_asg: dict[UUID, int] = {it.assignment_id: 0 for it in sorted_items}
    attempted_cnt_by_asg: dict[UUID, int] = {it.assignment_id: 0 for it in sorted_items}
    for row in all_rows:
        for sc in row.item_scores:
            if sc.is_ai_passed:
                passed_cnt_by_asg[sc.assignment_id] = (
                    passed_cnt_by_asg.get(sc.assignment_id, 0) + 1
                )
            if sc.latest_status != StudentAssignmentViewStatus.UNSUBMITTED:
                attempted_cnt_by_asg[sc.assignment_id] = (
                    attempted_cnt_by_asg.get(sc.assignment_id, 0) + 1
                )

    stats_item_rates: list[TeacherSetItemPassRateDTO] = []
    item_headers_dto: list[TeacherSetStatsItemHeaderDTO] = []
    for it in sorted_items:
        p_cnt = passed_cnt_by_asg.get(it.assignment_id, 0)
        a_cnt = attempted_cnt_by_asg.get(it.assignment_id, 0)
        p_rate = round(p_cnt / total_stu_cnt, 4) if total_stu_cnt > 0 else 0.0
        stats_item_rates.append(
            TeacherSetItemPassRateDTO(
                assignment_id=it.assignment_id,
                title=it.assignment.title,
                sort_order=it.sort_order,
                weight_percent=float(it.weight_percent),
                passed_count=p_cnt,
                attempted_count=a_cnt,
                total_students=total_stu_cnt,
                pass_rate=p_rate,
            )
        )
        item_headers_dto.append(
            TeacherSetStatsItemHeaderDTO(
                set_item_id=it.id,
                assignment_id=it.assignment_id,
                title=it.assignment.title,
                language=AssignmentLanguage(it.assignment.language),
                weight_percent=float(it.weight_percent),
                ai_pass_threshold=float(it.assignment.ai_pass_threshold),
                max_score=float(it.assignment.max_score),
                passed_count=p_cnt,
                attempted_count=a_cnt,
                pass_rate=p_rate,
            )
        )
    highest_pass_item, lowest_pass_item = _pick_pass_rate_extremes(stats_item_rates)

    return TeacherSetStatsResponse(
        set_id=aset.id,
        title=aset.title,
        deadline=aset.deadline,
        is_published=aset.is_published,
        classes=[
            SetClassBriefDTO(id=c.id, name=c.name, class_code=c.class_code)
            for c in assigned_classes
        ],
        selected_class_id=class_id,
        items=item_headers_dto,
        total_students=total_stu_cnt,
        submitted_count=submitted_cnt,
        pending_teacher_count=pending_cnt,
        correct_count=correct_cnt,
        returned_count=returned_cnt,
        in_progress_count=in_progress_cnt,
        avg_ai_weighted_score=(
            round(sum(ai_scores_for_avg) / len(ai_scores_for_avg), 2)
            if ai_scores_for_avg
            else None
        ),
        avg_final_weighted_score=(
            round(sum(final_scores_for_avg) / len(final_scores_for_avg), 2)
            if final_scores_for_avg
            else None
        ),
        highest_pass_rate_item=highest_pass_item,
        lowest_pass_rate_item=lowest_pass_item,
        top_failed_cases=top_failed_cases,
        rubric_weaknesses=rubric_weaknesses,
        students=filtered_rows,
    )


async def _load_student_class_names_for_sets(
    db: AsyncSession,
    teacher_id: UUID,
    student_ids: set[UUID],
) -> dict[tuple[UUID, UUID], list[str]]:
    """返回 (set_id, student_id) -> 该生所在且归属该套题的班级名称列表。"""
    if not student_ids:
        return {}
    rows = (
        await db.execute(
            select(
                AssignmentSetClass.set_id,
                ClassStudent.student_id,
                CourseClass.name,
            )
            .join(CourseClass, AssignmentSetClass.class_id == CourseClass.id)
            .join(ClassStudent, ClassStudent.class_id == CourseClass.id)
            .where(
                CourseClass.teacher_id == teacher_id,
                ClassStudent.student_id.in_(student_ids),
            )
        )
    ).all()
    mapping: dict[tuple[UUID, UUID], list[str]] = {}
    for sid, stu_id, cname in rows:
        lst = mapping.setdefault((sid, stu_id), [])
        if cname not in lst:
            lst.append(cname)
    for lst in mapping.values():
        lst.sort()
    return mapping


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
    filters = [
        AssignmentSet.teacher_id == teacher.id,
        SetSubmission.status != SetSubmissionStatus.IN_PROGRESS.value,
    ]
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
        filters.append(SetSubmission.set_id == set_id)

    if class_id is not None:
        cls = (
            await db.execute(select(CourseClass).where(CourseClass.id == class_id))
        ).scalar_one_or_none()
        if cls is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标班级不存在")
        if cls.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权查看其他教师班级的核验队列",
            )
        stu_subq = select(ClassStudent.student_id).where(ClassStudent.class_id == class_id)
        set_subq = select(AssignmentSetClass.set_id).where(AssignmentSetClass.class_id == class_id)
        filters.append(SetSubmission.student_id.in_(stu_subq))
        filters.append(SetSubmission.set_id.in_(set_subq))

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
        AssignmentSet.teacher_id == teacher.id,
        SetSubmission.status == SetSubmissionStatus.PENDING_TEACHER.value,
    ]
    if set_id is not None:
        pending_filters.append(SetSubmission.set_id == set_id)
    if class_id is not None:
        pending_filters.append(
            SetSubmission.student_id.in_(
                select(ClassStudent.student_id).where(ClassStudent.class_id == class_id)
            )
        )
        pending_filters.append(
            SetSubmission.set_id.in_(
                select(AssignmentSetClass.set_id).where(AssignmentSetClass.class_id == class_id)
            )
        )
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

    cls_names_map = await _load_student_class_names_for_sets(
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

    cls_names_map = await _load_student_class_names_for_sets(
        db,
        teacher.id,
        {ss.student_id},
    )

    snap_by_asg: dict[str, dict[str, Any]] = {}
    for entry in ss.item_snapshots or []:
        if isinstance(entry, dict) and entry.get("assignment_id"):
            snap_by_asg[str(entry["assignment_id"])] = entry

    # 解析每个绑定提交的上一版本 ID，支持教师一键看版本 Diff
    sub_version_pairs: list[tuple[UUID, int]] = []
    for it in ss.assignment_set.items:
        snap = snap_by_asg.get(str(it.assignment_id))
        if snap and snap.get("version_no") and int(snap["version_no"]) > 1:
            sub_version_pairs.append((it.assignment_id, int(snap["version_no"])))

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
        for aid, ver in sub_version_pairs:
            for pr in prev_rows:
                if pr.assignment_id == aid and pr.version_no < ver:
                    prev_map[aid] = pr.id
                    break

    items_dto: list[TeacherSetReviewItemDetailDTO] = []
    for it in sorted(ss.assignment_set.items, key=lambda x: x.sort_order):
        asg = it.assignment
        snap = snap_by_asg.get(str(asg.id)) or {}
        ai_sc = float(snap.get("ai_score", 0.0))
        final_sc = float(snap["final_score"]) if snap.get("final_score") is not None else None
        sub_id = UUID(str(snap["submission_id"])) if snap.get("submission_id") else None
        ver_no = int(snap["version_no"]) if snap.get("version_no") is not None else None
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
                needs_revision=bool(snap.get("needs_revision", False)),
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
            raw_final_sum += compute_weighted_part(
                item_final,
                item_max,
                effective_weight,
            )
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
                            teacher_comment=req.teacher_comment.strip(),
                            reviewed_at=now,
                        )
                    )
                else:
                    existing_tr.decision = TeacherDecision.CORRECT.value
                    existing_tr.final_score = round(item_final, 2)
                    existing_tr.teacher_comment = req.teacher_comment.strip()
                    existing_tr.reviewed_at = now

        final_weighted = round(min(100.0, max(0.0, raw_final_sum)), 2)
        ss.status = SetSubmissionStatus.CORRECT.value
        ss.final_weighted_score = final_weighted
        ss.item_snapshots = new_snapshots
        ss.teacher_id = teacher.id
        ss.teacher_comment = req.teacher_comment.strip()
        ss.reviewed_at = now
        ss.updated_at = now
    else:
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

        new_snapshots = []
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

    await db.commit()
    await db.refresh(ss)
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
