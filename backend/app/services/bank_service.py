"""教师私有题库服务（scope='bank' 且 is_published 恒为 False，对学生完全不可见）。"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assignment import Assignment
from app.models.assignment_set import AssignmentSetItem
from app.models.user import User
from app.schemas.assignments import TeacherAssignmentDetailResponse
from app.schemas.bank import (
    BankProblemDetailResponse,
    BankProblemListItemResponse,
    BankProblemUpsertRequest,
)
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    AssignmentScope,
    BankProblemStatus,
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


async def _get_owned_bank_problem(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
) -> Assignment:
    prob = (
        await db.execute(
            select(Assignment).where(
                Assignment.id == problem_id,
                Assignment.scope == AssignmentScope.BANK.value,
            )
        )
    ).scalar_one_or_none()
    if prob is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标题库题目不存在")
    if prob.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权访问其他教师私有题库中的题目",
        )
    return prob


async def _count_sets_using_problems(
    db: AsyncSession,
    problem_ids: list[UUID],
) -> dict[UUID, int]:
    if not problem_ids:
        return {}
    rows = (
        await db.execute(
            select(
                AssignmentSetItem.source_problem_id,
                func.count(func.distinct(AssignmentSetItem.set_id)),
            )
            .where(AssignmentSetItem.source_problem_id.in_(problem_ids))
            .group_by(AssignmentSetItem.source_problem_id)
        )
    ).all()
    return {row[0]: int(row[1] or 0) for row in rows if row[0] is not None}


def _to_bank_detail(prob: Assignment, used_count: int = 0) -> BankProblemDetailResponse:
    return BankProblemDetailResponse(
        id=prob.id,
        teacher_id=prob.teacher_id,
        title=prob.title,
        description_md=prob.description_md,
        language=AssignmentLanguage(prob.language),
        starter_code=prob.starter_code,
        reference_solution=prob.reference_solution,
        entry_signature=prob.entry_signature or {},
        rubric_config=prob.rubric_config or [],
        test_cases_config=prob.test_cases_config or [],
        ai_pass_threshold=float(prob.ai_pass_threshold),
        max_score=float(prob.max_score),
        policy_level=AssignmentPolicyLevel(prob.policy_level),
        bank_status=BankProblemStatus(prob.bank_status),
        used_in_sets_count=used_count,
        created_at=prob.created_at,
        updated_at=prob.updated_at,
    )


async def list_bank_problems(
    db: AsyncSession,
    teacher: User,
    *,
    bank_status: BankProblemStatus | None = None,
    language: AssignmentLanguage | None = None,
    keyword: str | None = None,
) -> list[BankProblemListItemResponse]:
    stmt = (
        select(Assignment)
        .where(
            Assignment.teacher_id == teacher.id,
            Assignment.scope == AssignmentScope.BANK.value,
        )
        .order_by(Assignment.updated_at.desc(), Assignment.id.asc())
    )
    if bank_status is not None:
        stmt = stmt.where(Assignment.bank_status == bank_status.value)
    if language is not None:
        stmt = stmt.where(Assignment.language == language.value)

    problems = list((await db.execute(stmt)).scalars().all())
    kw = (keyword or "").strip().lower()
    if kw:
        problems = [
            p
            for p in problems
            if kw in p.title.lower() or kw in p.language.lower()
        ]

    used_map = await _count_sets_using_problems(db, [p.id for p in problems])
    result: list[BankProblemListItemResponse] = []
    for p in problems:
        pub_cnt, hid_cnt = _count_cases(p.test_cases_config)
        result.append(
            BankProblemListItemResponse(
                id=p.id,
                teacher_id=p.teacher_id,
                title=p.title,
                language=AssignmentLanguage(p.language),
                entry_signature=p.entry_signature or {},
                ai_pass_threshold=float(p.ai_pass_threshold),
                max_score=float(p.max_score),
                policy_level=AssignmentPolicyLevel(p.policy_level),
                bank_status=BankProblemStatus(p.bank_status),
                public_case_count=pub_cnt,
                hidden_case_count=hid_cnt,
                used_in_sets_count=used_map.get(p.id, 0),
                created_at=p.created_at,
                updated_at=p.updated_at,
            )
        )
    return result


async def get_bank_problem_detail(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
) -> BankProblemDetailResponse:
    prob = await _get_owned_bank_problem(db, problem_id, teacher)
    used_map = await _count_sets_using_problems(db, [prob.id])
    return _to_bank_detail(prob, used_count=used_map.get(prob.id, 0))


async def create_bank_problem(
    db: AsyncSession,
    teacher: User,
    req: BankProblemUpsertRequest,
) -> BankProblemDetailResponse:
    now = datetime.now(UTC)
    clean_ref = (
        normalize_newlines(req.reference_solution)
        if req.reference_solution is not None and req.reference_solution.strip()
        else None
    )
    prob = Assignment(
        teacher_id=teacher.id,
        title=req.title.strip(),
        description_md=normalize_newlines(req.description_md),
        language=req.language.value,
        starter_code=normalize_newlines(req.starter_code),
        reference_solution=clean_ref,
        entry_signature=_dump_entry_signature(req.entry_signature, req.language),
        rubric_config=[r.model_dump(mode="json") for r in req.rubric_config],
        test_cases_config=[c.model_dump(mode="json") for c in req.test_cases_config],
        ai_pass_threshold=float(req.ai_pass_threshold),
        max_score=float(req.max_score),
        policy_level=req.policy_level.value,
        deadline=None,
        is_published=False,  # 私有题库题目恒为未发布，对学生绝对不可见
        scope=AssignmentScope.BANK.value,
        bank_status=req.bank_status.value,
        source_problem_id=None,
        created_at=now,
        updated_at=now,
    )
    db.add(prob)
    await db.commit()
    await db.refresh(prob)
    return _to_bank_detail(prob, used_count=0)


async def update_bank_problem(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
    req: BankProblemUpsertRequest,
) -> BankProblemDetailResponse:
    prob = await _get_owned_bank_problem(db, problem_id, teacher)
    clean_ref = (
        normalize_newlines(req.reference_solution)
        if req.reference_solution is not None and req.reference_solution.strip()
        else None
    )
    prob.title = req.title.strip()
    prob.description_md = normalize_newlines(req.description_md)
    prob.language = req.language.value
    prob.starter_code = normalize_newlines(req.starter_code)
    prob.reference_solution = clean_ref
    prob.entry_signature = _dump_entry_signature(req.entry_signature, req.language)
    prob.rubric_config = [r.model_dump(mode="json") for r in req.rubric_config]
    prob.test_cases_config = [c.model_dump(mode="json") for c in req.test_cases_config]
    prob.ai_pass_threshold = float(req.ai_pass_threshold)
    prob.max_score = float(req.max_score)
    prob.policy_level = req.policy_level.value
    prob.bank_status = req.bank_status.value
    prob.is_published = False  # 始终保持私有隔离
    prob.scope = AssignmentScope.BANK.value
    prob.updated_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(prob)
    used_map = await _count_sets_using_problems(db, [prob.id])
    return _to_bank_detail(prob, used_count=used_map.get(prob.id, 0))


async def delete_bank_problem(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
) -> None:
    prob = await _get_owned_bank_problem(db, problem_id, teacher)
    await db.delete(prob)
    await db.commit()


async def clone_bank_problem(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
) -> BankProblemDetailResponse:
    """将私有题库中的某道题目深拷贝为一份新的编辑中草稿，便于快速衍生变体题。"""
    src = await _get_owned_bank_problem(db, problem_id, teacher)
    now = datetime.now(UTC)
    base_title = src.title.strip()
    suffix = "（副本）"
    new_title = (
        (base_title[: 128 - len(suffix)] + suffix)
        if len(base_title) + len(suffix) > 128
        else f"{base_title}{suffix}"
    )

    cloned = Assignment(
        teacher_id=teacher.id,
        title=new_title,
        description_md=src.description_md,
        language=src.language,
        starter_code=src.starter_code,
        reference_solution=src.reference_solution,
        entry_signature=copy.deepcopy(src.entry_signature or {}),
        rubric_config=copy.deepcopy(src.rubric_config or []),
        test_cases_config=copy.deepcopy(src.test_cases_config or []),
        ai_pass_threshold=float(src.ai_pass_threshold),
        max_score=float(src.max_score),
        policy_level=src.policy_level,
        deadline=None,
        is_published=False,
        scope=AssignmentScope.BANK.value,
        bank_status=BankProblemStatus.DRAFT.value,
        source_problem_id=src.id,
        created_at=now,
        updated_at=now,
    )
    db.add(cloned)
    await db.commit()
    await db.refresh(cloned)
    return _to_bank_detail(cloned, used_count=0)


async def publish_bank_problem_to_public(
    db: AsyncSession,
    problem_id: UUID,
    teacher: User,
) -> TeacherAssignmentDetailResponse:
    """将私有题库中「已完成 (ready)」的题目独立快照发布为长期开放的公开练习题。"""
    src = await _get_owned_bank_problem(db, problem_id, teacher)
    if src.bank_status != BankProblemStatus.READY.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "仅「已完成 (ready)」状态的私有题库题目可发布至公开题库，"
                "请先完善配置并标记为已完成"
            ),
        )
    now = datetime.now(UTC)
    clean_title = src.title.removeprefix("[题库]").strip() or src.title.strip()

    pub_asg = Assignment(
        teacher_id=teacher.id,
        title=clean_title[:128],
        description_md=src.description_md,
        language=src.language,
        starter_code=src.starter_code,
        reference_solution=src.reference_solution,
        entry_signature=copy.deepcopy(src.entry_signature or {}),
        rubric_config=copy.deepcopy(src.rubric_config or []),
        test_cases_config=copy.deepcopy(src.test_cases_config or []),
        ai_pass_threshold=float(src.ai_pass_threshold),
        max_score=float(src.max_score),
        policy_level=src.policy_level,
        deadline=None,
        is_published=True,
        scope=AssignmentScope.PUBLIC.value,
        bank_status=BankProblemStatus.READY.value,
        source_problem_id=src.id,
        created_at=now,
        updated_at=now,
    )
    db.add(pub_asg)
    await db.commit()
    await db.refresh(pub_asg)
    return TeacherAssignmentDetailResponse.model_validate(pub_asg).model_copy(
        update={"is_public_training": True}
    )
