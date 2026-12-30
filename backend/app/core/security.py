"""基于 pwdlib (Argon2/Bcrypt) 与 PyJWT 的双角色认证鉴权模块。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import ALLOWED_JWT_ALGORITHMS, settings
from app.core.database import get_db_session, get_db_session_factory
from app.models.user import User
from app.schemas.enums import UserRole

# 默认使用 Argon2 生成新哈希，同时兼容验证旧 Bcrypt 哈希并支持 verify_and_update 透明升级
password_hasher = PasswordHash((Argon2Hasher(), BcryptHasher()))
DUMMY_PASSWORD_HASH = password_hasher.hash("educode_dummy_timing_guard")
bearer_scheme = HTTPBearer(auto_error=False)


def ensure_runtime_jwt_security() -> None:
    """校验运行期 JWT 算法与密钥安全性（非 development 环境禁止固定/弱密钥，错误信息不含秘密）。"""
    algorithm = (settings.JWT_ALGORITHM or "").strip().upper()
    if algorithm not in ALLOWED_JWT_ALGORITHMS:
        raise RuntimeError(
            "JWT 安全配置错误：JWT_ALGORITHM 仅支持 HS256 / HS384 / HS512"
        )
    if not (settings.JWT_SECRET or "").strip():
        raise RuntimeError("JWT 安全配置错误：JWT_SECRET 不能为空")
    if not settings.is_development:
        try:
            settings.validate_security_config()
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None


def hash_password(password: str) -> str:
    """使用 pwdlib 推荐算法（Argon2）对明文密码进行加盐哈希。"""
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """校验明文密码与密码哈希是否匹配。"""
    try:
        return password_hasher.verify(plain_password, hashed_password)
    except Exception:
        return False


def verify_and_update_password(
    plain_password: str,
    hashed_password: str,
) -> tuple[bool, str | None]:
    """校验明文密码并在算法/参数过时时返回升级后的新哈希，供登录路径无缝迁移。"""
    try:
        return password_hasher.verify_and_update(plain_password, hashed_password)
    except Exception:
        return False, None


def _get_jwt_handler() -> jwt.PyJWT:
    """构造 PyJWT 处理器：非 development 环境强制遵循 RFC 7518 §3.2 校验最小 HMAC 密钥长度。"""
    return jwt.PyJWT(options={"enforce_minimum_key_length": not settings.is_development})


def create_access_token(
    user_id: UUID | str,
    role: UserRole | str,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """签发包含 sub (user.id)、role、exp 的 JWT Bearer Token，返回 (token, expires_in_sec)。"""
    ensure_runtime_jwt_security()
    now = datetime.now(UTC)
    delta = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    expire_at = now + delta
    role_val = role.value if isinstance(role, UserRole) else str(role)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role_val,
        "iat": int(now.timestamp()),
        "iat_us": int(now.timestamp() * 1_000_000),
        "exp": int(expire_at.timestamp()),
    }
    jwt_handler = _get_jwt_handler()
    encoded = jwt_handler.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    return encoded, int(delta.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """解析并校验 JWT Token，失败统一抛出 401 HTTPException。"""
    ensure_runtime_jwt_security()
    jwt_handler = _get_jwt_handler()
    try:
        payload = jwt_handler.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={
                "require": ["exp", "sub", "iat"],
                "enforce_minimum_key_length": not settings.is_development,
            },
        )
        if not isinstance(payload, dict) or "sub" not in payload or "role" not in payload:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="无效的认证令牌载荷",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return payload
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证已过期，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无效的认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def extract_token_claims(
    credentials: HTTPAuthorizationCredentials | None,
) -> tuple[UUID, dict[str, Any]]:
    """校验 Bearer 认证头并解析用户 UUID 与完整 JWT 载荷。"""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供有效的 Bearer 认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    try:
        user_uuid = UUID(str(payload["sub"]))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="认证令牌用户标识格式非法",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return user_uuid, payload


def extract_user_id_from_credentials(
    credentials: HTTPAuthorizationCredentials | None,
) -> UUID:
    """校验 Bearer 认证头并解析用户 UUID，供普通路由与零占库流式路由共同复用。"""
    user_uuid, _ = extract_token_claims(credentials)
    return user_uuid


def _ensure_token_not_revoked(payload: dict[str, Any], user: User) -> None:
    """校验令牌签发时间是否早于账号密码变更或强制下线时间（M-01）。"""
    valid_after = user.token_valid_after
    if valid_after is None:
        return
    valid_after_utc = (
        valid_after.replace(tzinfo=UTC)
        if valid_after.tzinfo is None
        else valid_after.astimezone(UTC)
    )
    raw_iat_us = payload.get("iat_us")
    if isinstance(raw_iat_us, int | float):
        if int(raw_iat_us) < int(valid_after_utc.timestamp() * 1_000_000):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="登录凭证已失效（密码已变更或被管理员强制下线），请重新登录",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    raw_iat = payload.get("iat")
    if isinstance(raw_iat, int | float) and int(raw_iat) < int(valid_after_utc.timestamp()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录凭证已失效（密码已变更或被管理员强制下线），请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """校验 Bearer Token 并加载当前登录用户实体。"""
    user_uuid, payload = extract_token_claims(credentials)
    result = await db.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="当前认证用户不存在或已被移除",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _ensure_token_not_revoked(payload, user)
    return user


async def get_current_student(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 student，非学生角色一律返回 403 Forbidden。"""
    if current_user.role != UserRole.STUDENT.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许学生角色访问",
        )
    return current_user


async def get_current_teacher(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 teacher，非教师角色一律返回 403 Forbidden。"""
    if current_user.role != UserRole.TEACHER.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许教师角色访问",
        )
    return current_user


async def get_current_admin(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """强制要求当前用户角色为 admin，非管理员角色一律返回 403 Forbidden。"""
    if current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许系统管理员访问",
        )
    return current_user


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
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="当前认证用户不存在或已被移除",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _ensure_token_not_revoked(payload, user)
    return user


async def get_short_lived_student(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的学生角色鉴权依赖。"""
    if current_user.role != UserRole.STUDENT.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许学生角色访问",
        )
    return current_user


async def get_short_lived_teacher(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的教师角色鉴权依赖。"""
    if current_user.role != UserRole.TEACHER.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许教师角色访问",
        )
    return current_user


async def get_short_lived_admin(
    current_user: Annotated[User, Depends(get_short_lived_user)],
) -> User:
    """零长连接驻留的系统管理员角色鉴权依赖。"""
    if current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许系统管理员访问",
        )
    return current_user
