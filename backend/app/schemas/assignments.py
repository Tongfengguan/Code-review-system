"""作业管理与大厅查询接口 DTO（对应接口 3、4、6、7）。

- 接口 3：GET /api/v1/assignments
- 接口 4：GET /api/v1/assignments/{id}（学生端剔除隐藏用例与 expected，教师端返回全量配置）
- 接口 6：POST /api/v1/teacher/assignments
- 接口 7：PUT /api/v1/teacher/assignments/{id}
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
)
from review_engine.schemas import (
    EntrySignatureSpec,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
)

# 单题允许配置的测试用例总数硬上限（出题、私有题库、ZIP 导题与参考答案验题统一对齐）
MAX_TEST_CASE_COUNT = 50


class PublicTestCaseDTO(BaseModel):
    """学生端可见的公开示例测试用例（严禁包含任何 is_public=False 的隐藏用例）。"""

    case_id: str = Field(..., min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    is_public: Literal[True] = True
    input: Any
    expected: Any
    description: str | None = Field(default=None, max_length=240)


class ZipTestCaseParseResponse(BaseModel):
    """POST /api/v1/teacher/assignments/parse-testcases-zip 响应体。"""

    parsed_cases: list[SandboxTestCaseSpec] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)


class AssignmentListItemResponse(BaseModel):
    """GET /api/v1/assignments 作业列表单项摘要（含通过/参与人数与本人最新状态）。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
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
    pending_teacher_count: int = Field(default=0, ge=0)
    my_latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    my_latest_ai_score: float | None = None
    my_final_score: float | None = None
    created_at: datetime
    updated_at: datetime


class StudentSetSiblingNavDTO(BaseModel):
    """工作台顶部切题导航用的同套题姐妹题简要信息。"""

    assignment_id: UUID
    title: str
    weight_percent: float
    is_ai_passed: bool = False
    needs_revision: bool = False


class StudentAssignmentSetContextDTO(BaseModel):
    """若当前作业属于某个作业套题，则附加套题上下文与锁定状态。"""

    set_id: UUID
    set_title: str
    weight_percent: float
    set_status: SetSubmissionStatus
    is_set_locked: bool = False
    is_ai_passed: bool = False
    needs_revision: bool = False
    best_ai_passed_score: float | None = None
    siblings: list[StudentSetSiblingNavDTO] = Field(default_factory=list)


class StudentAssignmentDetailResponse(BaseModel):
    """GET /api/v1/assignments/{id} 学生端作业详情（隐藏用例已彻底剥离）。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    title: str
    description_md: str
    language: AssignmentLanguage
    starter_code: str
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    rubric_config: list[RubricDimensionSpec]
    public_test_cases: list[PublicTestCaseDTO]
    hidden_case_count: int = Field(default=0, ge=0)
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    deadline: datetime | None = None
    is_published: bool = True
    is_public_training: bool = False
    is_deadline_passed: bool = False
    has_reference_solution: bool = False
    reference_solution: str | None = None
    passed_count: int = Field(default=0, ge=0)
    participant_count: int = Field(default=0, ge=0)
    my_latest_status: StudentAssignmentViewStatus = StudentAssignmentViewStatus.UNSUBMITTED
    my_latest_ai_score: float | None = None
    my_final_score: float | None = None
    is_locked_correct: bool = False
    set_context: StudentAssignmentSetContextDTO | None = None
    created_at: datetime
    updated_at: datetime


class TeacherAssignmentDetailResponse(BaseModel):
    """GET /api/v1/assignments/{id} 教师端作业详情（包含公开与隐藏全量用例配置）。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    title: str
    description_md: str
    language: AssignmentLanguage
    starter_code: str
    reference_solution: str | None = None
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    rubric_config: list[RubricDimensionSpec]
    test_cases_config: list[SandboxTestCaseSpec]
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    deadline: datetime | None = None
    is_published: bool = True
    is_public_training: bool = False
    passed_count: int = Field(default=0, ge=0)
    participant_count: int = Field(default=0, ge=0)
    pending_teacher_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


def _validate_assignment_rules(
    language: AssignmentLanguage,
    entry_signature: EntrySignatureSpec | dict[str, Any] | None,
    rubric_config: list[RubricDimensionSpec],
    test_cases_config: list[SandboxTestCaseSpec],
    ai_pass_threshold: float,
    max_score: float,
) -> EntrySignatureSpec | dict[str, Any]:
    """发题与更新作业的公共业务约束校验。"""
    normalized_sig: EntrySignatureSpec | dict[str, Any]
    if language == AssignmentLanguage.PYTHON:
        if not entry_signature:
            raise ValueError("Python 函数模式作业必须提供 entry_signature 入口函数签名约束")
        if isinstance(entry_signature, dict):
            normalized_sig = EntrySignatureSpec.model_validate(entry_signature)
        else:
            normalized_sig = entry_signature
    else:
        # C / C++ 采用 main() 标准输入输出模式，固定归一化为空字典 {}
        normalized_sig = {}

    if not rubric_config:
        raise ValueError("rubric_config 评分细则不能为空")
    rubric_sum = sum(item.max_score for item in rubric_config)
    if abs(rubric_sum - max_score) > 0.01:
        msg = f"Rubric 维度满分总和 ({rubric_sum:.2f}) 必须等于作业满分 ({max_score:.2f})"
        raise ValueError(msg)

    if ai_pass_threshold > max_score:
        raise ValueError("ai_pass_threshold 初审门槛分不得超过 max_score")

    if not test_cases_config:
        raise ValueError("test_cases_config 测试用例配置不能为空")
    if len(test_cases_config) > MAX_TEST_CASE_COUNT:
        raise ValueError(f"test_cases_config 测试用例总数不得超过 {MAX_TEST_CASE_COUNT} 组")
    rubric_ids = [r.item_id for r in rubric_config]
    if len(set(rubric_ids)) != len(rubric_ids):
        raise ValueError("rubric_config 中存在重复的 item_id")
    if len(rubric_config) > 20:
        raise ValueError("rubric_config 评分维度总数不得超过 20 项")
    case_ids = [c.case_id for c in test_cases_config]
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("test_cases_config 中存在重复的 case_id")
    if not any(c.is_public for c in test_cases_config):
        raise ValueError("至少需要配置 1 条公开测试用例 (is_public=True) 供学生试运行")

    return normalized_sig


class AssignmentCreateRequest(BaseModel):
    """POST /api/v1/teacher/assignments 教师新建作业请求体。"""

    title: str = Field(..., min_length=1, max_length=128)
    description_md: str = Field(..., min_length=1, max_length=50000)
    language: AssignmentLanguage = AssignmentLanguage.PYTHON
    starter_code: str = Field(..., min_length=1, max_length=65536)
    reference_solution: str | None = Field(default=None, max_length=65536)
    entry_signature: EntrySignatureSpec | dict[str, Any] | None = None
    rubric_config: list[RubricDimensionSpec] = Field(..., min_length=1, max_length=20)
    test_cases_config: list[SandboxTestCaseSpec] = Field(
        ..., min_length=1, max_length=MAX_TEST_CASE_COUNT
    )
    ai_pass_threshold: float = Field(default=60.0, ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    deadline: datetime | None = None
    is_published: bool = True

    @model_validator(mode="after")
    def validate_create_payload(self) -> AssignmentCreateRequest:
        self.entry_signature = _validate_assignment_rules(
            language=self.language,
            entry_signature=self.entry_signature,
            rubric_config=self.rubric_config,
            test_cases_config=self.test_cases_config,
            ai_pass_threshold=self.ai_pass_threshold,
            max_score=self.max_score,
        )
        return self


class AssignmentUpdateRequest(AssignmentCreateRequest):
    """PUT /api/v1/teacher/assignments/{id} 教师更新作业配置请求体。"""
