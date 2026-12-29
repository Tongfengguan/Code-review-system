"""教师班级管理与班级学生成员接口 DTO。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import StudentImportInvalidItem, StudentImportItem


class ClassCreateRequest(BaseModel):
    """POST /api/v1/teacher/classes 新建班级请求体。"""

    name: str = Field(..., min_length=1, max_length=128)
    class_code: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=1000)


class ClassUpdateRequest(BaseModel):
    """PUT /api/v1/teacher/classes/{class_id} 编辑班级请求体。"""

    name: str = Field(..., min_length=1, max_length=128)
    class_code: str | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=1000)


class ClassStudentItemDTO(BaseModel):
    """班级内学生成员摘要。"""

    student_id: UUID
    username: str
    display_name: str
    student_no: str | None = None
    joined_at: datetime


class ClassAssignedSetSummaryDTO(BaseModel):
    """分配到指定班级的作业套题摘要与本班完成进度。"""

    set_id: UUID
    title: str
    deadline: datetime | None = None
    is_published: bool
    item_count: int = Field(default=0, ge=0)
    total_students: int = Field(default=0, ge=0)
    submitted_count: int = Field(default=0, ge=0)
    pending_teacher_count: int = Field(default=0, ge=0)
    correct_count: int = Field(default=0, ge=0)
    assigned_at: datetime


class ClassListItemResponse(BaseModel):
    """GET /api/v1/teacher/classes 班级列表项。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    name: str
    class_code: str
    description: str = ""
    student_count: int = Field(default=0, ge=0)
    set_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class ClassDetailResponse(BaseModel):
    """GET /api/v1/teacher/classes/{class_id} 班级详情（含学生名单与已发套题）。"""

    id: UUID
    teacher_id: UUID
    name: str
    class_code: str
    description: str = ""
    student_count: int = Field(default=0, ge=0)
    set_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime
    students: list[ClassStudentItemDTO] = Field(default_factory=list)
    assigned_sets: list[ClassAssignedSetSummaryDTO] = Field(default_factory=list)


class ClassStudentBatchAddRequest(BaseModel):
    """POST /api/v1/teacher/classes/{class_id}/students 批量导入或添加学生到班级。"""

    students: list[StudentImportItem] = Field(..., min_length=1, max_length=200)


class ClassStudentBatchAddResponse(BaseModel):
    """批量导入/添加学生到班级响应结果。"""

    created_accounts_count: int = Field(default=0, ge=0)
    added_to_class_count: int = Field(default=0, ge=0)
    already_in_class_count: int = Field(default=0, ge=0)
    invalid_count: int = Field(default=0, ge=0)
    created_student_nos: list[str] = Field(default_factory=list)
    added_student_nos: list[str] = Field(default_factory=list)
    already_in_class_nos: list[str] = Field(default_factory=list)
    invalid_items: list[StudentImportInvalidItem] = Field(default_factory=list)


class ClassAddStudentIdsRequest(BaseModel):
    """POST /api/v1/teacher/classes/{class_id}/students/by-ids 勾选已有学生入班。"""

    student_ids: list[UUID] = Field(..., min_length=1, max_length=200)


class AvailableStudentDTO(BaseModel):
    """待选学生搜索结果项。"""

    id: UUID
    username: str
    display_name: str
    student_no: str | None = None


class ClassStudentResetPasswordResponse(BaseModel):
    """POST /api/v1/teacher/classes/{class_id}/students/{student_id}/reset-password 响应。"""

    student_id: UUID
    username: str
    display_name: str
    reset_password_hint: str
    message: str
