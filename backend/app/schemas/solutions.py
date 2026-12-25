"""题解区 DTO（列表查询、发布、编辑与删除）。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.enums import AssignmentLanguage, UserRole


class SolutionPostItemResponse(BaseModel):
    """题解列表单项响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    assignment_id: UUID
    author_id: UUID
    author_display_name: str
    author_role: UserRole
    author_student_no: str | None = None
    title: str
    content_md: str
    code: str
    language: AssignmentLanguage
    can_edit: bool = False
    can_delete: bool = False
    created_at: datetime
    updated_at: datetime


class SolutionListResponse(BaseModel):
    """GET /api/v1/assignments/{assignment_id}/solutions 响应体。"""

    can_access: bool
    can_post: bool
    access_reason: str | None = None
    total: int = Field(default=0, ge=0)
    items: list[SolutionPostItemResponse] = Field(default_factory=list)


class SolutionPostCreateRequest(BaseModel):
    """POST /api/v1/assignments/{assignment_id}/solutions 发布题解请求体。"""

    title: str = Field(..., min_length=1, max_length=128)
    content_md: str = Field(..., min_length=1, max_length=10000)
    code: str = Field(..., min_length=1, max_length=30000)


class SolutionPostUpdateRequest(BaseModel):
    """PUT /api/v1/assignments/{assignment_id}/solutions/{post_id} 编辑题解请求体。"""

    title: str = Field(..., min_length=1, max_length=128)
    content_md: str = Field(..., min_length=1, max_length=10000)
    code: str = Field(..., min_length=1, max_length=30000)
