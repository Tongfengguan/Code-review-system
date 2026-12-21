"""作业大厅列表与角色隔离详情路由模块（接口 3~4）。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.assignments import (
    AssignmentListItemResponse,
    StudentAssignmentDetailResponse,
    TeacherAssignmentDetailResponse,
)
from app.services.assignment_service import (
    get_assignment_detail_for_user,
    list_assignments_for_user,
)

router = APIRouter(prefix="/assignments", tags=["assignments"])


@router.get("", response_model=list[AssignmentListItemResponse])
async def list_assignments(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[AssignmentListItemResponse]:
    """接口 3：查询作业列表（聚合通过人数、参与人数与本人最新提交状态）。"""
    return await list_assignments_for_user(db=db, current_user=current_user)


@router.get(
    "/{assignment_id}",
    response_model=StudentAssignmentDetailResponse | TeacherAssignmentDetailResponse,
)
async def get_assignment_detail(
    assignment_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentAssignmentDetailResponse | TeacherAssignmentDetailResponse:
    """接口 4：查询作业详情（学生视角彻底剥离隐藏用例及 expected，教师视角返回全量配置）。"""
    return await get_assignment_detail_for_user(
        db=db,
        assignment_id=assignment_id,
        current_user=current_user,
    )
