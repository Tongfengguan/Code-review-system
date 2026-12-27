"""Phase 0 冻结契约与 L1/L2 护栏边界全面单元测试。

覆盖范围：
1. review_engine 纯净边界红线（零 fastapi / sqlalchemy / app 依赖）
2. StageEvent 7 类 SSE 事件与 UTC 时间戳
3. MinimalFixSnippet <= 3 行限制（L2_CODE_BLOCK_LIMIT）
4. CodeAnnotation 行号区间越界校验（L1_LINE_OOB）
5. CodeAnnotation 核心缺陷类别禁带修复代码校验（L2_FIX_CATEGORY_VIOLATION）
6. CodeAnnotation 静态/编译证据行号漂移校验及 ast:signature_mismatch 豁免（L1_EVIDENCE_DRIFT）
7. ReviewResultSchema 分项总分一致性校验及短路/降级豁免（L1_SCORE_MISMATCH）
8. 沙箱输入物理防作弊契约（StrippedCaseInput 拒绝 expected）与业务网关 REST DTO 边界校验
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas import (
    AssignmentCreateRequest,
    AssignmentLanguage,
    DryRunRequest,
    SubmissionStatus,
    SubmissionStreamRequest,
    TeacherDecision,
    TeacherReviewDecisionRequest,
    UserRole,
)
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    MAX_SOURCE_BYTES,
    CodeAnnotation,
    ContainerInputEnvelope,
    GuardrailAudit,
    GuardrailViolation,
    MinimalFixSnippet,
    PathTraversalError,
    ReviewResultSchema,
    StageEvent,
    StrippedCaseInput,
)


def _base_annotation_payload(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "annotation_id": "ann-1",
        "line_start": 4,
        "line_end": 5,
        "col_start": 1,
        "col_end": 20,
        "severity": "error",
        "category": "logic",
        "rubric_item_id": "rubric-func",
        "evidence_source": "test:TC2",
        "title": "二分查找边界漏判",
        "diagnosis": "当 left == right 时循环提前结束，导致单元素候选区间漏检。",
        "socratic_hint": "想一想：当左右指针重合时，该位置是否仍需纳入候选检查？",
        "minimal_fix": None,
    }
    data.update(overrides)
    return data


# ==============================================================================
# 1. 模块边界红线校验（review_engine 严禁依赖 fastapi / sqlalchemy / app）
# ==============================================================================


def test_review_engine_zero_web_or_orm_imports() -> None:
    engine_dir = Path(__file__).resolve().parent.parent / "backend" / "review_engine"
    forbidden_roots = {"fastapi", "sqlalchemy", "app"}

    py_files = list(engine_dir.rglob("*.py"))
    assert py_files, "review_engine 目录下未找到 Python 模块文件"

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    assert root_pkg not in forbidden_roots, (
                        f"{py_file.name} 违反模块边界红线，导入了 {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                root_pkg = node.module.split(".")[0]
                assert root_pkg not in forbidden_roots, (
                    f"{py_file.name} 违反模块边界红线，从 {node.module} 导入符号"
                )


# ==============================================================================
# 2. StageEvent 7 类事件校验
# ==============================================================================


@pytest.mark.parametrize(
    "event_type",
    [
        "stage_progress",
        "tool_result",
        "guardrail",
        "annotation",
        "summary_chunk",
        "done",
        "error",
    ],
)
def test_stage_event_accepts_all_seven_types(event_type: str) -> None:
    ev = StageEvent(event_type=event_type, step_name="pre_check", payload={"ok": True})  # type: ignore[arg-type]
    assert ev.event_type == event_type
    assert ev.timestamp.tzinfo is not None


def test_stage_event_rejects_unknown_event_type() -> None:
    with pytest.raises(ValidationError):
        StageEvent.model_validate({"event_type": "raw_llm_token", "step_name": "ai_review"})


# ==============================================================================
# 3. MinimalFixSnippet 行数上限校验 (L2_CODE_BLOCK_LIMIT <= 3 行)
# ==============================================================================


@pytest.mark.parametrize(
    "snippet",
    [
        "x = 1",
        "a = 1\nb = 2",
        "a = 1\nb = 2\nc = 3\n",
    ],
)
def test_minimal_fix_snippet_allows_up_to_three_lines(snippet: str) -> None:
    fix = MinimalFixSnippet(
        original_snippet="x=1",
        suggested_snippet=snippet,
        rationale="按 PEP 8 规范补充运算符两侧空格。",
    )
    assert fix.suggested_snippet == snippet


def test_minimal_fix_snippet_rejects_more_than_three_lines() -> None:
    four_lines = "line1 = 1\nline2 = 2\nline3 = 3\nline4 = 4"
    with pytest.raises(ValidationError) as exc_info:
        MinimalFixSnippet(
            original_snippet="old = 0",
            suggested_snippet=four_lines,
            rationale="不应允许超过三行的修复代码。",
        )
    assert "L2_CODE_BLOCK_LIMIT" in str(exc_info.value)


# ==============================================================================
# 4. CodeAnnotation 行号越界校验 (L1_LINE_OOB)
# ==============================================================================


def test_code_annotation_valid_line_bounds() -> None:
    ann = CodeAnnotation.model_validate(
        _base_annotation_payload(line_start=1, line_end=10),
        context={"total_lines": 10},
    )
    assert ann.line_start == 1
    assert ann.line_end == 10


@pytest.mark.parametrize(
    ("line_start", "line_end", "total_lines"),
    [
        (0, 2, 10),     # line_start < 1
        (-3, 1, 10),    # 负行号
        (6, 5, 10),     # line_end < line_start
        (8, 12, 10),    # line_end > total_lines
        (11, 11, 10),   # 整段越过 total_lines
    ],
)
def test_code_annotation_rejects_out_of_bounds_lines(
    line_start: int,
    line_end: int,
    total_lines: int,
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        CodeAnnotation.model_validate(
            _base_annotation_payload(line_start=line_start, line_end=line_end),
            context={"total_lines": total_lines},
        )
    assert "L1_LINE_OOB" in str(exc_info.value)


# ==============================================================================
# 5. CodeAnnotation 核心缺陷禁带 minimal_fix 校验 (L2_FIX_CATEGORY_VIOLATION)
# ==============================================================================


@pytest.mark.parametrize("forbidden_category", ["logic", "runtime", "complexity"])
def test_code_annotation_forbids_minimal_fix_on_core_categories(forbidden_category: str) -> None:
    fix_payload = {
        "original_snippet": "while left < right:",
        "suggested_snippet": "while left <= right:",
        "rationale": "闭合单元素区间",
    }
    with pytest.raises(ValidationError) as exc_info:
        CodeAnnotation.model_validate(
            _base_annotation_payload(category=forbidden_category, minimal_fix=fix_payload),
            context={"total_lines": 20},
        )
    assert "L2_FIX_CATEGORY_VIOLATION" in str(exc_info.value)


@pytest.mark.parametrize("allowed_category", ["style", "security", "rubric"])
def test_code_annotation_allows_minimal_fix_on_non_core_categories(allowed_category: str) -> None:
    fix_payload = {
        "original_snippet": "x=1",
        "suggested_snippet": "x = 1",
        "rationale": "运算符两侧保留单个空格",
    }
    ann = CodeAnnotation.model_validate(
        _base_annotation_payload(category=allowed_category, minimal_fix=fix_payload),
        context={"total_lines": 20},
    )
    assert ann.minimal_fix is not None
    assert ann.category == allowed_category


# ==============================================================================
# 6. CodeAnnotation 静态证据锚定与 ast:signature_mismatch 豁免 (L1_EVIDENCE_DRIFT)
# ==============================================================================


@pytest.mark.parametrize(
    "static_source",
    ["ruff:F821", "ast:complexity", "gcc:compile_error", "g++:Wsign-compare"],
)
def test_code_annotation_rejects_drifted_static_evidence_line(static_source: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        CodeAnnotation.model_validate(
            _base_annotation_payload(
                line_start=7,
                line_end=7,
                evidence_source=static_source,
            ),
            context={"total_lines": 20, "strict_evidence_lines": {3, 12}},
        )
    assert "L1_EVIDENCE_DRIFT" in str(exc_info.value)


@pytest.mark.parametrize(
    "static_source",
    ["ruff:F821", "ast:complexity", "gcc:Wunused-variable", "g++:Wsign-compare"],
)
def test_code_annotation_accepts_anchored_static_evidence_line(static_source: str) -> None:
    ann = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=12,
            line_end=13,
            evidence_source=static_source,
        ),
        context={"total_lines": 20, "strict_evidence_lines": [3, 12]},
    )
    assert ann.line_start == 12


def test_code_annotation_exempts_ast_signature_mismatch_from_evidence_drift() -> None:
    # ast:signature_mismatch 允许锚定首行或函数定义行，不受 strict_evidence_lines 漂移拦截
    ann = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=1,
            line_end=1,
            evidence_source="ast:signature_mismatch",
        ),
        context={"total_lines": 20, "strict_evidence_lines": {8, 15}},
    )
    assert ann.evidence_source == "ast:signature_mismatch"
    assert ann.line_start == 1


def test_code_annotation_allows_sandbox_test_evidence_on_any_valid_line() -> None:
    ann = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=9,
            line_end=10,
            evidence_source="test:TC_HIDDEN_1",
        ),
        context={"total_lines": 20, "strict_evidence_lines": {2, 14}},
    )
    assert ann.line_start == 9


@pytest.mark.parametrize(
    "static_source",
    ["ruff:F821", "ast:complexity", "gcc:compile_error", "g++:Wsign-compare"],
)
@pytest.mark.parametrize("empty_lines", [set(), []])
def test_issue05_empty_strict_evidence_lines_still_rejects_static_sources(
    static_source: str,
    empty_lines: set[int] | list[int],
) -> None:
    """ISSUE-05：ctx 显式传入空 strict_evidence_lines 时严禁跳过静态证据漂移校验。"""
    with pytest.raises(ValidationError) as exc_info:
        CodeAnnotation.model_validate(
            _base_annotation_payload(
                line_start=3,
                line_end=3,
                evidence_source=static_source,
            ),
            context={"total_lines": 20, "strict_evidence_lines": empty_lines},
        )
    assert "L1_EVIDENCE_DRIFT" in str(exc_info.value)


def test_issue05_empty_strict_evidence_lines_allows_non_static_and_signature_mismatch() -> None:
    ann_sig = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=1,
            line_end=1,
            evidence_source="ast:signature_mismatch",
        ),
        context={"total_lines": 20, "strict_evidence_lines": set()},
    )
    assert ann_sig.evidence_source == "ast:signature_mismatch"

    ann_logic = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=5,
            line_end=6,
            evidence_source="logic_analysis",
        ),
        context={"total_lines": 20, "strict_evidence_lines": set()},
    )
    assert ann_logic.evidence_source == "logic_analysis"

    # 未在 context 中提供 strict_evidence_lines 时保持向后兼容不拦截
    ann_no_ctx = CodeAnnotation.model_validate(
        _base_annotation_payload(
            line_start=4,
            line_end=4,
            evidence_source="ruff:F821",
        ),
        context={"total_lines": 20},
    )
    assert ann_no_ctx.evidence_source == "ruff:F821"


# ==============================================================================
# 7. ReviewResultSchema 分项总分一致性校验 (L1_SCORE_MISMATCH)
# ==============================================================================


def test_review_result_accepts_consistent_scores_within_tolerance() -> None:
    res = ReviewResultSchema.model_validate(
        {
            "overall_score": 82.0,
            "pass_rate": 0.8,
            "rubric_scores": [
                {"item_id": "r1", "title": "功能正确性", "max_score": 50, "awarded_score": 40.0},
                {"item_id": "r2", "title": "边界健壮性", "max_score": 25, "awarded_score": 20.4},
                {"item_id": "r3", "title": "代码规范", "max_score": 25, "awarded_score": 22.0},
            ],
            "annotations": [_base_annotation_payload(line_start=3, line_end=4)],
            "summary_markdown": "整体思路清晰，请补充单元素边界条件。",
        },
        context={"total_lines": 15, "strict_evidence_lines": {3}},
    )
    assert res.overall_score == 82.0
    assert res.rubric_scores[0].get("awarded_score") == 40.0


def test_review_result_rejects_mismatched_rubric_sum() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 85.0,
                "pass_rate": 0.8,
                "rubric_scores": [
                    {"item_id": "r1", "awarded_score": 40.0},
                    {"item_id": "r2", "awarded_score": 20.0},
                    {"item_id": "r3", "awarded_score": 15.0},
                ],
                "annotations": [],
                "summary_markdown": "总分与分项累加不一致（75.0 vs 85.0）。",
            }
        )
    assert "L1_SCORE_MISMATCH" in str(exc_info.value)


@pytest.mark.parametrize("bypass_flag", ["short_circuited", "is_degraded"])
def test_review_result_bypasses_score_mismatch_when_short_circuited_or_degraded(
    bypass_flag: str,
) -> None:
    payload: dict[str, Any] = {
        "overall_score": 0.0,
        "pass_rate": 0.0,
        "rubric_scores": [{"item_id": "r1", "awarded_score": 10.0}],
        "annotations": [],
        "summary_markdown": "触发短路或确定性降级报告。",
        bypass_flag: True,
    }
    res = ReviewResultSchema.model_validate(payload)
    assert getattr(res, bypass_flag) is True


def test_review_result_propagates_validation_context_to_nested_annotations() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 50.0,
                "pass_rate": 0.5,
                "rubric_scores": [{"item_id": "r1", "awarded_score": 50.0}],
                "annotations": [_base_annotation_payload(line_start=25, line_end=26)],
                "summary_markdown": "测试嵌套上下文透传越界拦截。",
            },
            context={"total_lines": 12},
        )
    assert "L1_LINE_OOB" in str(exc_info.value)


def test_issue05_rubric_item_and_total_score_upper_bound_validation() -> None:
    """ISSUE-05：覆盖 Rubric 单项上限、上下文题目配置上限与总分上限校验及 L1 错误解析。"""
    from review_engine.guardrails import parse_l1_errors

    # 1) 单项 awarded_score > item.max_score（无 context 也必须拦截）
    with pytest.raises(ValidationError) as exc_item_self:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 45.0,
                "pass_rate": 0.5,
                "rubric_scores": [
                    {"item_id": "r1", "title": "功能", "max_score": 40.0, "awarded_score": 45.0}
                ],
                "annotations": [],
                "summary_markdown": "单项超上限测试",
            }
        )
    assert "L1_SCORE_OOB" in str(exc_item_self.value)
    v_self = parse_l1_errors(exc_item_self.value)
    assert any(
        v.layer == "L1_SCHEMA"
        and v.rule_id == "L1_SCORE_OOB"
        and v.field_path == "rubric_scores[0].awarded_score"
        for v in v_self
    )

    # 2) 模型省略 item.max_score 或虚报 item.max_score，仍受 context.rubric_max_scores 硬上限拦截
    with pytest.raises(ValidationError) as exc_item_ctx_omit:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 70.0,
                "pass_rate": 0.8,
                "rubric_scores": [
                    {"item_id": "r1", "awarded_score": 50.0},
                    {"item_id": "r2", "awarded_score": 20.0},
                ],
                "annotations": [],
                "summary_markdown": "省略单项满分但超出配置上限",
            },
            context={"max_score": 100.0, "rubric_max_scores": {"r1": 40.0, "r2": 60.0}},
        )
    assert "L1_SCORE_OOB" in str(exc_item_ctx_omit.value)

    with pytest.raises(ValidationError) as exc_item_ctx_inflate:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 55.0,
                "pass_rate": 0.8,
                "rubric_scores": [
                    {"item_id": "r1", "max_score": 80.0, "awarded_score": 55.0},
                ],
                "annotations": [],
                "summary_markdown": "模型虚报单项满分上限",
            },
            context={"max_score": 100.0, "rubric_max_scores": {"r1": 40.0}},
        )
    assert "L1_SCORE_OOB" in str(exc_item_ctx_inflate.value)

    # 3) 总分超过 context.max_score（即使无 rubric_scores）
    with pytest.raises(ValidationError) as exc_total_ctx:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 65.0,
                "pass_rate": 1.0,
                "rubric_scores": [],
                "annotations": [],
                "summary_markdown": "总分超出题目满分",
            },
            context={"max_score": 60.0},
        )
    assert "L1_SCORE_OOB" in str(exc_total_ctx.value)
    v_total = parse_l1_errors(exc_total_ctx.value)
    assert any(
        v.layer == "L1_SCHEMA" and v.rule_id == "L1_SCORE_OOB" and v.field_path == "overall_score"
        for v in v_total
    )

    # 4) 分项满分为 30+20=50，模型在 0.5 容差内把总分抬高至 50.4 -> 仍被总分上限拦截
    with pytest.raises(ValidationError) as exc_total_overshoot:
        ReviewResultSchema.model_validate(
            {
                "overall_score": 50.4,
                "pass_rate": 1.0,
                "rubric_scores": [
                    {"item_id": "r1", "max_score": 30.0, "awarded_score": 30.0},
                    {"item_id": "r2", "max_score": 20.0, "awarded_score": 20.0},
                ],
                "annotations": [],
                "summary_markdown": "总分越过评分维度满分总和",
            }
        )
    assert "L1_SCORE_OOB" in str(exc_total_overshoot.value)

    # 5) 恰好等于各项与总分上限时合法放行
    ok_res = ReviewResultSchema.model_validate(
        {
            "overall_score": 60.0,
            "pass_rate": 1.0,
            "rubric_scores": [
                {"item_id": "r1", "max_score": 40.0, "awarded_score": 40.0},
                {"item_id": "r2", "max_score": 20.0, "awarded_score": 20.0},
            ],
            "annotations": [],
            "summary_markdown": "满分边界合规通过",
        },
        context={"max_score": 60.0, "rubric_max_scores": {"r1": 40.0, "r2": 20.0}},
    )
    assert ok_res.overall_score == 60.0


def test_guardrail_audit_structure() -> None:
    audit = GuardrailAudit(
        l1_l2_triggered=True,
        retried_once=True,
        fallback_applied=True,
        violations=[
            GuardrailViolation(
                layer="L2_ANTI_LEAK",
                rule_id="L2_KEY_VAR_REWRITE",
                field_path="annotations[0].socratic_hint",
                matched_excerpt="right = mid - 1",
                reason="检测到运算赋值改写",
            )
        ],
    )
    assert len(audit.violations) == 1
    assert HIDDEN_CASE_REDACTED == "[HIDDEN_CASE_REDACTED]"


# ==============================================================================
# 8. 沙箱防作弊契约与业务网关 REST DTO 边界校验
# ==============================================================================


def test_sandbox_container_input_forbids_expected_field() -> None:
    with pytest.raises(ValidationError):
        StrippedCaseInput.model_validate(
            {"case_id": "TC1", "input": [1, 2], "expected": 3}
        )

    envelope = ContainerInputEnvelope(
        language="python",
        entry_name="locate_valid_slot",
        inputs=[StrippedCaseInput(case_id="TC1", input=[[1, 3, 5], [[2, 4]], 3])],
    )
    dumped = envelope.model_dump()
    assert "expected" not in str(dumped)


@pytest.mark.parametrize("malicious_name", ["../../.env", "sub/solution.py", "sub\\main.c", ".."])
def test_submission_requests_block_path_traversal_filenames(malicious_name: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        DryRunRequest(filename=malicious_name, source_code="def f():\n    return 1\n")
    assert "ERR_PATH_TRAVERSAL" in str(exc_info.value)

    with pytest.raises(PathTraversalError):
        raise PathTraversalError("目录越界")


def test_submission_stream_request_enforces_64kb_limit() -> None:
    oversized = "x = 1\n" * ((MAX_SOURCE_BYTES // 6) + 10)
    with pytest.raises(ValidationError):
        SubmissionStreamRequest(filename="solution.py", source_code=oversized)


def test_assignment_create_request_validates_language_and_rubric() -> None:
    future_deadline = datetime.now(UTC) + timedelta(days=7)

    # Python 模式缺失 entry_signature 必须报错
    with pytest.raises(ValidationError):
        AssignmentCreateRequest(
            title="二分定位",
            description_md="题面说明",
            language=AssignmentLanguage.PYTHON,
            starter_code="def locate_valid_slot(slots, forbidden, target):\n    pass\n",
            entry_signature=None,
            rubric_config=[{"item_id": "r1", "title": "正确性", "max_score": 100}],  # type: ignore[list-item]
            test_cases_config=[
                {"case_id": "c1", "is_public": True, "input": [[1], [], 1], "expected": 1}  # type: ignore[list-item]
            ],
            ai_pass_threshold=60,
            max_score=100,
            deadline=future_deadline,
        )

    # C++ 模式自动将 entry_signature 归一化为空字典 {}
    cpp_req = AssignmentCreateRequest(
        title="括号匹配",
        description_md="stdin/stdout 模式",
        language=AssignmentLanguage.CPP,
        starter_code="#include <iostream>\nint main() { return 0; }\n",
        entry_signature=None,
        rubric_config=[
            {"item_id": "r1", "title": "功能", "max_score": 60},  # type: ignore[list-item]
            {"item_id": "r2", "title": "规范", "max_score": 40},  # type: ignore[list-item]
        ],
        test_cases_config=[
            {"case_id": "c1", "is_public": True, "input": "<>", "expected": "YES"},  # type: ignore[list-item]
            {"case_id": "c2", "is_public": False, "input": "><", "expected": "NO"},  # type: ignore[list-item]
        ],
        ai_pass_threshold=65,
        max_score=100,
        deadline=future_deadline,
    )
    assert cpp_req.entry_signature == {}


def test_teacher_review_decision_request_rules() -> None:
    assert UserRole.STUDENT.value == "student"
    assert len(list(SubmissionStatus)) == 7

    # correct 缺少 final_score 报错
    with pytest.raises(ValidationError):
        TeacherReviewDecisionRequest(decision=TeacherDecision.CORRECT, final_score=None)

    # returned 缺少退回原因报错
    with pytest.raises(ValidationError):
        TeacherReviewDecisionRequest(
            decision=TeacherDecision.RETURNED,
            final_score=80,
            teacher_comment="   ",
        )

    # returned 填写原因后自动清空 final_score 为 None
    ret_req = TeacherReviewDecisionRequest(
        decision=TeacherDecision.RETURNED,
        final_score=75,
        teacher_comment="请补充大网格记忆化剪枝后重交。",
    )
    assert ret_req.final_score is None
