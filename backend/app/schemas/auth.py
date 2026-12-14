"""认证鉴权接口 DTO（对应接口 1~2：POST /api/v1/auth/login、GET /api/v1/auth/me）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.enums import UserRole


class LoginRequest(BaseModel):
    """POST /api/v1/auth/login 登录请求体。"""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class UserProfileResponse(BaseModel):
    """GET /api/v1/auth/me 当前登录用户信息响应体。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    display_name: str
    student_no: str | None = None
    role: UserRole
    created_at: datetime | None = None


class TokenResponse(BaseModel):
    """POST /api/v1/auth/login 登录签发 JWT 响应体。"""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(..., gt=0)
    user: UserProfileResponse
