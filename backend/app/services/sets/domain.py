"""作业套题领域公共工具：加权算分、最优 AI 提交选取、快照解析与学生套题上下文构建。"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.assignment import Assignment
from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent, CourseClass
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.assignments import (
    StudentAssignmentSetContextDTO,
    StudentSetSiblingNavDTO,
)
from app.schemas.enums import (
    AssignmentScope,
    BankProblemStatus,
    SetSubmissionStatus,
    SubmissionStatus,
)
from app.schemas.sets import SetItemSnapshot, TeacherSetItemPassRateDTO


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


def parse_item_snapshots(raw_snapshots: Any) -> dict[str, SetItemSnapshot]:
    """将 SetSubmission.item_snapshots JSONB 解析为 {assignment_id_str: SetItemSnapshot}。"""
    snap_by_asg: dict[str, SetItemSnapshot] = {}
    if not isinstance(raw_snapshots, list):
        return snap_by_asg
    for entry in raw_snapshots:
        if isinstance(entry, dict) and entry.get("assignment_id"):
            normalized = {**entry, "assignment_id": str(entry["assignment_id"])}
            snap = SetItemSnapshot.model_validate(normalized)
            snap_by_asg[snap.assignment_id] = snap
    return snap_by_asg


def parse_uuid_or_none(raw_val: str | None) -> UUID | None:
    """安全解析 UUID 字符串，非法或空值返回 None。"""
    if not raw_val:
        return None
    try:
        return UUID(str(raw_val))
    except ValueError:
        return None


def clone_bank_problem_to_set_item(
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


async def get_teacher_owned_set(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
) -> AssignmentSet:
    """加载套题及其班级与题目明细，严格校验归属当前教师。"""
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


async def validate_teacher_classes(
    db: AsyncSession,
    teacher: User,
    class_ids: list[UUID],
) -> list[CourseClass]:
    """校验传入班级 ID 均存在且归属当前教师。"""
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


async def load_ready_bank_problems(
    db: AsyncSession,
    teacher: User,
    problem_ids: list[UUID],
) -> dict[UUID, Assignment]:
    """校验并加载教师私有题库中处于 ready 状态的原题映射。"""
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


async def has_set_student_activity(db: AsyncSession, aset: AssignmentSet) -> bool:
    """判定套题是否已存在任何整组提交或子题作答记录。"""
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


def pick_pass_rate_extremes(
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


async def load_student_enrolled_class_ids(db: AsyncSession, student_id: UUID) -> set[UUID]:
    """查询学生当前已加入的全部班级 ID 集合。"""
    rows = (
        await db.execute(
            select(ClassStudent.class_id).where(ClassStudent.student_id == student_id)
        )
    ).scalars().all()
    return set(rows)


async def load_student_class_names_for_sets(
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


async def build_student_assignment_set_context(
    db: AsyncSession,
    asg: Assignment,
    student: User,
) -> tuple[StudentAssignmentSetContextDTO | None, datetime | None]:
    """为套题子题装配工作台所需的套题上下文、同套切题导航与有效截止时间。"""
    if asg.scope != AssignmentScope.SET_ITEM.value:
        return None, asg.deadline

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
    if item_row is None or item_row.assignment_set is None:
        return None, asg.deadline

    aset = item_row.assignment_set
    effective_deadline = aset.deadline
    ss = (
        await db.execute(
            select(SetSubmission).where(
                SetSubmission.set_id == aset.id,
                SetSubmission.student_id == student.id,
            )
        )
    ).scalar_one_or_none()
    set_st = (
        SetSubmissionStatus(ss.status) if ss is not None else SetSubmissionStatus.IN_PROGRESS
    )
    is_set_locked = set_st in (
        SetSubmissionStatus.PENDING_TEACHER,
        SetSubmissionStatus.CORRECT,
    )
    snap_by_asg = parse_item_snapshots(ss.item_snapshots if ss is not None else None)

    sib_ids = [it.assignment_id for it in aset.items]
    sib_subs = list(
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
                    Submission.student_id == student.id,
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
            and bool(snap.needs_revision)
            if snap is not None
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
        float(cur_snap.ai_score)
        if (is_set_locked and cur_snap is not None)
        else best_score_by_asg.get(asg.id)
    )
    cur_rev = (
        set_st == SetSubmissionStatus.RETURNED
        and not cur_passed
        and bool(cur_snap.needs_revision)
        if cur_snap is not None
        else False
    )
    ctx = StudentAssignmentSetContextDTO(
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
    return ctx, effective_deadline
