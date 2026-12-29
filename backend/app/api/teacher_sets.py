"""教师端作业组卷（套题管理）与分班学情统计路由模块。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.enums import SetSubmissionStatus
from app.schemas.sets import (
    AssignmentSetCreateRequest,
    AssignmentSetUpdateRequest,
    TeacherSetDetailResponse,
    TeacherSetListItemResponse,
    TeacherSetStatsResponse,
)
from app.services.set_service import (
    create_teacher_set,
    delete_teacher_set,
    get_teacher_set_detail,
    get_teacher_set_stats,
    list_teacher_sets,
    update_teacher_set,
)

router = APIRouter(prefix="/teacher/sets", tags=["teacher-sets"])


@router.get("", response_model=list[TeacherSetListItemResponse])
async def get_teacher_sets(
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    class_id: Annotated[UUID | None, Query()] = None,
    is_published: Annotated[bool | None, Query()] = None,
    keyword: Annotated[str | None, Query(max_length=128)] = None,
) -> list[TeacherSetListItemResponse]:
    """查询当前教师创建的作业套题列表（支持按班级、发布状态与关键词筛选）。"""
    return await list_teacher_sets(
        db=db,
        teacher=current_teacher,
        class_id=class_id,
        is_published=is_published,
        keyword=keyword,
    )


@router.post("", response_model=TeacherSetDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_set(
    payload: AssignmentSetCreateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherSetDetailResponse:
    """教师从私有题库拉取题目组卷，按百分比权重（总和=100%）创建作业套题并可多班发布。"""
    return await create_teacher_set(db=db, teacher=current_teacher, req=payload)


@router.get("/{set_id}", response_model=TeacherSetDetailResponse)
async def get_set_detail(
    set_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherSetDetailResponse:
    """获取作业套题完整配置（目标班级与各题百分比权重）。"""
    return await get_teacher_set_detail(db=db, set_id=set_id, teacher=current_teacher)


@router.put("/{set_id}", response_model=TeacherSetDetailResponse)
async def update_set(
    set_id: UUID,
    payload: AssignmentSetUpdateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherSetDetailResponse:
    """更新作业套题配置、发布状态、发布班级或题目权重。"""
    return await update_teacher_set(
        db=db,
        set_id=set_id,
        teacher=current_teacher,
        req=payload,
    )


@router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_set(
    set_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """删除作业套题及其快照题目副本（不影响私有题库原题）。"""
    await delete_teacher_set(db=db, set_id=set_id, teacher=current_teacher)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{set_id}/stats", response_model=TeacherSetStatsResponse)
async def get_set_stats(
    set_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    class_id: Annotated[UUID | None, Query()] = None,
    status_param: Annotated[str | None, Query(alias="status")] = None,
    keyword: Annotated[str | None, Query(max_length=64)] = None,
) -> TeacherSetStatsResponse:
    """查看套题各班学生作答进度、单题 AI 达标与加权总分学情统计。"""
    parsed_status: SetSubmissionStatus | None = None
    if status_param is not None and status_param.strip() and status_param.strip() != "all":
        try:
            parsed_status = SetSubmissionStatus(status_param.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"非法的套题学情状态筛选值: {status_param}",
            ) from exc

    return await get_teacher_set_stats(
        db=db,
        set_id=set_id,
        teacher=current_teacher,
        class_id=class_id,
        status_filter=parsed_status,
        keyword=keyword,
    )
