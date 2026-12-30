"""教师私有题库接口 DTO（仅教师可见，严格对学生隔离）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas._validators import MAX_TEST_CASE_COUNT, validate_assignment_rules
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    BankProblemStatus,
)
from review_engine.schemas import (
    EntrySignatureSpec,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
)


class BankProblemListItemResponse(BaseModel):
    """GET /api/v1/teacher/bank 教师私有题库列表项。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    title: str
    language: AssignmentLanguage
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    bank_status: BankProblemStatus = BankProblemStatus.DRAFT
    public_case_count: int = Field(default=0, ge=0)
    hidden_case_count: int = Field(default=0, ge=0)
    used_in_sets_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class BankProblemDetailResponse(BaseModel):
    """GET /api/v1/teacher/bank/{id} 教师私有题库题目完整详情。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    teacher_id: UUID
    title: str
    description_md: str
    language: AssignmentLanguage
    starter_code: str
    reference_solution: str | None = None
    entry_signature: EntrySignatureSpec | dict[str, Any] = Field(default_factory=dict)
    rubric_config: list[RubricDimensionSpec] = Field(default_factory=list)
    test_cases_config: list[SandboxTestCaseSpec] = Field(
        default_factory=list,
        max_length=MAX_TEST_CASE_COUNT,
    )
    ai_pass_threshold: float = Field(..., ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    bank_status: BankProblemStatus = BankProblemStatus.DRAFT
    used_in_sets_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class BankProblemUpsertRequest(BaseModel):
    """新建/编辑教师私有题库题目请求体。

    - bank_status='draft'（编辑中）：放宽校验，允许教师保存半成品题面、未配齐的评分项或用例；
    - bank_status='ready'（已完成）：执行完整发题校验，确保可直接被拉入作业套题。
    """

    title: str = Field(..., min_length=1, max_length=128)
    description_md: str = Field(default="", max_length=50000)
    language: AssignmentLanguage = AssignmentLanguage.PYTHON
    starter_code: str = Field(default="", max_length=65536)
    reference_solution: str | None = Field(default=None, max_length=65536)
    entry_signature: EntrySignatureSpec | dict[str, Any] | None = None
    rubric_config: list[RubricDimensionSpec] = Field(default_factory=list, max_length=20)
    test_cases_config: list[SandboxTestCaseSpec] = Field(
        default_factory=list,
        max_length=MAX_TEST_CASE_COUNT,
    )
    ai_pass_threshold: float = Field(default=60.0, ge=0, le=100)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: AssignmentPolicyLevel = AssignmentPolicyLevel.STRICT_SOCRATIC
    bank_status: BankProblemStatus = BankProblemStatus.DRAFT

    @model_validator(mode="after")
    def validate_by_bank_status(self) -> BankProblemUpsertRequest:
        if self.bank_status == BankProblemStatus.READY:
            if not self.description_md.strip():
                raise ValueError("标记为「已完成」时，题目描述不能为空")
            if not self.starter_code.strip():
                raise ValueError("标记为「已完成」时，初始代码模板不能为空")
            self.entry_signature = validate_assignment_rules(
                language=self.language,
                entry_signature=self.entry_signature,
                rubric_config=self.rubric_config,
                test_cases_config=self.test_cases_config,
                ai_pass_threshold=self.ai_pass_threshold,
                max_score=self.max_score,
            )
        else:
            # 编辑中草稿：清理 C/C++ entry_signature，校验不重复 case_id（若已填）
            if self.language != AssignmentLanguage.PYTHON:
                self.entry_signature = {}
            elif self.entry_signature is None:
                self.entry_signature = {}
            if self.ai_pass_threshold > self.max_score:
                raise ValueError("ai_pass_threshold 初审门槛分不得超过 max_score")
            if len(self.test_cases_config) > MAX_TEST_CASE_COUNT:
                raise ValueError(
                    f"test_cases_config 测试用例总数不得超过 {MAX_TEST_CASE_COUNT} 组"
                )
            case_ids = [c.case_id for c in self.test_cases_config]
            if len(set(case_ids)) != len(case_ids):
                raise ValueError("test_cases_config 中存在重复的 case_id")
        return self
