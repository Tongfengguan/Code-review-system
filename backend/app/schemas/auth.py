"""认证鉴权接口 DTO（对应接口 1~2：POST /api/v1/auth/login、GET /api/v1/auth/me）。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.enums import UserRole

_TEACHER_NO_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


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
    phone: str | None = None
    role: UserRole
    created_at: datetime | None = None


class TokenResponse(BaseModel):
    """POST /api/v1/auth/login 登录签发 JWT 响应体。"""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(..., gt=0)
    user: UserProfileResponse


class TeacherRegisterRequest(BaseModel):
    """POST /api/v1/auth/register/teacher 教师注册请求体（教师号 + 手机号 + 密码）。"""

    teacher_no: str = Field(..., min_length=3, max_length=64)
    phone: str = Field(..., min_length=11, max_length=20)
    display_name: str | None = Field(default=None, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)

    @field_validator("teacher_no")
    @classmethod
    def validate_teacher_no(cls, v: str) -> str:
        clean = v.strip()
        if not _TEACHER_NO_RE.match(clean):
            raise ValueError("教师号需为 3~64 位字母、数字、下划线或连字符")
        return clean

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        clean = v.strip()
        if not _PHONE_RE.match(clean):
            raise ValueError("请输入有效的 11 位中国大陆手机号")
        return clean


class StudentImportItem(BaseModel):
    """单个待导入学生条目（账号为学号，初始密码自动设为学号）。"""

    student_no: str = Field(..., min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=64)


class StudentBatchImportRequest(BaseModel):
    """POST /api/v1/teacher/students/import 批量导入学生账号请求体。"""

    students: list[StudentImportItem] = Field(..., min_length=1, max_length=200)


class StudentImportInvalidItem(BaseModel):
    """导入时格式非法的学生记录说明。"""

    student_no: str
    reason: str


class StudentBatchImportResponse(BaseModel):
    """POST /api/v1/teacher/students/import 批量导入结果汇总。"""

    created_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    invalid_count: int = Field(default=0, ge=0)
    created_student_nos: list[str] = Field(default_factory=list)
    skipped_student_nos: list[str] = Field(default_factory=list)
    invalid_items: list[StudentImportInvalidItem] = Field(default_factory=list)


class ChangePasswordRequest(BaseModel):
    """POST /api/v1/auth/change-password 登录用户自助修改密码请求体。"""

    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class ChangePasswordResponse(BaseModel):
    """POST /api/v1/auth/change-password 修改密码响应体（同步签发新会话令牌以吊销旧令牌）。"""

    message: str
    access_token: str | None = None
    expires_in: int | None = None
