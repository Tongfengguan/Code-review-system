"""系统管理员（admin）账号管理、系统看板与运维维护接口 DTO。"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.enums import UserRole

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


class AdminUserItemDTO(BaseModel):
    """管理员账号列表行记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    display_name: str
    student_no: str | None = None
    phone: str | None = None
    role: UserRole
    created_at: datetime
    updated_at: datetime
    token_valid_after: datetime | None = None


class AdminUserListResponse(BaseModel):
    """GET /api/v1/admin/users 全站用户分页响应体。"""

    items: list[AdminUserItemDTO]
    total: int = Field(..., ge=0)
    page: int = Field(..., ge=1)
    page_size: int = Field(..., ge=1)
    admin_count: int = Field(default=0, ge=0)
    teacher_count: int = Field(default=0, ge=0)
    student_count: int = Field(default=0, ge=0)


class AdminUserCreateRequest(BaseModel):
    """POST /api/v1/admin/users 管理员新建账号（教师/学生/管理员）。"""

    username: str = Field(..., min_length=3, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=64)
    role: UserRole
    password: str = Field(..., min_length=5, max_length=128)
    student_no: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=20)

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        clean = v.strip()
        if not _USERNAME_RE.match(clean):
            raise ValueError("登录账号需为 3~64 位字母、数字、下划线、点或连字符")
        return clean

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("显示姓名不能为空")
        return clean

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        clean = v.strip()
        if not _PHONE_RE.match(clean):
            raise ValueError("请输入有效的 11 位中国大陆手机号")
        return clean

    @field_validator("student_no")
    @classmethod
    def validate_student_no(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return v.strip()

    @model_validator(mode="after")
    def validate_role_fields(self) -> AdminUserCreateRequest:
        if self.role == UserRole.STUDENT and not self.student_no:
            self.student_no = self.username[:32]
        if self.role != UserRole.STUDENT:
            self.student_no = None
        if len(self.password.strip()) < 5:
            raise ValueError("初始密码长度至少为 5 位（建议 6 位以上）")
        return self


class AdminUserUpdateRequest(BaseModel):
    """PUT /api/v1/admin/users/{user_id} 管理员编辑账号信息。"""

    display_name: str = Field(..., min_length=1, max_length=64)
    role: UserRole
    student_no: str | None = Field(default=None, max_length=32)
    phone: str | None = Field(default=None, max_length=20)

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("显示姓名不能为空")
        return clean

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        clean = v.strip()
        if not _PHONE_RE.match(clean):
            raise ValueError("请输入有效的 11 位中国大陆手机号")
        return clean

    @field_validator("student_no")
    @classmethod
    def validate_student_no(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return v.strip()


class AdminResetPasswordRequest(BaseModel):
    """POST /api/v1/admin/users/{user_id}/reset-password 管理员重置密码请求体。"""

    new_password: str | None = Field(default=None, min_length=5, max_length=128)


class AdminResetPasswordResponse(BaseModel):
    """管理员重置密码响应（返回一次性临时密码明文并吊销旧 JWT）。"""

    user_id: UUID
    username: str
    display_name: str
    temporary_password: str
    revoked_existing_tokens: bool = True
    message: str


class AdminRevokeTokensResponse(BaseModel):
    """强制指定用户下线（吊销既有 JWT）响应体。"""

    user_id: UUID
    username: str
    token_valid_after: datetime
    message: str


class AdminDailySubmissionPoint(BaseModel):
    """近 14 天单日提交趋势数据点。"""

    date: str
    total_submissions: int = Field(default=0, ge=0)
    passed_submissions: int = Field(default=0, ge=0)
    failed_or_rejected: int = Field(default=0, ge=0)


class AdminSystemHealthDTO(BaseModel):
    """系统核心基础设施实时健康指标（不含任何敏感密钥）。"""

    app_env: str
    database_status: Literal["ok", "error"]
    docker_status: Literal["ok", "error"]
    sandbox_image: str
    sandbox_image_ready: bool
    active_sandbox_containers: int = Field(default=0, ge=0)
    orphan_sandbox_containers: int = Field(default=0, ge=0)
    runtime_dir_path: str
    runtime_dir_entries: int = Field(default=0, ge=0)
    runtime_dir_bytes: int = Field(default=0, ge=0)
    ruff_available: bool
    llm_model: str
    llm_configured: bool
    review_concurrency_limit: int
    sandbox_concurrency_limit: int
    zombie_review_timeout_sec: int
    orphan_container_max_age_sec: int


class AdminDashboardResponse(BaseModel):
    """GET /api/v1/admin/dashboard 系统看板总览数据。"""

    generated_at: datetime
    total_users: int = 0
    admin_count: int = 0
    teacher_count: int = 0
    student_count: int = 0

    total_classes: int = 0
    total_public_assignments: int = 0
    total_bank_problems: int = 0
    total_assignment_sets: int = 0
    total_solution_posts: int = 0

    total_submissions: int = 0
    total_set_submissions: int = 0
    submission_status_counts: dict[str, int] = Field(default_factory=dict)
    zombie_reviewing_count: int = 0
    active_reviewing_count: int = 0
    pending_teacher_submissions: int = 0
    pending_teacher_sets: int = 0

    total_review_reports: int = 0
    degraded_reports_count: int = 0
    guardrail_triggered_count: int = 0
    avg_ai_score: float | None = None
    avg_final_score: float | None = None

    daily_trend: list[AdminDailySubmissionPoint] = Field(default_factory=list)
    health: AdminSystemHealthDTO


class AdminZombieRecoveryResponse(BaseModel):
    """POST /api/v1/admin/maintenance/recover-zombies 僵尸任务回收结果。"""

    recovered_count: int = Field(default=0, ge=0)
    recovered_submission_ids: list[UUID] = Field(default_factory=list)
    message: str


class AdminSandboxCleanupResponse(BaseModel):
    """POST /api/v1/admin/maintenance/cleanup-sandbox 沙箱孤儿容器与临时目录清理结果。"""

    removed_containers_count: int = Field(default=0, ge=0)
    removed_container_ids: list[str] = Field(default_factory=list)
    removed_runtime_dirs_count: int = Field(default=0, ge=0)
    freed_bytes: int = Field(default=0, ge=0)
    message: str
