"""作业套题组卷、加权总分、学生整组提交与教师整套核验接口 DTO。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.enums import (
    AssignmentLanguage,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
    TeacherDecision,
)
from review_engine.schemas import EntrySignatureSpec


class SetItemSnapshot(BaseModel):
    """SetSubmission.item_snapshots JSONB 单项类型化模型（取代散落的裸 dict 读取）。"""

    model_config = ConfigDict(extra="ignore")

    assignment_id: str
    set_item_id: str | None = None
    title: str | None = None
    weight_percent: float = 0.0
    max_score: float | None = None
    submission_id: str | None = None
    version_no: int | None = None
    ai_score: float = 0.0
    final_score: float | None = None
    weighted_ai_score: float = 0.0
    needs_revision: bool = False


class SetClassBriefDTO(BaseModel):
    """套题关联班级简要信息。"""

    id: UUID
    name: str
    class_code: str


class SetItemInputDTO(BaseModel):
    """组题时选择的私有题库题目与百分比权重配置。"""

    source_problem_id: UUID
    weight_percent: float = Field(..., gt=0, le=100)
    sort_order: int = Field(default=0, ge=0)


class AssignmentSetCreateRequest(BaseModel):
    """POST /api/v1/teacher/sets 教师新建作业套题请求体。"""

    title: str = Field(..., min_length=1, max_length=128)
    description_md: str = Field(default="", max_length=10000)
    deadline: datetime | None = None
    is_published: bool = False
    class_ids: list[UUID] = Field(default_factory=list)
    items: list[SetItemInputDTO] = Field(..., min_length=1, max_length=30)

    @model_validator(mode="after")
    def validate_set_weights(self) -> AssignmentSetCreateRequest:
        total_w = round(sum(float(it.weight_percent) for it in self.items), 2)
        if abs(total_w - 100.0) > 0.01:
            raise ValueError(
                f"套题内所有题目的百分比权重总和必须等于 100%（当前为 {total_w:.2f}%）"
            )
        src_ids = [it.source_problem_id for it in self.items]
        if len(set(src_ids)) != len(src_ids):
            raise ValueError("同一套题中不可重复拉取同一道题库题目")
        if self.is_published and not self.class_ids:
            raise ValueError("发布套题时至少需要选择 1 个目标班级")
        return self


class SetItemWeightPatchDTO(BaseModel):
    """更新套题时按已有套题项或题库原题更新权重/顺序。"""

    set_item_id: UUID | None = None
    source_problem_id: UUID | None = None
    weight_percent: float = Field(..., gt=0, le=100)
    sort_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_ref(self) -> SetItemWeightPatchDTO:
        if self.set_item_id is None and self.source_problem_id is None:
            raise ValueError("必须提供 set_item_id 或 source_problem_id")
        return self


class AssignmentSetUpdateRequest(BaseModel):
    """PUT /api/v1/teacher/sets/{set_id} 更新作业套题配置。"""

    title: str = Field(..., min_length=1, max_length=128)
    description_md: str = Field(default="", max_length=10000)
    deadline: datetime | None = None
    is_published: bool = False
    class_ids: list[UUID] = Field(default_factory=list)
    items: list[SetItemWeightPatchDTO] | None = None

    @model_validator(mode="after")
    def validate_update_payload(self) -> AssignmentSetUpdateRequest:
        if self.is_published and not self.class_ids:
            raise ValueError("发布套题时至少需要选择 1 个目标班级")
        if self.items is not None:
            if len(self.items) == 0:
                raise ValueError("套题至少需要包含 1 道题目")
            if len(self.items) > 30:
                raise ValueError("单套作业最多包含 30 道题目")
            seen_item_ids: set[UUID] = set()
            seen_src_ids: set[UUID] = set()
            for it in self.items:
                if it.set_item_id is not None:
                    if it.set_item_id in seen_item_ids:
                        raise ValueError("更新套题项中存在重复的 set_item_id")
                    seen_item_ids.add(it.set_item_id)
                if it.source_problem_id is not None:
                    if it.source_problem_id in seen_src_ids:
                        raise ValueError("更新套题项中存在重复的 source_problem_id")
                    seen_src_ids.add(it.source_problem_id)
            total_w = round(sum(float(it.weight_percent) for it in self.items), 2)
            if abs(total_w - 100.0) > 0.01:
                raise ValueError(
                    f"套题内所有题目的百分比权重总和必须等于 100%（当前为 {total_w:.2f}%）"
                )
        return self


class TeacherSetItemDetailDTO(BaseModel):
    """教师视角套题题目明细。"""

    id: UUID
    assignment_id: UUID
    source_problem_id: UUID | None = None
    title: str
    language: AssignmentLanguage
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    weight_percent: float
    sort_order: int
    ai_pass_threshold: float
    max_score: float
    public_case_count: int = 0
    hidden_case_count: int = 0


class TeacherSetItemPassRateDTO(BaseModel):
    """套题内单个题目的通过率统计摘要（用于展示通过率最高/最低题目）。"""

    assignment_id: UUID
    title: str
    sort_order: int = 0
    weight_percent: float = 0.0
    passed_count: int = Field(default=0, ge=0)
    attempted_count: int = Field(default=0, ge=0)
    total_students: int = Field(default=0, ge=0)
    pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class TeacherSetListItemResponse(BaseModel):
    """GET /api/v1/teacher/sets 教师套题列表项。"""

    id: UUID
    teacher_id: UUID
    title: str
    description_md: str = ""
    deadline: datetime | None = None
    is_published: bool = False
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    item_count: int = 0
    total_students: int = 0
    submitted_count: int = 0
    pending_teacher_count: int = 0
    correct_count: int = 0
    highest_pass_rate_item: TeacherSetItemPassRateDTO | None = None
    lowest_pass_rate_item: TeacherSetItemPassRateDTO | None = None
    created_at: datetime
    updated_at: datetime


class TeacherSetDetailResponse(BaseModel):
    """GET /api/v1/teacher/sets/{set_id} 教师套题完整详情。"""

    id: UUID
    teacher_id: UUID
    title: str
    description_md: str = ""
    deadline: datetime | None = None
    is_published: bool = False
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    items: list[TeacherSetItemDetailDTO] = Field(default_factory=list)
    has_student_submissions: bool = False
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# 学生端套题列表、详情与整组提交 DTO
# ---------------------------------------------------------------------------


class StudentSetListItemResponse(BaseModel):
    """GET /api/v1/sets 学生所在班级收到的作业套题列表项。"""

    id: UUID
    title: str
    description_md: str = ""
    teacher_display_name: str
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    deadline: datetime | None = None
    is_deadline_passed: bool = False
    item_count: int = 0
    ai_passed_count: int = 0
    status: SetSubmissionStatus = SetSubmissionStatus.IN_PROGRESS
    current_ai_weighted_score: float = 0.0
    final_weighted_score: float | None = None
    can_submit: bool = False
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class StudentSetItemProgressDTO(BaseModel):
    """套题内单题的学生完成度与历史最高 AI 达标分加权明细。"""

    set_item_id: UUID
    assignment_id: UUID
    title: str
    language: AssignmentLanguage
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    weight_percent: float
    sort_order: int
    ai_pass_threshold: float
    max_score: float
    is_ai_passed: bool = False
    needs_revision: bool = False
    best_submission_id: UUID | None = None
    best_version_no: int | None = None
    best_ai_score: float | None = None
    weighted_ai_score: float = 0.0
    final_score: float | None = None
    weighted_final_score: float | None = None
    latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    latest_ai_score: float | None = None
    attempt_count: int = 0


class StudentSetDetailResponse(BaseModel):
    """GET /api/v1/sets/{set_id} 学生套题作答页完整详情与加权总分看板。"""

    id: UUID
    title: str
    description_md: str = ""
    teacher_display_name: str
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    deadline: datetime | None = None
    is_deadline_passed: bool = False
    status: SetSubmissionStatus = SetSubmissionStatus.IN_PROGRESS
    attempt_count: int = 0
    item_count: int = 0
    ai_passed_count: int = 0
    current_ai_weighted_score: float = 0.0
    submitted_ai_weighted_score: float | None = None
    final_weighted_score: float | None = None
    can_submit: bool = False
    missing_requirements: list[str] = Field(default_factory=list)
    teacher_comment: str = ""
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    items: list[StudentSetItemProgressDTO] = Field(default_factory=list)


class StudentSetSubmitResponse(BaseModel):
    """POST /api/v1/sets/{set_id}/submit 整组提交响应。"""

    set_submission_id: UUID
    set_id: UUID
    status: SetSubmissionStatus
    attempt_count: int
    ai_weighted_score: float
    submitted_at: datetime
    message: str


# ---------------------------------------------------------------------------
# 教师端套题学情统计 DTO
# ---------------------------------------------------------------------------


class TeacherSetStatsItemHeaderDTO(BaseModel):
    set_item_id: UUID
    assignment_id: UUID
    title: str
    language: AssignmentLanguage
    weight_percent: float
    ai_pass_threshold: float
    max_score: float
    passed_count: int = Field(default=0, ge=0)
    attempted_count: int = Field(default=0, ge=0)
    pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class TeacherSetStudentItemScoreDTO(BaseModel):
    assignment_id: UUID
    is_ai_passed: bool = False
    best_ai_score: float | None = None
    final_score: float | None = None
    weighted_score: float = 0.0
    latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    latest_submission_id: UUID | None = None
    best_submission_id: UUID | None = None


class TeacherSetTopFailedCaseDTO(BaseModel):
    """套题学情跨题高频失败测试用例统计项。"""

    assignment_id: UUID
    assignment_title: str
    case_id: str
    name: str | None = None
    is_public: bool = True
    fail_count: int = Field(default=0, ge=0)
    evaluated_count: int = Field(default=0, ge=0)
    fail_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class TeacherSetRubricWeaknessDTO(BaseModel):
    """套题学情 AI Rubric 维度平均得分率薄弱项统计。"""

    assignment_id: UUID
    assignment_title: str
    item_id: str
    title: str
    avg_score: float = Field(default=0.0, ge=0.0)
    max_score: float = Field(default=0.0, ge=0.0)
    avg_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    sample_count: int = Field(default=0, ge=0)


class TeacherSetStudentRowDTO(BaseModel):
    student_id: UUID
    display_name: str
    student_no: str | None = None
    class_names: list[str] = Field(default_factory=list)
    set_submission_id: UUID | None = None
    status: SetSubmissionStatus = SetSubmissionStatus.IN_PROGRESS
    ai_passed_count: int = 0
    item_count: int = 0
    ai_weighted_score: float = 0.0
    final_weighted_score: float | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    item_scores: list[TeacherSetStudentItemScoreDTO] = Field(default_factory=list)


class TeacherSetStatsResponse(BaseModel):
    """GET /api/v1/teacher/sets/{set_id}/stats 教师套题分班学情统计。"""

    set_id: UUID
    title: str
    deadline: datetime | None = None
    is_published: bool
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    selected_class_id: UUID | None = None
    items: list[TeacherSetStatsItemHeaderDTO] = Field(default_factory=list)
    total_students: int = 0
    submitted_count: int = 0
    pending_teacher_count: int = 0
    correct_count: int = 0
    returned_count: int = 0
    in_progress_count: int = 0
    avg_ai_weighted_score: float | None = None
    avg_final_weighted_score: float | None = None
    highest_pass_rate_item: TeacherSetItemPassRateDTO | None = None
    lowest_pass_rate_item: TeacherSetItemPassRateDTO | None = None
    top_failed_cases: list[TeacherSetTopFailedCaseDTO] = Field(default_factory=list)
    rubric_weaknesses: list[TeacherSetRubricWeaknessDTO] = Field(default_factory=list)
    students: list[TeacherSetStudentRowDTO] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 教师端人工核验台：套题整组核验 DTO
# ---------------------------------------------------------------------------


class TeacherSetReviewQueueItemDTO(BaseModel):
    """GET /api/v1/teacher/set-reviews/queue 待审/已审套题列表项。"""

    set_submission_id: UUID
    set_id: UUID
    set_title: str
    student_id: UUID
    student_display_name: str
    student_no: str | None = None
    class_names: list[str] = Field(default_factory=list)
    status: SetSubmissionStatus
    attempt_count: int = 1
    item_count: int = 0
    ai_weighted_score: float = 0.0
    final_weighted_score: float | None = None
    teacher_comment: str = ""
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None


class TeacherSetReviewQueueResponse(BaseModel):
    total: int = 0
    page: int = 1
    page_size: int = 20
    pending_total_count: int = 0
    items: list[TeacherSetReviewQueueItemDTO] = Field(default_factory=list)


class TeacherSetReviewItemDetailDTO(BaseModel):
    """核验详情内每一道题的权重、绑定最高 AI 达标提交 ID 与分值。"""

    set_item_id: UUID
    assignment_id: UUID
    title: str
    language: AssignmentLanguage
    weight_percent: float
    sort_order: int
    ai_pass_threshold: float
    max_score: float
    submission_id: UUID | None = None
    version_no: int | None = None
    ai_score: float = 0.0
    final_score: float | None = None
    weighted_ai_score: float = 0.0
    needs_revision: bool = False
    prev_submission_id: UUID | None = None


class TeacherSetReviewDetailResponse(BaseModel):
    """GET /api/v1/teacher/set-reviews/{set_submission_id} 整套提交核验工作台详情。"""

    set_submission_id: UUID
    set_id: UUID
    set_title: str
    student_id: UUID
    student_display_name: str
    student_no: str | None = None
    class_names: list[str] = Field(default_factory=list)
    status: SetSubmissionStatus
    attempt_count: int = 1
    ai_weighted_score: float = 0.0
    final_weighted_score: float | None = None
    teacher_comment: str = ""
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    items: list[TeacherSetReviewItemDetailDTO] = Field(default_factory=list)


class TeacherSetReviewItemScoreInput(BaseModel):
    """教师终审时可选微调的单题分数。"""

    assignment_id: UUID
    final_score: float = Field(..., ge=0, le=100)


class TeacherSetReviewDecisionRequest(BaseModel):
    """POST /api/v1/teacher/set-reviews/{set_submission_id} 教师整套终审裁决请求体。"""

    decision: TeacherDecision
    item_scores: list[TeacherSetReviewItemScoreInput] = Field(default_factory=list)
    revision_assignment_ids: list[UUID] = Field(default_factory=list)
    teacher_comment: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_decision(self) -> TeacherSetReviewDecisionRequest:
        if self.decision == TeacherDecision.RETURNED:
            if not self.teacher_comment.strip():
                raise ValueError("打回整组作业时请填写修改意见或说明原因")
            if not self.revision_assignment_ids:
                raise ValueError("打回整组作业时请至少勾选 1 道需要学生修改的题目")
        return self


class TeacherSetReviewDecisionResponse(BaseModel):
    """整套终审裁决响应体。"""

    set_submission_id: UUID
    set_id: UUID
    student_id: UUID
    status: SetSubmissionStatus
    decision: TeacherDecision
    ai_weighted_score: float
    final_weighted_score: float | None = None
    teacher_comment: str = ""
    reviewed_at: datetime
