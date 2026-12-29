"""教师单题学情统计、人工核验队列与终审裁决 DTO（对应接口 8、14、15）。

- 接口 8：GET /api/v1/teacher/assignments/{id}/stats
- 接口 14：GET /api/v1/teacher/reviews/queue
- 接口 15：POST /api/v1/teacher/reviews/{submission_id}
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.assignments import MAX_TEST_CASE_COUNT
from app.schemas.enums import (
    AssignmentLanguage,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
)
from app.schemas.sets import SetClassBriefDTO
from review_engine.schemas import (
    MAX_SOURCE_BYTES,
    EntrySignatureSpec,
    SandboxRunResult,
    SandboxStatus,
    SandboxTestCaseSpec,
    StaticAnalysisResult,
)

# ==============================================================================
# 接口 8：教师单题提交情况与高频失败用例统计 (GET /api/v1/teacher/assignments/{id}/stats)
# ==============================================================================


class StatusDistributionDTO(BaseModel):
    """单题全班学生最新状态分布计数。"""

    unsubmitted: int = Field(default=0, ge=0)
    ai_reviewing: int = Field(default=0, ge=0)
    ai_rejected: int = Field(default=0, ge=0)
    pending_teacher: int = Field(default=0, ge=0)
    superseded: int = Field(default=0, ge=0)
    correct: int = Field(default=0, ge=0)
    returned: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)


class TopFailedCaseStatDTO(BaseModel):
    """单题高频失败测试用例 Top 3 统计项。"""

    case_id: str
    name: str | None = None
    is_public: bool
    fail_count: int = Field(..., ge=0)
    evaluated_count: int = Field(..., ge=0)
    fail_rate: float = Field(..., ge=0.0, le=1.0)


class StudentAssignmentStatRowDTO(BaseModel):
    """单题学情明细表中的单个学生最新提交行（支持去核验直跳）。"""

    student_id: UUID
    display_name: str
    student_no: str | None = None
    latest_status: StudentAssignmentViewStatus
    attempt_count: int = Field(default=0, ge=0)
    latest_submission_id: UUID | None = None
    latest_version_no: int | None = None
    test_passed_count: int | None = None
    test_total_count: int | None = None
    ai_score: float | None = None
    final_score: float | None = None
    latest_submitted_at: datetime | None = None
    reviewed_at: datetime | None = None


class TeacherAssignmentStatsResponse(BaseModel):
    """GET /api/v1/teacher/assignments/{id}/stats 单题学情统计完整响应体。"""

    assignment_id: UUID
    title: str
    language: AssignmentLanguage
    is_public_training: bool = False
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    classes: list[SetClassBriefDTO] = Field(default_factory=list)
    selected_class_id: UUID | None = None
    total_students: int = Field(default=0, ge=0)
    submitted_students: int = Field(default=0, ge=0)
    submission_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    correct_students: int = Field(default=0, ge=0)
    correct_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    ai_passed_students: int = Field(default=0, ge=0)
    ai_pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    avg_correct_score: float | None = Field(default=None, ge=0, le=100)
    avg_attempts_per_participant: float = Field(default=0.0, ge=0.0)
    status_distribution: StatusDistributionDTO = Field(default_factory=StatusDistributionDTO)
    top_failed_cases: list[TopFailedCaseStatDTO] = Field(default_factory=list)
    students: list[StudentAssignmentStatRowDTO] = Field(default_factory=list)


# ==============================================================================
# 接口 14 & 15：教师待审队列与人工终审裁决
# ==============================================================================


class TeacherQueueItemDTO(BaseModel):
    """GET /api/v1/teacher/reviews/queue 队列单项摘要（默认屏蔽 superseded 旧版）。"""

    model_config = ConfigDict(from_attributes=True)

    submission_id: UUID
    assignment_id: UUID
    assignment_title: str
    language: AssignmentLanguage
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    student_id: UUID
    student_display_name: str
    student_no: str | None = None
    version_no: int = Field(..., ge=1)
    prev_submission_id: UUID | None = None
    status: SubmissionStatus
    ai_score: float = Field(..., ge=0, le=100)
    test_pass_rate: float = Field(..., ge=0.0, le=1.0)
    public_passed_count: int = Field(default=0, ge=0)
    public_total_count: int = Field(default=0, ge=0)
    hidden_passed_count: int = Field(default=0, ge=0)
    hidden_total_count: int = Field(default=0, ge=0)
    is_degraded: bool = False
    guardrail_triggered: bool = False
    final_score: float | None = None
    teacher_comment: str | None = None
    submitted_at: datetime
    reviewed_at: datetime | None = None


class TeacherReviewQueueResponse(BaseModel):
    """GET /api/v1/teacher/reviews/queue 分页响应体。"""

    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    pending_total_count: int = Field(default=0, ge=0)
    items: list[TeacherQueueItemDTO] = Field(default_factory=list)


class TeacherReviewDecisionRequest(BaseModel):
    """POST /api/v1/teacher/reviews/{submission_id} 教师人工终审提交表单。"""

    decision: TeacherDecision
    final_score: float | None = Field(default=None, ge=0, le=100)
    teacher_comment: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_decision_consistency(self) -> TeacherReviewDecisionRequest:
        if self.decision == TeacherDecision.CORRECT:
            if self.final_score is None:
                raise ValueError("审核通过 (correct) 时必须填写 final_score")
        else:
            if not self.teacher_comment.strip():
                raise ValueError("退回修改 (returned) 时必须填写退回原因 teacher_comment")
            self.final_score = None
        return self


class TeacherReviewDecisionResponse(BaseModel):
    """POST /api/v1/teacher/reviews/{submission_id} 终审结果响应体。"""

    model_config = ConfigDict(from_attributes=True)

    review_id: UUID
    submission_id: UUID
    assignment_id: UUID
    student_id: UUID
    status: SubmissionStatus
    decision: TeacherDecision
    final_score: float | None = None
    teacher_comment: str
    reviewed_at: datetime


MAX_CUSTOM_RUN_PAYLOAD_BYTES = 262_144  # 256 KB 自定义运行载荷上限


class TeacherCustomRunRequest(BaseModel):
    """POST /api/v1/teacher/reviews/{submission_id}/run 教师自定义样例运行学生代码请求体。"""

    custom_input: Any
    expected_output: Any = None

    @model_validator(mode="after")
    def validate_custom_run_size(self) -> TeacherCustomRunRequest:
        payload_obj: dict[str, Any] = {
            "custom_input": self.custom_input,
            "expected_output": self.expected_output,
        }

        try:
            serialized = json.dumps(payload_obj, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"自定义测试数据无法序列化为合法 JSON: {exc}") from exc

        byte_len = len(serialized.encode("utf-8"))
        if byte_len > MAX_CUSTOM_RUN_PAYLOAD_BYTES:
            raise ValueError(
                f"自定义测试样例体积 ({byte_len} 字节) 超过上限 "
                f"{MAX_CUSTOM_RUN_PAYLOAD_BYTES} 字节 (256 KB)"
            )
        return self


class TeacherCustomRunResponse(BaseModel):
    """POST /api/v1/teacher/reviews/{submission_id}/run 教师自定义运行结果响应体。"""

    submission_id: UUID
    language: AssignmentLanguage
    status: SandboxStatus
    duration_ms: int = Field(default=0, ge=0)
    matched_expected: bool | None = None
    actual: Any = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    error_line: int | None = None


class TeacherBatchApproveRequest(BaseModel):
    """POST /api/v1/teacher/reviews/batch-approve 教师批量采纳 AI 分通过请求体。"""

    submission_ids: list[UUID] = Field(..., min_length=1, max_length=50)
    teacher_comment: str = Field(
        default="AI 初审通过且代码规范良好，教师批量复核通过。",
        max_length=2000,
    )


class TeacherBatchApproveSkippedItem(BaseModel):
    """批量通过中被跳过的提交项与原因。"""

    submission_id: UUID
    reason: str


class TeacherBatchApproveResponse(BaseModel):
    """POST /api/v1/teacher/reviews/batch-approve 批量终审结果汇总。"""

    approved_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    approved_ids: list[UUID] = Field(default_factory=list)
    skipped_items: list[TeacherBatchApproveSkippedItem] = Field(default_factory=list)


class TeacherVerifyCasesRequest(BaseModel):
    """POST /api/v1/teacher/assignments/verify-cases 教师出题时用参考答案验证全部用例（0 AI）。"""

    language: AssignmentLanguage
    entry_signature: EntrySignatureSpec | dict[str, Any] | None = None
    reference_solution: str = Field(..., min_length=1)
    test_cases_config: list[SandboxTestCaseSpec] = Field(
        ..., min_length=1, max_length=MAX_TEST_CASE_COUNT
    )

    @model_validator(mode="after")
    def validate_verify_payload(self) -> TeacherVerifyCasesRequest:
        if not self.reference_solution.strip():
            raise ValueError("参考答案代码不能为空")
        if len(self.reference_solution.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise ValueError(f"参考答案源码大小不能超过 {MAX_SOURCE_BYTES} 字节 (64 KB)")
        case_ids = [c.case_id for c in self.test_cases_config]
        if len(set(case_ids)) != len(case_ids):
            raise ValueError("测试用例存在重复的 case_id")
        if self.language == AssignmentLanguage.PYTHON:
            if isinstance(self.entry_signature, dict) and self.entry_signature.get("name"):
                self.entry_signature = EntrySignatureSpec.model_validate(self.entry_signature)
            elif not isinstance(self.entry_signature, EntrySignatureSpec):
                raise ValueError("Python 题目验题必须配置合法的入口函数签名 entry_signature")
        else:
            self.entry_signature = {}
        return self


class TeacherVerifyCasesResponse(BaseModel):
    """POST /api/v1/teacher/assignments/verify-cases 验题结果响应体（0 AI）。"""

    language: AssignmentLanguage
    static_check: StaticAnalysisResult
    sandbox_result: SandboxRunResult | None = None
    short_circuited: bool = False
    signature_gated: bool = False
    all_passed: bool = False
    passed_count: int = Field(default=0, ge=0)
    total_count: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)
