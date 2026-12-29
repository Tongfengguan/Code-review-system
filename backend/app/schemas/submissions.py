"""学生试运行、两段短事务 POST-SSE 流式初审、版本历史、Diff 与报告详情 DTO（对应接口 9~13）。

- 接口 9：POST /api/v1/assignments/{id}/dry-run（严格 0 LLM、仅跑公开用例、不落库）
- 接口 10：POST /api/v1/assignments/{id}/submissions/stream（POST-SSE 7 类事件帧）
- 接口 11：GET /api/v1/assignments/{id}/submissions/mine
- 接口 12：GET /api/v1/submissions/diff
- 接口 13：GET /api/v1/submissions/{id}/report
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.enums import AssignmentLanguage, SubmissionStatus, TeacherDecision
from review_engine.schemas import (
    MAX_SOURCE_BYTES,
    CodeAnnotation,
    GuardrailAudit,
    GuardrailViolation,
    HiddenTestCoarseStatus,
    PathTraversalError,
    PipelineStepName,
    RubricItemScore,
    SandboxRunResult,
    SandboxStatus,
    StageEventType,
    StaticAnalysisResult,
    StudentSandboxSummary,
    ToolEvidenceBundle,
)

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|c|cpp)$")


def validate_safe_source_filename(v: str) -> str:
    """校验提交源码文件名，防止路径穿越（ERR_PATH_TRAVERSAL）与非法扩展名。"""
    if "/" in v or "\\" in v or ".." in v:
        raise PathTraversalError("源码文件名禁止包含路径分隔符或 '..'")
    if not _SAFE_FILENAME_RE.match(v):
        raise ValueError("文件名仅允许字母/数字/下划线且扩展名须为 .py / .c / .cpp")
    return v


def validate_source_code_size(v: str) -> str:
    """校验源码非空且 UTF-8 字节数不超过 64 KB 上限。"""
    if not v or not v.strip():
        raise ValueError("提交源码不能为空")
    if len(v.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError(f"源码大小不能超过 {MAX_SOURCE_BYTES} 字节 (64 KB)")
    return v


# ==============================================================================
# 接口 9：一键试运行公开用例 (POST /api/v1/assignments/{id}/dry-run)
# ==============================================================================


class _SourceSubmissionRequest(BaseModel):
    filename: str = Field(default="solution.py", min_length=1, max_length=64)
    source_code: str = Field(..., min_length=1)

    _check_filename = field_validator("filename")(validate_safe_source_filename)
    _check_source = field_validator("source_code")(validate_source_code_size)


class DryRunRequest(_SourceSubmissionRequest):
    """POST /api/v1/assignments/{id}/dry-run 请求体。"""


class DryRunResponse(BaseModel):
    """POST /api/v1/assignments/{id}/dry-run 响应体（0 Token、0 LLM、不写入 submissions）。"""

    assignment_id: UUID
    language: AssignmentLanguage
    static_check: StaticAnalysisResult
    sandbox_result: SandboxRunResult | None = None
    short_circuited: bool = False
    signature_gated: bool = False
    total_tokens: Literal[0] = 0


MAX_STUDENT_CUSTOM_INPUT_BYTES = 262_144  # 256 KB 学生自定义调试输入载荷上限


class StudentCustomRunRequest(_SourceSubmissionRequest):
    """POST /api/v1/assignments/{id}/custom-run 学生自定义输入自测请求体（0 LLM）。"""

    custom_input: Any
    expected_output: Any = None

    @model_validator(mode="after")
    def validate_custom_input_size(self) -> StudentCustomRunRequest:
        payload_obj: dict[str, Any] = {
            "custom_input": self.custom_input,
            "expected_output": self.expected_output,
        }
        try:
            serialized = json.dumps(payload_obj, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"自定义输入无法序列化为合法 JSON: {exc}") from exc
        byte_len = len(serialized.encode("utf-8"))
        if byte_len > MAX_STUDENT_CUSTOM_INPUT_BYTES:
            raise ValueError(
                f"自定义测试输入体积 ({byte_len} 字节) 超过上限 "
                f"{MAX_STUDENT_CUSTOM_INPUT_BYTES} 字节 (256 KB)"
            )
        return self


class StudentCustomRunResponse(BaseModel):
    """POST /api/v1/assignments/{id}/custom-run 学生自定义输入自测响应体（0 LLM、不写库）。"""

    assignment_id: UUID
    language: AssignmentLanguage
    static_check: StaticAnalysisResult
    status: SandboxStatus | None = None
    duration_ms: int = Field(default=0, ge=0)
    matched_expected: bool | None = None
    actual: Any = None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    error_line: int | None = None
    short_circuited: bool = False
    signature_gated: bool = False
    total_tokens: Literal[0] = 0


# ==============================================================================
# 接口 10：正式提交与 POST-SSE 流式初审 (POST /api/v1/assignments/{id}/submissions/stream)
# ==============================================================================


class SubmissionStreamRequest(_SourceSubmissionRequest):
    """POST /api/v1/assignments/{id}/submissions/stream 请求体。"""


class SSEStageProgressPayload(BaseModel):
    """event: stage_progress 载荷。"""

    message: str
    submission_id: UUID | None = None
    version_no: int | None = None


class SSEToolResultPayload(BaseModel):
    """event: tool_result 载荷（静态检查结果或面向学生端的沙箱安全摘要，零隐藏明细）。"""

    static: StaticAnalysisResult | dict[str, Any] | None = None
    tests: StudentSandboxSummary | dict[str, Any] | None = None


class SSEGuardrailPayload(BaseModel):
    """event: guardrail 载荷（重试 1 次或触发安全模板兜底通知）。"""

    action: Literal["passed", "retry_once", "safe_template_fallback", "degraded_fallback"]
    reason: str = ""
    violations: list[GuardrailViolation] = Field(default_factory=list)


class SSEAnnotationPayload(BaseModel):
    """event: annotation 载荷（仅在 Step 4 L1/L2 护栏全部通过/兜底后推送）。"""

    annotation: CodeAnnotation


class SSESummaryChunkPayload(BaseModel):
    """event: summary_chunk 载荷（仅在 Step 4 L1/L2 护栏全部通过/兜底后推送）。"""

    chunk: str
    is_final: bool = False


class SSEDonePayload(BaseModel):
    """event: done 载荷（面向学生端终态帧：仅含公开计数与粗粒度隐藏状态，严禁暴露全量通过率）。

    说明：
    - `overall_score` 为 AI 建议分，仅供参考与启发反馈；
    - `passed_ai_gate` 与 `status` 严格由后端确定性规则计算
      （默认要求全量测试通过、非降级且达到门槛分）。
    """

    model_config = ConfigDict(extra="forbid")

    submission_id: UUID
    version_no: int = Field(..., ge=1)
    status: SubmissionStatus
    overall_score: float = Field(..., ge=0, le=100)
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    passed_ai_gate: bool
    public_passed: int = Field(default=0, ge=0)
    public_total: int = Field(default=0, ge=0)
    hidden_test_status: HiddenTestCoarseStatus = "not_evaluated"
    rubric_scores: list[RubricItemScore] = Field(default_factory=list)
    short_circuited: bool = False
    signature_gated: bool = False
    is_degraded: bool = False
    superseded_submission_id: UUID | None = None
    total_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    message: str = ""


class SSEErrorPayload(BaseModel):
    """event: error 载荷（异常补偿置 failed 后向前端推送的错误帧）。"""

    code: str
    message: str
    submission_id: UUID | None = None


class SSEEventFrame(BaseModel):
    """POST-SSE 标准事件信封契约（与 review_engine.StageEvent 严格对齐）。"""

    id: str | None = None
    event_type: StageEventType
    step_name: PipelineStepName
    payload: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = Field(default=0, ge=0)
    timestamp: datetime


# ==============================================================================
# 接口 11、12、13：历史版本列表、双版本 Diff 与完整评审报告详情
# ==============================================================================


class SubmissionHistoryItemResponse(BaseModel):
    """GET /api/v1/assignments/{id}/submissions/mine 本人该题历史提交列表项（零隐藏精确计数）。"""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: UUID
    assignment_id: UUID
    version_no: int = Field(..., ge=1)
    filename: str
    code_sha256: str = Field(..., min_length=64, max_length=64)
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
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class SubmissionDiffResponse(BaseModel):
    """GET /api/v1/submissions/diff?base_id=...&target_id=... 双版本源码对比响应体。"""

    assignment_id: UUID
    language: AssignmentLanguage
    filename: str
    base_submission_id: UUID
    base_version_no: int = Field(..., ge=1)
    base_source_code: str
    target_submission_id: UUID
    target_version_no: int = Field(..., ge=1)
    target_source_code: str
    unified_diff: str


class TeacherReviewSummaryDTO(BaseModel):
    """嵌套在报告详情中的教师人工终审记录摘要。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    submission_id: UUID
    teacher_id: UUID
    teacher_display_name: str | None = None
    decision: TeacherDecision
    final_score: float | None = None
    teacher_comment: str = ""
    reviewed_at: datetime


class StudentToolEvidenceDTO(BaseModel):
    """面向学生端的工具取证摘要（严禁包含隐藏用例明细、精确隐藏计数与全量通过率）。"""

    model_config = ConfigDict(extra="forbid")

    static: StaticAnalysisResult | dict[str, Any] = Field(default_factory=dict)
    tests: StudentSandboxSummary | None = None


class _ReviewReportDetailBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    report_id: UUID
    submission_id: UUID
    assignment_id: UUID
    student_id: UUID
    version_no: int = Field(..., ge=1)
    filename: str
    language: AssignmentLanguage
    is_public_training: bool = False
    source_code: str
    code_sha256: str = Field(..., min_length=64, max_length=64)
    status: SubmissionStatus
    model_name: str
    ai_score: float = Field(..., ge=0, le=100)
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    passed_ai_gate: bool
    public_passed_count: int = Field(default=0, ge=0)
    public_total_count: int = Field(default=0, ge=0)
    rubric_scores: list[RubricItemScore] = Field(default_factory=list)
    annotations: list[CodeAnnotation] = Field(default_factory=list)
    guardrail_audit: GuardrailAudit = Field(default_factory=GuardrailAudit)
    summary_markdown: str
    short_circuited: bool = False
    signature_gated: bool = False
    is_degraded: bool = False
    total_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    teacher_review: TeacherReviewSummaryDTO | None = None
    created_at: datetime


class StudentReviewReportDetailResponse(_ReviewReportDetailBase):
    """GET /api/v1/submissions/{id}/report 学生视角评审报告详情（与教师视角严格隔离）。"""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    viewer_role: Literal["student"] = "student"
    hidden_test_status: HiddenTestCoarseStatus = "not_evaluated"
    tool_evidence: StudentToolEvidenceDTO = Field(default_factory=StudentToolEvidenceDTO)


class TeacherReviewReportDetailResponse(_ReviewReportDetailBase):
    """GET /api/v1/submissions/{id}/report 教师视角完整核验报告详情（保留完整隐藏用例明细）。"""

    viewer_role: Literal["teacher"] = "teacher"
    test_pass_rate: float = Field(..., ge=0.0, le=1.0)
    hidden_passed_count: int = Field(default=0, ge=0)
    hidden_total_count: int = Field(default=0, ge=0)
    tool_evidence: ToolEvidenceBundle | dict[str, Any] = Field(default_factory=dict)


ReviewReportDetailResponse = Annotated[
    StudentReviewReportDetailResponse | TeacherReviewReportDetailResponse,
    Field(discriminator="viewer_role"),
]
