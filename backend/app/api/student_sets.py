"""学生端班级作业套题查询、加权总分预览与整组门控提交路由模块。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_student
from app.models.user import User
from app.schemas.sets import (
    StudentSetDetailResponse,
    StudentSetListItemResponse,
    StudentSetSubmitResponse,
)
from app.services.set_service import (
    get_student_set_detail,
    list_student_sets,
    submit_student_set,
)

router = APIRouter(prefix="/sets", tags=["student-sets"])


@router.get("", response_model=list[StudentSetListItemResponse])
async def get_my_assignment_sets(
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[StudentSetListItemResponse]:
    """查询当前学生所在班级收到的全部已发布作业套题（含进度与实时加权总分）。"""
    return await list_student_sets(db=db, student=current_student)


@router.get("/{set_id}", response_model=StudentSetDetailResponse)
async def get_my_assignment_set_detail(
    set_id: UUID,
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentSetDetailResponse:
    """查看套题详情（每题权重、历史最高 AI 达标分、折算加权分与整组提交门槛检查）。"""
    return await get_student_set_detail(db=db, set_id=set_id, student=current_student)


@router.post("/{set_id}/submit", response_model=StudentSetSubmitResponse)
async def submit_my_assignment_set(
    set_id: UUID,
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentSetSubmitResponse:
    """提交整组作业（后端强校验所有题目均已完成且 AI 达标，取历史最高 AI 分计算加权总分送审）。"""
    return await submit_student_set(db=db, set_id=set_id, student=current_student)
