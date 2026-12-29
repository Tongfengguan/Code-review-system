"""教师私有题库路由模块（仅本人可见，对学生完全不可见）。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.assignments import TeacherAssignmentDetailResponse
from app.schemas.bank import (
    BankProblemDetailResponse,
    BankProblemListItemResponse,
    BankProblemUpsertRequest,
)
from app.schemas.enums import AssignmentLanguage, BankProblemStatus
from app.services.bank_service import (
    clone_bank_problem,
    create_bank_problem,
    delete_bank_problem,
    get_bank_problem_detail,
    list_bank_problems,
    publish_bank_problem_to_public,
    update_bank_problem,
)

router = APIRouter(prefix="/teacher/bank", tags=["teacher-bank"])


@router.get("", response_model=list[BankProblemListItemResponse])
async def get_bank_problems(
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    bank_status: Annotated[str | None, Query()] = None,
    language: Annotated[AssignmentLanguage | None, Query()] = None,
    keyword: Annotated[str | None, Query(max_length=128)] = None,
) -> list[BankProblemListItemResponse]:
    """查询当前教师私有题库列表（支持按 draft/ready、语言、关键字筛选）。"""
    parsed_status: BankProblemStatus | None = None
    if bank_status is not None and bank_status.strip() and bank_status.strip() != "all":
        try:
            parsed_status = BankProblemStatus(bank_status.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"非法的题库状态筛选值: {bank_status}",
            ) from exc

    return await list_bank_problems(
        db=db,
        teacher=current_teacher,
        bank_status=parsed_status,
        language=language,
        keyword=keyword,
    )


@router.post("", response_model=BankProblemDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_problem_in_bank(
    payload: BankProblemUpsertRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> BankProblemDetailResponse:
    """在教师私有题库中新建题目（可保存为编辑中 draft 或直接标为已完成 ready）。"""
    return await create_bank_problem(db=db, teacher=current_teacher, req=payload)


@router.get("/{problem_id}", response_model=BankProblemDetailResponse)
async def get_problem_from_bank(
    problem_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> BankProblemDetailResponse:
    """查看私有题库单题完整配置（仅归属教师）。"""
    return await get_bank_problem_detail(db=db, problem_id=problem_id, teacher=current_teacher)


@router.put("/{problem_id}", response_model=BankProblemDetailResponse)
async def update_problem_in_bank(
    problem_id: UUID,
    payload: BankProblemUpsertRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> BankProblemDetailResponse:
    """更新私有题库单题配置或切换编辑状态（draft <-> ready）。"""
    return await update_bank_problem(
        db=db,
        problem_id=problem_id,
        teacher=current_teacher,
        req=payload,
    )


@router.delete("/{problem_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_problem_from_bank(
    problem_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """删除私有题库题目（不影响已通过快照发布到套题的副本）。"""
    await delete_bank_problem(db=db, problem_id=problem_id, teacher=current_teacher)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{problem_id}/clone",
    response_model=BankProblemDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def clone_problem_in_bank(
    problem_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> BankProblemDetailResponse:
    """将私有题库题目复制为一份新的编辑中草稿。"""
    return await clone_bank_problem(db=db, problem_id=problem_id, teacher=current_teacher)


@router.post(
    "/{problem_id}/publish-public",
    response_model=TeacherAssignmentDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def publish_problem_from_bank_to_public(
    problem_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherAssignmentDetailResponse:
    """将私有题库已完成题目发布一份独立快照至公开练习题库。"""
    return await publish_bank_problem_to_public(
        db=db,
        problem_id=problem_id,
        teacher=current_teacher,
    )
