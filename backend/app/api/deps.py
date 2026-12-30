"""FastAPI 路由层公共依赖集合（三角色鉴权、零长占库短会话鉴权与统一枚举查询解析）。"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, TypeVar

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db_session, get_db_session_factory
from app.core.exceptions import ForbiddenError, UnauthorizedError, UnprocessableDomainError
from app.core.security import ensure_token_not_revoked, extract_token_claims
from app.models.user import User
from app.schemas.enums import UserRole

bearer_scheme = HTTPBearer(auto_error=False)
_EnumT = TypeVar("_EnumT", bound=StrEnum)


def parse_optional_enum_filter(
    raw_value: str | None,
    enum_cls: type[_EnumT],
    *,
    label: str,
    allow_all: bool = True,
) -> _EnumT | None:
    """统一解析可选查询枚举参数（自动处理空白与 'all'，非法值抛 422）。"""
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned or (allow_all and cleaned == "all"):
        return None
    try:
        return enum_cls(cleaned)
    except ValueError as exc:
        raise UnprocessableDomainError(f"非法的{label}筛选值: {cleaned}") from exc


def _require_role(user: User, expected: UserRole, role_label: str) -> User:
    if user.role != expected.value:
        raise ForbiddenError(f"权限不足：该接口仅允许{role_label}访问")
    return user


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """校验 Bearer Token 并加载当前登录用户实体。"""
    user_uuid, payload = extract_token_claims(credentials)
    user = (await db.execute(select(User).where(User.id == user_uuid))).scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("当前认证用户不存在或已被移除")
    ensure_token_not_revoked(payload, user)
    return user


async def get_current_student(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 student，非学生角色一律返回 403 Forbidden。"""
    return _require_role(current_user, UserRole.STUDENT, "学生角色")


async def get_current_teacher(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 teacher，非教师角色一律返回 403 Forbidden。"""
    return _require_role(current_user, UserRole.TEACHER, "教师角色")


async def get_current_admin(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 admin，非管理员角色一律返回 403 Forbidden。"""
    return _require_role(current_user, UserRole.ADMIN, "系统管理员")


async def get_short_lived_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession],
        Depends(get_db_session_factory),
    ],
) -> User:
    """零长连接驻留鉴权依赖：查完用户即刻关闭会话，专用于 SSE、Docker 沙箱与 ZIP 文件处理路由。"""
    user_uuid, payload = extract_token_claims(credentials)
    async with session_factory() as db:
        user = (await db.execute(select(User).where(User.id == user_uuid))).scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("当前认证用户不存在或已被移除")
    ensure_token_not_revoked(payload, user)
    return user


async def get_short_lived_student(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的学生角色鉴权依赖。"""
    return _require_role(current_user, UserRole.STUDENT, "学生角色")


async def get_short_lived_teacher(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的教师角色鉴权依赖。"""
    return _require_role(current_user, UserRole.TEACHER, "教师角色")


async def get_short_lived_admin(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的系统管理员角色鉴权依赖。"""
    return _require_role(current_user, UserRole.ADMIN, "系统管理员")
