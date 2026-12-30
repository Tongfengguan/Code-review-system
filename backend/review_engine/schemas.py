"""轻量 AI 评审内核（review_engine）核心 Pydantic v2 数据契约与 L1 校验规则。

模块边界红线：本模块及 review_engine 子包严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

# ==============================================================================
# 1. 全局冻结常量与基础字面量类型
# ==============================================================================

SENTINEL_START = "__EDUCODE_RESULT_START__"
SENTINEL_END = "__EDUCODE_RESULT_END__"
HIDDEN_CASE_REDACTED = "[HIDDEN_CASE_REDACTED]"
MAX_SOURCE_BYTES = 65536  # 64 KB 防 DoS 静态解析上限

ProgrammingLanguage = Literal["python", "c", "cpp"]
PolicyLevel = Literal["strict_socratic", "guided_hint"]
AnnotationSeverity = Literal["error", "warning", "info", "hint"]
AnnotationCategory = Literal["logic", "runtime", "style", "complexity", "security", "rubric"]
StageEventType = Literal[
    "stage_progress",
    "tool_result",
    "guardrail",
    "annotation",
    "summary_chunk",
    "done",
    "error",
]
PipelineStepName = Literal["pre_check", "sandbox_test", "ai_review", "guardrail", "done"]
GuardrailLayer = Literal["L1_SCHEMA", "L2_ANTI_LEAK"]
SandboxStatus = Literal["ok", "runtime_error", "compile_error", "timeout", "oom", "infra_error"]
GatePolicy = Literal["all_tests_pass"]
GateOutcome = Literal["passed", "rejected", "failed"]
GateReasonCode = Literal[
    "passed",
    "short_circuited",
    "signature_gated",
    "review_degraded",
    "missing_test_results",
    "sandbox_infra_error",
    "incomplete_test_results",
    "sandbox_compile_error",
    "sandbox_timeout",
    "sandbox_oom",
    "sandbox_runtime_error",
    "sandbox_tests_failed",
    "ai_score_below_threshold",
]
HiddenTestCoarseStatus = Literal[
    "not_configured",
    "not_evaluated",
    "all_passed",
    "not_all_passed",
]


# ==============================================================================
# 2. 内核领域异常定义
# ==============================================================================


class UpstreamLLMError(RuntimeError):
    """上游大模型 API 限流、5xx 或超时重试耗尽异常。"""


class PathTraversalError(ValueError):
    """沙箱文件名或临时挂载目录命中路径穿越防护异常（错误码前缀 ERR_PATH_TRAVERSAL）。"""

    def __init__(self, detail: str = "非法文件路径或目录穿越") -> None:
        msg = detail if detail.startswith("ERR_PATH_TRAVERSAL") else f"ERR_PATH_TRAVERSAL: {detail}"
        super().__init__(msg)


# ==============================================================================
# 3. Step 1 前置静态/编译取证出入参契约
# ==============================================================================


class EntrySignatureSpec(BaseModel):
    """Python 函数模式入口函数签名约束（C/C++ main() 模式无需此配置）。"""

    name: str = Field(..., min_length=1, max_length=64)
    required_args: int = Field(..., ge=0)
    total_args: int = Field(..., ge=0)

    @model_validator(mode="after")
    def validate_arg_counts(self) -> EntrySignatureSpec:
        if self.total_args < self.required_args:
            raise ValueError("entry_signature.total_args 不得小于 required_args")
        return self


class DetectedFunctionSignature(BaseModel):
    """AST 提取的学生源码顶层函数签名信息。"""

    name: str
    required_args: int = Field(..., ge=0)
    total_args: int = Field(..., ge=0)
    lineno: int = Field(..., ge=1)
    end_lineno: int = Field(..., ge=1)


class StaticIssue(BaseModel):
    """静态/编译前置检查单条诊断项（ast / ruff / gcc / g++ / security）。"""

    source: Literal["ast", "ruff", "gcc", "g++", "security"]
    code: str = Field(..., min_length=1, max_length=64)
    severity: Literal["error", "warning", "info"]
    line: int = Field(default=1, ge=1)
    col: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    end_col: int | None = Field(default=None, ge=1)
    message: str = Field(..., min_length=1, max_length=500)


class StaticAnalysisResult(BaseModel):
    """Step 1 零代码执行静态/编译取证标准化输出。"""

    language: ProgrammingLanguage = "python"
    syntax_valid: bool
    infra_error: bool = False
    signature_mismatch: bool = False
    signature_error: str | None = None
    file_size_bytes: int = Field(default=0, ge=0)
    total_lines: int = Field(default=1, ge=1)
    cyclomatic_complexity: int = Field(default=1, ge=1)
    max_loop_depth: int = Field(default=0, ge=0)
    signatures: list[DetectedFunctionSignature] = Field(default_factory=list)
    risky_calls: list[str] = Field(default_factory=list)
    issues: list[StaticIssue] = Field(default_factory=list)
    issue_lines: list[int] = Field(default_factory=list)


# ==============================================================================
# 4. Step 2 单容器加固沙箱执行与宿主机外置断言脱敏契约
# ==============================================================================


class SandboxTestCaseSpec(BaseModel):
    """宿主机侧完整测试用例配置（含 expected 真值，严禁直接挂载进容器）。"""

    case_id: str = Field(..., min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    is_public: bool = True
    input: Any
    expected: Any
    description: str | None = Field(default=None, max_length=240)


class StrippedCaseInput(BaseModel):
    """写入容器 /runner_input/cases.json 的纯输入项（extra='forbid' 物理阻断 expected 混入）。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1, max_length=64)
    input: Any


class ContainerInputEnvelope(BaseModel):
    """挂载进容器 /runner_input/cases.json 的顶层载荷契约。"""

    model_config = ConfigDict(extra="forbid")

    language: ProgrammingLanguage = "python"
    entry_name: str | None = None
    inputs: list[StrippedCaseInput] = Field(default_factory=list)


class ContainerSingleCaseEnvelope(BaseModel):
    """挂载进单用例隔离容器 /runner_input/case.json 的最小载荷（零 case_id、expected）。"""

    model_config = ConfigDict(extra="forbid")

    language: ProgrammingLanguage = "python"
    entry_name: str | None = None
    input: Any


class PublicCaseExecutionResult(BaseModel):
    """面向学生端的公开测试用例执行结果（物理排除隐藏用例）。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    is_public: Literal[True] = True
    passed: bool
    input: Any
    expected: Any
    actual: Any | None = None
    error: str | None = None
    error_line: int | None = None


class StudentSandboxSummary(BaseModel):
    """面向学生端的沙箱执行摘要（仅含公开用例明细与粗粒度隐藏状态，严禁暴露隐藏明细或全量通过率）。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    status: SandboxStatus
    duration_ms: int = Field(default=0, ge=0)
    public_passed: int = Field(default=0, ge=0)
    public_total: int = Field(default=0, ge=0)
    hidden_test_status: HiddenTestCoarseStatus = "not_evaluated"
    stdout: str = ""
    stderr: str = ""
    public_case_results: list[PublicCaseExecutionResult] = Field(default_factory=list)


def compute_hidden_test_status(
    hidden_passed: int,
    hidden_total: int,
    *,
    evaluated: bool = True,
) -> HiddenTestCoarseStatus:
    """将隐藏测试内部计数映射为明确设计的粗粒度二值状态，避免暴露精确通过数。"""
    if hidden_total <= 0:
        return "not_configured"
    if not evaluated:
        return "not_evaluated"
    return "all_passed" if hidden_passed >= hidden_total else "not_all_passed"


def build_student_sandbox_summary(sandbox_res: SandboxRunResult) -> StudentSandboxSummary:
    """将内部全量 SandboxRunResult 投影为学生安全摘要，彻底剥离隐藏用例与全量计数/通过率。"""
    public_cases = [
        PublicCaseExecutionResult(
            case_id=cr.case_id,
            is_public=True,
            passed=cr.passed,
            input=cr.input,
            expected=cr.expected,
            actual=cr.actual,
            error=cr.error,
            error_line=cr.error_line,
        )
        for cr in sandbox_res.case_results
        if cr.is_public
    ]
    hidden_status = compute_hidden_test_status(
        sandbox_res.hidden_passed,
        sandbox_res.hidden_total,
        evaluated=True,
    )
    return StudentSandboxSummary(
        ok=sandbox_res.ok,
        status=sandbox_res.status,
        duration_ms=sandbox_res.duration_ms,
        public_passed=sandbox_res.public_passed,
        public_total=sandbox_res.public_total,
        hidden_test_status=hidden_status,
        stdout=sandbox_res.stdout,
        stderr=sandbox_res.stderr,
        public_case_results=public_cases,
    )


class CaseExecutionResult(BaseModel):
    """宿主机外置断言并完成隐藏用例脱敏后的单条用例结果。"""

    case_id: str
    is_public: bool
    passed: bool
    input: Any
    expected: Any
    actual: Any | None = None
    error: str | None = None
    error_line: int | None = None


class SandboxRunResult(BaseModel):
    """Step 2 单容器加固沙箱跑测与外置脱敏汇总结果。"""

    ok: bool
    status: SandboxStatus
    exit_code: int
    duration_ms: int = Field(default=0, ge=0)
    passed_count: int = Field(default=0, ge=0)
    total_count: int = Field(default=0, ge=0)
    pass_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    public_passed: int = Field(default=0, ge=0)
    public_total: int = Field(default=0, ge=0)
    hidden_passed: int = Field(default=0, ge=0)
    hidden_total: int = Field(default=0, ge=0)
    stdout: str = ""
    stderr: str = ""
    case_results: list[CaseExecutionResult] = Field(default_factory=list)


class ToolEvidenceBundle(BaseModel):
    """落库至 review_reports.tool_evidence 的前置静态与沙箱脱敏测试证据包。"""

    static: StaticAnalysisResult | dict[str, Any]
    tests: SandboxRunResult | dict[str, Any] | None = None


# ==============================================================================
# 5. SSE 阶段事件、L1/L2 护栏审计与核心评审结果契约
# ==============================================================================


class StageEvent(BaseModel):
    """4 步流水线面向 POST-SSE 的 7 类轻量化阶段推送事件。"""

    event_type: StageEventType
    step_name: PipelineStepName
    payload: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = Field(default=0, ge=0)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MinimalFixSnippet(BaseModel):
    """非核心风格/语法类批注可选携带的极简修复示意（严格限制 <= 3 行）。"""

    original_snippet: str = Field(..., max_length=240)
    suggested_snippet: str = Field(..., max_length=240)
    rationale: str = Field(..., max_length=160)

    @field_validator("original_snippet", "suggested_snippet")
    @classmethod
    def limit_lines(cls, v: str) -> str:
        if len(v.strip().splitlines()) > 3:
            raise ValueError("L2_CODE_BLOCK_LIMIT: minimal_fix 不得超过 3 行")
        return v


class CodeAnnotation(BaseModel):
    """行级代码批注契约（内置 L1 行号越界、静态证据漂移与 L2 核心缺陷禁带修复码校验）。"""

    annotation_id: str = Field(..., min_length=1, max_length=64)
    line_start: int = Field(..., json_schema_extra={"minimum": 1})
    line_end: int = Field(..., json_schema_extra={"minimum": 1})
    col_start: int = Field(default=1, ge=1)
    col_end: int = Field(default=1, ge=1)
    severity: AnnotationSeverity
    category: AnnotationCategory
    rubric_item_id: str = Field(..., min_length=1, max_length=64)
    evidence_source: str = Field(..., min_length=1, max_length=80)
    title: str = Field(..., min_length=1, max_length=80)
    diagnosis: str = Field(..., min_length=1, max_length=400)
    socratic_hint: str = Field(..., min_length=1, max_length=400)
    minimal_fix: MinimalFixSnippet | None = None

    @model_validator(mode="after")
    def validate_bounds_and_evidence(self, info: ValidationInfo) -> CodeAnnotation:
        ctx = info.context if isinstance(info.context, dict) else {}
        total_lines = ctx.get("total_lines")

        if (
            self.line_start < 1
            or self.line_end < 1
            or self.line_end < self.line_start
            or (total_lines is not None and self.line_end > total_lines)
        ):
            raise ValueError("L1_LINE_OOB: 批注行号区间越界")

        if self.minimal_fix is not None and self.category in ("logic", "runtime", "complexity"):
            raise ValueError(
                "L2_FIX_CATEGORY_VIOLATION: 核心逻辑/运行时/复杂度批注禁止携带修复代码"
            )

        ev_source_norm = self.evidence_source.strip().lower()
        if (
            "strict_evidence_lines" in ctx
            and ctx["strict_evidence_lines"] is not None
            and ev_source_norm.startswith(("ruff:", "ast:", "gcc:", "g++:", "security:"))
        ):
            strict_lines: set[int] = {int(ln) for ln in ctx["strict_evidence_lines"]}
            allow_sig_exempt = bool(ctx.get("signature_mismatch", True))
            if (
                not (allow_sig_exempt and ev_source_norm == "ast:signature_mismatch")
                and self.line_start not in strict_lines
            ):
                raise ValueError(
                    f"L1_EVIDENCE_DRIFT: {self.evidence_source} 行号 {self.line_start} 漂移"
                )
        return self


class GuardrailViolation(BaseModel):
    """L1 结构真值层或 L2 防答案泄露层命中的单条违规记录。"""

    layer: GuardrailLayer
    rule_id: str = Field(..., min_length=1, max_length=64)
    field_path: str = Field(..., min_length=1, max_length=128)
    matched_excerpt: str = Field(default="", max_length=200)
    reason: str = Field(..., min_length=1, max_length=240)


class GuardrailAudit(BaseModel):
    """Step 4 防泄露护栏审计轨迹。"""

    l1_l2_triggered: bool = False
    retried_once: bool = False
    fallback_applied: bool = False
    violations: list[GuardrailViolation] = Field(default_factory=list)


class RubricDimensionSpec(BaseModel):
    """作业题目配置中的单个 Rubric 评分维度定义。"""

    item_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=80)
    max_score: float = Field(..., gt=0, le=100)
    criteria: str = Field(default="", max_length=400)


class RubricItemScore(BaseModel):
    """AI 评审输出的单个 Rubric 维度得分明细（物理忽略未声明字段防泄题旁路）。"""

    model_config = ConfigDict(extra="ignore")

    item_id: str = Field(default="default", min_length=1, max_length=64)
    title: str = Field(default="", max_length=120)
    max_score: float | None = Field(default=None, ge=0, le=100)
    awarded_score: float = Field(..., ge=0, le=100)
    rationale: str = Field(default="", max_length=400)

    def get(self, key: str, default: Any = None) -> Any:
        """兼容字典式 .get('awarded_score', 0) 读取。"""
        if hasattr(self, key):
            return getattr(self, key)
        if self.model_extra and key in self.model_extra:
            return self.model_extra[key]
        return default

    @model_validator(mode="after")
    def validate_item_score_bounds(self, info: ValidationInfo) -> RubricItemScore:
        ctx = info.context if isinstance(info.context, dict) else {}
        if self.max_score is not None and self.awarded_score > self.max_score + 1e-6:
            raise ValueError(
                f"L1_SCORE_OOB: 分项 '{self.item_id}' 得分 {self.awarded_score:.2f} "
                f"超过单项上限 {self.max_score:.2f}"
            )
        rubric_max_scores = ctx.get("rubric_max_scores")
        if isinstance(rubric_max_scores, dict) and self.item_id in rubric_max_scores:
            spec_max = float(rubric_max_scores[self.item_id])
            if self.awarded_score > spec_max + 1e-6:
                raise ValueError(
                    f"L1_SCORE_OOB: 分项 '{self.item_id}' 得分 {self.awarded_score:.2f} "
                    f"超过题目配置单项上限 {spec_max:.2f}"
                )
            if self.max_score is not None and self.max_score > spec_max + 1e-6:
                raise ValueError(
                    f"L1_SCORE_OOB: 分项 '{self.item_id}' 声明满分 {self.max_score:.2f} "
                    f"超过题目配置单项上限 {spec_max:.2f}"
                )
        return self


class ReviewResultSchema(BaseModel):
    """4 步确定性评审流水线最终输出契约（含 L1 分项上限、总分上限与总分一致性校验）。"""

    overall_score: float = Field(..., ge=0, le=100)
    pass_rate: float = Field(..., ge=0.0, le=1.0)
    rubric_scores: list[RubricItemScore] = Field(default_factory=list)
    annotations: list[CodeAnnotation] = Field(default_factory=list)
    summary_markdown: str
    guardrail_audit: GuardrailAudit = Field(default_factory=GuardrailAudit)
    short_circuited: bool = False
    signature_gated: bool = False
    is_degraded: bool = False
    total_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_total_score_consistency(self, info: ValidationInfo) -> ReviewResultSchema:
        ctx = info.context if isinstance(info.context, dict) else {}

        ctx_max_score = ctx.get("max_score")
        if ctx_max_score is not None:
            max_limit = float(ctx_max_score)
            if self.overall_score > max_limit + 1e-6:
                raise ValueError(
                    f"L1_SCORE_OOB: 总分 {self.overall_score:.2f} "
                    f"超过题目满分上限 {max_limit:.2f}"
                )

        rubric_max_scores = ctx.get("rubric_max_scores")
        has_rubric_spec = isinstance(rubric_max_scores, dict) and len(rubric_max_scores) > 0
        if (
            has_rubric_spec
            and not (self.short_circuited or self.is_degraded)
            and not self.rubric_scores
        ):
            raise ValueError("L1_SCORE_MISMATCH: 配置了评分维度时 rubric_scores 不得为空")

        if self.rubric_scores:
            seen_item_ids: set[str] = set()
            item_caps: list[float] = []
            all_have_cap = True
            for item in self.rubric_scores:
                if item.item_id in seen_item_ids:
                    raise ValueError(
                        f"L1_SCORE_MISMATCH: rubric_scores 存在重复评分维度 '{item.item_id}'"
                    )
                seen_item_ids.add(item.item_id)
                if has_rubric_spec:
                    if item.item_id not in rubric_max_scores:
                        raise ValueError(
                            f"L1_SCORE_OOB: rubric_scores 包含未配置的评分维度 '{item.item_id}'"
                        )
                    item_caps.append(float(rubric_max_scores[item.item_id]))
                elif item.max_score is not None:
                    item_caps.append(float(item.max_score))
                else:
                    all_have_cap = False
                    break

            summed_awarded = sum(float(item.awarded_score) for item in self.rubric_scores)
            if all_have_cap and item_caps:
                total_rubric_cap = sum(item_caps)
                if self.overall_score > total_rubric_cap + 1e-6:
                    raise ValueError(
                        f"L1_SCORE_OOB: 总分 {self.overall_score:.2f} "
                        f"超过评分维度满分总和 {total_rubric_cap:.2f}"
                    )
                if summed_awarded > total_rubric_cap + 1e-6:
                    raise ValueError(
                        f"L1_SCORE_OOB: 分项得分总和 {summed_awarded:.2f} "
                        f"超过评分维度满分总和 {total_rubric_cap:.2f}"
                    )

            if ctx_max_score is not None and summed_awarded > float(ctx_max_score) + 1e-6:
                raise ValueError(
                    f"L1_SCORE_OOB: 分项得分总和 {summed_awarded:.2f} "
                    f"超过题目满分上限 {float(ctx_max_score):.2f}"
                )

            if not (self.short_circuited or self.is_degraded):
                if abs(summed_awarded - self.overall_score) > 0.5:
                    msg = (
                        f"L1_SCORE_MISMATCH: 分项总和 {summed_awarded:.2f} "
                        f"与总分 {self.overall_score:.2f} 不一致"
                    )
                    raise ValueError(msg)
        return self


class ReviewContext(BaseModel):
    """传入 ReviewPipeline.execute 的标准化上下文契约。"""

    assignment_title: str = ""
    description_md: str = ""
    language: ProgrammingLanguage = "python"
    filename: str = "solution.py"
    source_code: str
    entry_signature: EntrySignatureSpec | None = None
    rubric_config: list[RubricDimensionSpec] = Field(default_factory=list)
    test_cases: list[SandboxTestCaseSpec] = Field(default_factory=list)
    max_score: float = Field(default=100.0, gt=0, le=100)
    policy_level: PolicyLevel = "strict_socratic"
    sandbox_timeout_sec: int = Field(default=5, ge=1, le=30)


class PipelineExecutionOutput(BaseModel):
    """ReviewPipeline.execute 完整返回结构（报告 + 工具取证包）。"""

    report: ReviewResultSchema
    tool_evidence: ToolEvidenceBundle


class DeterministicGateDecision(BaseModel):
    """后端确定性 AI 初审过审裁决结果（将模型建议分与确定性测试门槛彻底解耦）。"""

    gate_policy: GatePolicy = "all_tests_pass"
    deterministic_tests_passed: bool
    ai_score_passed: bool
    passed_ai_gate: bool
    outcome: GateOutcome
    reason_code: GateReasonCode
    public_passed: int = Field(default=0, ge=0)
    public_total: int = Field(default=0, ge=0)
    hidden_passed: int = Field(default=0, ge=0)
    hidden_total: int = Field(default=0, ge=0)
    total_passed: int = Field(default=0, ge=0)
    total_count: int = Field(default=0, ge=0)


def _extract_static_flags(
    static_ev: StaticAnalysisResult | dict[str, Any] | None,
) -> tuple[bool, bool]:
    """从工具取证中提取静态语法是否合法与是否存在入口签名不符。"""
    if isinstance(static_ev, StaticAnalysisResult):
        return bool(static_ev.syntax_valid), bool(static_ev.signature_mismatch)
    if isinstance(static_ev, dict):
        syntax_valid = bool(static_ev.get("syntax_valid", True))
        sig_mismatch = bool(static_ev.get("signature_mismatch", False))
        return syntax_valid, sig_mismatch
    return True, False


_SANDBOX_FAIL_REASON_MAP: dict[str, GateReasonCode] = {
    "compile_error": "sandbox_compile_error",
    "timeout": "sandbox_timeout",
    "oom": "sandbox_oom",
    "runtime_error": "sandbox_runtime_error",
}


def _extract_sandbox_metrics(
    tests_ev: SandboxRunResult | dict[str, Any] | None,
) -> dict[str, Any] | None:
    """将 SandboxRunResult 或字典归一化为确定性门控判定所需的客观测试指标。"""
    if tests_ev is None:
        return None
    raw = tests_ev.model_dump() if isinstance(tests_ev, SandboxRunResult) else tests_ev
    if not isinstance(raw, dict):
        return None
    raw_cases = raw.get("case_results")
    case_passed_flags = (
        [bool(c.get("passed", False)) for c in raw_cases if isinstance(c, dict)]
        if isinstance(raw_cases, list)
        else []
    )
    pub_passed = int(raw.get("public_passed", 0) or 0)
    pub_total = int(raw.get("public_total", 0) or 0)
    hid_passed = int(raw.get("hidden_passed", 0) or 0)
    hid_total = int(raw.get("hidden_total", 0) or 0)
    return {
        "ok": bool(raw.get("ok", False)),
        "status": str(raw.get("status") or "runtime_error"),
        "passed_count": int(raw.get("passed_count", pub_passed + hid_passed) or 0),
        "total_count": int(raw.get("total_count", pub_total + hid_total) or 0),
        "public_passed": pub_passed,
        "public_total": pub_total,
        "hidden_passed": hid_passed,
        "hidden_total": hid_total,
        "case_passed_flags": case_passed_flags,
    }


def evaluate_ai_gate(
    *,
    report: ReviewResultSchema,
    tool_evidence: ToolEvidenceBundle,
    ai_pass_threshold: float,
    expected_test_count: int | None = None,
    gate_policy: GatePolicy = "all_tests_pass",
) -> DeterministicGateDecision:
    """按确定性规则独立计算 AI 初审过审结论与流转方向。

    规则层次（严禁模型高分覆盖确定性失败或无法验证状态）：
    1. 语法/编译短路或入口函数签名门控失败 -> rejected (passed_ai_gate=False)；
    2. 模型降级（is_degraded=True）、缺失测试结果、沙箱基础设施故障（infra_error）或
       测试执行条数不完整 -> failed（无法验证，绝不误判为通过，passed_ai_gate=False）；
    3. 默认 all_tests_pass 策略下，要求沙箱状态 ok 且全部公开与隐藏测试用例 100% 通过；
       任意编译/超时/OOM/运行错误或用例失败 -> rejected (passed_ai_gate=False)；
    4. 在全部确定性测试通过且未降级的前提下，校验模型建议分 overall_score >= ai_pass_threshold；
       未达门槛 -> rejected，达标 -> passed。
    """
    static_syntax_valid, static_sig_mismatch = _extract_static_flags(tool_evidence.static)
    sb = _extract_sandbox_metrics(tool_evidence.tests)

    pub_passed = sb["public_passed"] if sb is not None else 0
    pub_total = sb["public_total"] if sb is not None else 0
    hid_passed = sb["hidden_passed"] if sb is not None else 0
    hid_total = sb["hidden_total"] if sb is not None else 0
    total_passed = sb["passed_count"] if sb is not None else 0
    total_count = sb["total_count"] if sb is not None else 0
    ai_score_passed = float(report.overall_score) >= float(ai_pass_threshold)

    def _decision(
        *,
        det_passed: bool,
        passed_gate: bool,
        outcome: GateOutcome,
        reason_code: GateReasonCode,
    ) -> DeterministicGateDecision:
        return DeterministicGateDecision(
            gate_policy=gate_policy,
            deterministic_tests_passed=det_passed,
            ai_score_passed=ai_score_passed,
            passed_ai_gate=passed_gate,
            outcome=outcome,
            reason_code=reason_code,
            public_passed=max(0, pub_passed),
            public_total=max(0, pub_total),
            hidden_passed=max(0, hid_passed),
            hidden_total=max(0, hid_total),
            total_passed=max(0, total_passed),
            total_count=max(0, total_count),
        )

    # 1. 前置语法/编译短路或签名门控
    if report.short_circuited or not static_syntax_valid:
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="rejected",
            reason_code="short_circuited",
        )
    if report.signature_gated or static_sig_mismatch:
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="rejected",
            reason_code="signature_gated",
        )

    # 2. 缺失测试结果或沙箱基础设施故障（无法验证 -> failed）
    if sb is None:
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="failed",
            reason_code="missing_test_results",
        )
    if sb["status"] == "infra_error":
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="failed",
            reason_code="sandbox_infra_error",
        )
    min_expected = expected_test_count if expected_test_count is not None else 1
    if total_count <= 0 or (expected_test_count is not None and expected_test_count <= 0) or (
        total_count < min_expected
    ):
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="failed",
            reason_code="incomplete_test_results",
        )

    # 3. 确定性测试执行结果判定（默认要求全部用例 100% 通过）
    case_flags: list[bool] = sb["case_passed_flags"]
    cases_consistent = (not case_flags) or (
        len(case_flags) == total_count and all(case_flags)
    )
    all_tests_passed = (
        sb["ok"] is True
        and sb["status"] == "ok"
        and total_passed == total_count
        and pub_passed == pub_total
        and hid_passed == hid_total
        and cases_consistent
    )

    # 4. 降级报告无法完成完整 AI 初审校验 -> failed（绝不误判为通过）
    if report.is_degraded:
        return _decision(
            det_passed=all_tests_passed,
            passed_gate=False,
            outcome="failed",
            reason_code="review_degraded",
        )

    if not all_tests_passed:
        rc: GateReasonCode = _SANDBOX_FAIL_REASON_MAP.get(sb["status"], "sandbox_tests_failed")
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="rejected",
            reason_code=rc,
        )

    # 5. 全部确定性测试通过且未降级 -> 校验 AI 建议分是否达到门槛
    if not ai_score_passed:
        return _decision(
            det_passed=True,
            passed_gate=False,
            outcome="rejected",
            reason_code="ai_score_below_threshold",
        )

    return _decision(
        det_passed=True,
        passed_gate=True,
        outcome="passed",
        reason_code="passed",
    )
