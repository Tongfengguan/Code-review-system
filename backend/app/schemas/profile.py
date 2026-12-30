"""公开题目列表与个人中心（个人信息、我的班级、我的题目、全局提交记录）DTO。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserProfileResponse
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
)
from review_engine.schemas import EntrySignatureSpec, HiddenTestCoarseStatus

# 查询筛选字面量类型（供路由与服务层共用）
PublicProblemStatusFilter = Literal["all", "passed", "attempted", "unsubmitted"]
PublicProblemSortBy = Literal["default", "pass_rate_desc", "participants_desc", "newest"]
ProfileProblemScope = Literal["submitted", "passed", "unpassed", "all"]

# ==============================================================================
# 公开题目列表 DTO（GET /api/v1/problems/public）
# ==============================================================================


class PublicProblemItemDTO(BaseModel):
    """公开题目列表单项摘要。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    problem_code: str = Field(default="")
    teacher_id: UUID
    teacher_display_name: str
    title: str
    language: AssignmentLanguage
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    deadline: datetime | None = None
    is_published: bool = True
    is_public_training: bool = False
    passed_count: int = Field(default=0, ge=0)
    participant_count: int = Field(default=0, ge=0)
    pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    my_latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    my_latest_ai_score: float | None = None
    my_final_score: float | None = None
    created_at: datetime
    updated_at: datetime


class PublicProblemListResponse(BaseModel):
    """GET /api/v1/problems/public 分页与概览统计响应。"""

    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=15, ge=1, le=100)
    total_public: int = Field(default=0, ge=0)
    python_count: int = Field(default=0, ge=0)
    clike_count: int = Field(default=0, ge=0)
    passed_count: int = Field(default=0, ge=0)
    attempted_count: int = Field(default=0, ge=0)
    unsubmitted_count: int = Field(default=0, ge=0)
    items: list[PublicProblemItemDTO] = Field(default_factory=list)


# ==============================================================================
# 个人中心 DTO（/api/v1/profile/*）
# ==============================================================================


class ProfileStatsDTO(BaseModel):
    """个人中心统计汇总指标。"""

    total_public_assignments: int = Field(default=0, ge=0)
    submitted_assignment_count: int = Field(default=0, ge=0)
    passed_assignment_count: int = Field(default=0, ge=0)
    unpassed_assignment_count: int = Field(default=0, ge=0)
    total_submission_count: int = Field(default=0, ge=0)
    pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    avg_final_score: float | None = Field(default=None, ge=0, le=100)
    dominant_language: AssignmentLanguage | None = None
    latest_submitted_at: datetime | None = None


class StudentClassSummaryDTO(BaseModel):
    """我的班级单项摘要（基于授课教师与已发布课程作业真实聚合）。"""

    class_no: str
    class_type: str
    class_name: str
    teacher_id: UUID
    creator: str
    assignment_count: int = Field(default=0, ge=0)
    passed_count: int = Field(default=0, ge=0)
    submission_count: int = Field(default=0, ge=0)
    updated_at: datetime | None = None


class ScoreTrendPointDTO(BaseModel):
    """个人得分走势图单点数据。"""

    submission_id: UUID
    assignment_id: UUID
    assignment_title: str
    version_no: int = Field(..., ge=1)
    score: float = Field(..., ge=0, le=100)
    status: SubmissionStatus
    created_at: datetime


class ProfileSubmissionItemDTO(BaseModel):
    """个人中心跨作业全局提交记录单项。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    assignment_id: UUID
    assignment_title: str
    source_type: Literal["public", "set"] = "public"
    is_public_training: bool = False
    set_id: UUID | None = None
    set_title: str | None = None
    language: AssignmentLanguage
    max_score: float = Field(default=100.0, gt=0, le=100)
    version_no: int = Field(..., ge=1)
    filename: str
    status: SubmissionStatus
    ai_score: float | None = None
    passed_ai_gate: bool | None = None
    public_passed_count: int | None = None
    public_total_count: int | None = None
    hidden_test_status: HiddenTestCoarseStatus | None = None
    short_circuited: bool = False
    signature_gated: bool = False
    is_degraded: bool = False
    final_score: float | None = None
    teacher_decision: TeacherDecision | None = None
    teacher_comment: str | None = None
    created_at: datetime
    reviewed_at: datetime | None = None


class ProfileOverviewResponse(BaseModel):
    """GET /api/v1/profile/overview 个人中心总览响应。"""

    user: UserProfileResponse
    stats: ProfileStatsDTO
    classes: list[StudentClassSummaryDTO] = Field(default_factory=list)
    score_trend: list[ScoreTrendPointDTO] = Field(default_factory=list)
    recent_submissions: list[ProfileSubmissionItemDTO] = Field(default_factory=list)


class ProfileProblemItemDTO(BaseModel):
    """GET /api/v1/profile/problems 我的题目列表单项（含本人提交次数与来源）。"""

    id: UUID
    problem_code: str = Field(default="")
    teacher_id: UUID
    title: str
    source_type: Literal["public", "set"] = "public"
    is_public_training: bool = False
    set_id: UUID | None = None
    set_title: str | None = None
    language: AssignmentLanguage
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    deadline: datetime | None = None
    passed_count: int = Field(default=0, ge=0)
    participant_count: int = Field(default=0, ge=0)
    my_latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    my_latest_ai_score: float | None = None
    my_final_score: float | None = None
    my_submission_count: int = Field(default=0, ge=0)
    my_latest_submitted_at: datetime | None = None


class ProfileProblemListResponse(BaseModel):
    """GET /api/v1/profile/problems 响应。"""

    scope: Literal["submitted", "passed", "unpassed", "all"] = "submitted"
    total: int = Field(default=0, ge=0)
    submitted_count: int = Field(default=0, ge=0)
    passed_count: int = Field(default=0, ge=0)
    unpassed_count: int = Field(default=0, ge=0)
    all_count: int = Field(default=0, ge=0)
    items: list[ProfileProblemItemDTO] = Field(default_factory=list)


class ProfileSubmissionListResponse(BaseModel):
    """GET /api/v1/profile/submissions 分页响应。"""

    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=12, ge=1, le=100)
    items: list[ProfileSubmissionItemDTO] = Field(default_factory=list)
