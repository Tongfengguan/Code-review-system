"""作业题解区 REST 路由模块（列表、发布、编辑、删除）。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.solutions import (
    SolutionListResponse,
    SolutionPostCreateRequest,
    SolutionPostItemResponse,
    SolutionPostUpdateRequest,
)
from app.services.solution_service import (
    create_solution_post,
    delete_solution_post,
    list_solutions,
    update_solution_post,
)

router = APIRouter(prefix="/assignments/{assignment_id}/solutions", tags=["solutions"])


@router.get("", response_model=SolutionListResponse)
async def get_assignment_solutions(
    assignment_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SolutionListResponse:
    """获取指定作业的题解列表（含解锁门控状态）。"""
    return await list_solutions(db=db, assignment_id=assignment_id, current_user=current_user)


@router.post(
    "",
    response_model=SolutionPostItemResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_assignment_solution(
    assignment_id: UUID,
    payload: SolutionPostCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SolutionPostItemResponse:
    """在指定作业下发布一篇题解。"""
    return await create_solution_post(
        db=db,
        assignment_id=assignment_id,
        current_user=current_user,
        req=payload,
    )


@router.put("/{post_id}", response_model=SolutionPostItemResponse)
async def put_assignment_solution(
    assignment_id: UUID,
    post_id: UUID,
    payload: SolutionPostUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SolutionPostItemResponse:
    """编辑本人发布的题解。"""
    return await update_solution_post(
        db=db,
        assignment_id=assignment_id,
        post_id=post_id,
        current_user=current_user,
        req=payload,
    )


@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment_solution(
    assignment_id: UUID,
    post_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """删除题解（作者本人或作业归属教师）。"""
    await delete_solution_post(
        db=db,
        assignment_id=assignment_id,
        post_id=post_id,
        current_user=current_user,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
