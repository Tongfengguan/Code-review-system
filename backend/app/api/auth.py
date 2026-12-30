"""认证鉴权路由模块（接口 1~2：登录签发 JWT 与获取当前登录用户画像）。"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    ChangePasswordResponse,
    LoginRequest,
    TeacherRegisterRequest,
    TokenResponse,
    UserProfileResponse,
)
from app.services.auth_service import (
    authenticate_and_issue_token,
    change_current_user_password,
    register_teacher_and_issue_token,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    """接口 1：校验账号密码并签发 JWT Bearer Token。"""
    return await authenticate_and_issue_token(db=db, req=payload)


@router.post(
    "/register/teacher",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_teacher(
    payload: TeacherRegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TokenResponse:
    """已关闭免鉴权教师自助注册（C-01 安全收口：由系统管理员在后台统一创建教师账号）。"""
    return await register_teacher_and_issue_token(db=db, req=payload)


@router.get("/me", response_model=UserProfileResponse)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserProfileResponse:
    """接口 2：返回当前登录师生个人资料与角色标识。"""
    return UserProfileResponse.model_validate(current_user)


@router.post("/change-password", response_model=ChangePasswordResponse)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ChangePasswordResponse:
    """已登录用户（学生/教师）校验原密码并自助修改登录密码。"""
    return await change_current_user_password(db=db, current_user=current_user, req=payload)
