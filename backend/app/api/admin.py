"""系统管理员专属路由模块（/api/v1/admin/*：系统看板、全站账号管理与运维维护）。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db_session, get_db_session_factory
from app.core.security import get_current_admin, get_short_lived_admin
from app.models.user import User
from app.schemas.admin import (
    AdminDashboardResponse,
    AdminResetPasswordRequest,
    AdminResetPasswordResponse,
    AdminRevokeTokensResponse,
    AdminSandboxCleanupResponse,
    AdminUserCreateRequest,
    AdminUserItemDTO,
    AdminUserListResponse,
    AdminUserUpdateRequest,
    AdminZombieRecoveryResponse,
)
from app.schemas.enums import UserRole
from app.services.admin_service import (
    create_admin_user,
    delete_admin_user,
    get_admin_dashboard,
    list_admin_users,
    reset_user_password_by_admin,
    revoke_user_tokens_by_admin,
    trigger_admin_sandbox_cleanup,
    trigger_admin_zombie_recovery,
    update_admin_user,
)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/dashboard", response_model=AdminDashboardResponse)
async def admin_dashboard(
    _admin: Annotated[User, Depends(get_short_lived_admin)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession],
        Depends(get_db_session_factory),
    ],
) -> AdminDashboardResponse:
    """获取系统运行看板总览与基础设施健康状态（仅管理员）。"""
    return await get_admin_dashboard(session_factory=session_factory)


@router.get("/users", response_model=AdminUserListResponse)
async def admin_list_users(
    _admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    role: Annotated[UserRole | None, Query()] = None,
    keyword: Annotated[str | None, Query(max_length=64)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AdminUserListResponse:
    """分页检索全站账号列表（仅管理员）。"""
    return await list_admin_users(
        db=db,
        role=role,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/users",
    response_model=AdminUserItemDTO,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_user(
    payload: AdminUserCreateRequest,
    _admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AdminUserItemDTO:
    """管理员创建教师、学生或管理员账号。"""
    return await create_admin_user(db=db, req=payload)


@router.put("/users/{user_id}", response_model=AdminUserItemDTO)
async def admin_update_user(
    user_id: UUID,
    payload: AdminUserUpdateRequest,
    current_admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AdminUserItemDTO:
    """管理员编辑账号基础资料或角色。"""
    return await update_admin_user(
        db=db,
        user_id=user_id,
        admin_user=current_admin,
        req=payload,
    )


@router.post("/users/{user_id}/reset-password", response_model=AdminResetPasswordResponse)
async def admin_reset_user_password(
    user_id: UUID,
    _admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    payload: AdminResetPasswordRequest | None = None,
) -> AdminResetPasswordResponse:
    """管理员重置指定用户密码并立即吊销其历史 JWT。"""
    return await reset_user_password_by_admin(
        db=db,
        user_id=user_id,
        req=payload or AdminResetPasswordRequest(),
    )


@router.post("/users/{user_id}/revoke-tokens", response_model=AdminRevokeTokensResponse)
async def admin_revoke_user_tokens(
    user_id: UUID,
    _admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> AdminRevokeTokensResponse:
    """管理员强制下线指定用户（吊销全部已签发 JWT）。"""
    return await revoke_user_tokens_by_admin(db=db, user_id=user_id)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_user(
    user_id: UUID,
    current_admin: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """管理员删除指定账号（禁止删除自己或最后一个管理员）。"""
    await delete_admin_user(db=db, user_id=user_id, admin_user=current_admin)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/maintenance/recover-zombies", response_model=AdminZombieRecoveryResponse)
async def admin_recover_zombies(
    _admin: Annotated[User, Depends(get_short_lived_admin)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession],
        Depends(get_db_session_factory),
    ],
) -> AdminZombieRecoveryResponse:
    """管理员手动触发超时僵尸评审任务回收。"""
    return await trigger_admin_zombie_recovery(session_factory=session_factory)


@router.post("/maintenance/cleanup-sandbox", response_model=AdminSandboxCleanupResponse)
async def admin_cleanup_sandbox(
    _admin: Annotated[User, Depends(get_short_lived_admin)],
) -> AdminSandboxCleanupResponse:
    """管理员手动触发沙箱孤儿容器与过期临时目录清理。"""
    return await trigger_admin_sandbox_cleanup()
