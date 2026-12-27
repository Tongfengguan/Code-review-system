"""认证鉴权路由模块（接口 1~2：登录签发 JWT 与获取当前登录用户画像）。"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    TeacherRegisterRequest,
    TokenResponse,
    UserProfileResponse,
)
from app.services.auth_service import (
    authenticate_and_issue_token,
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
    """教师注册接口：使用教师号与手机号注册并签发 JWT。"""
    return await register_teacher_and_issue_token(db=db, req=payload)


@router.get("/me", response_model=UserProfileResponse)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserProfileResponse:
    """接口 2：返回当前登录师生个人资料与角色标识。"""
    return UserProfileResponse.model_validate(current_user)
