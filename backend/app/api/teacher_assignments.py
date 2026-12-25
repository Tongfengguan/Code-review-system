"""教师端发题管理与单题学情统计路由模块（接口 6~8）。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.assignments import (
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    TeacherAssignmentDetailResponse,
)
from app.schemas.enums import StudentAssignmentViewStatus
from app.schemas.teacher import TeacherAssignmentStatsResponse
from app.services.assignment_service import create_assignment, update_assignment
from app.services.teacher_service import get_teacher_assignment_stats

router = APIRouter(prefix="/teacher/assignments", tags=["teacher-assignments"])


@router.post(
    "",
    response_model=TeacherAssignmentDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_teacher_assignment(
    payload: AssignmentCreateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherAssignmentDetailResponse:
    """接口 6：教师新建发布课程作业（仅教师，返回 201）。"""
    return await create_assignment(db=db, teacher=current_teacher, req=payload)


@router.put("/{assignment_id}", response_model=TeacherAssignmentDetailResponse)
async def update_teacher_assignment(
    assignment_id: UUID,
    payload: AssignmentUpdateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherAssignmentDetailResponse:
    """接口 7：教师更新已有课程作业配置（仅限作业归属教师）。"""
    return await update_assignment(
        db=db,
        assignment_id=assignment_id,
        teacher=current_teacher,
        req=payload,
    )


@router.get("/{assignment_id}/stats", response_model=TeacherAssignmentStatsResponse)
async def get_assignment_stats(
    assignment_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    status_param: Annotated[str | None, Query(alias="status")] = None,
    keyword: Annotated[str | None, Query(max_length=64)] = None,
) -> TeacherAssignmentStatsResponse:
    """接口 8：教师查询本人作业的单题学情统计、状态分布、高频失败用例 Top 3 与可筛选学生明细。"""
    parsed_status: StudentAssignmentViewStatus | None = None
    if status_param is not None:
        clean = status_param.strip()
        if clean and clean != "all":
            try:
                parsed_status = StudentAssignmentViewStatus(clean)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"非法的学生学情状态筛选值: {clean}",
                ) from exc

    return await get_teacher_assignment_stats(
        db=db,
        assignment_id=assignment_id,
        teacher=current_teacher,
        status_filter=parsed_status,
        keyword=keyword,
    )
