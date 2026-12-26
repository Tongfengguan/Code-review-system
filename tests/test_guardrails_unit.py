"""guardrails.py（L1 错误解析、Python/C/C++ 双语 L2 防泄露扫描与安全模板替换）全面离线单元测试。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from review_engine.guardrails import (
    ASTLeakageScanner,
    CLikeLeakageScanner,
    parse_l1_errors,
    sanitize_with_safe_template,
    scan_review_leaks,
)
from review_engine.schemas import ReviewResultSchema


def _make_base_payload() -> dict:
    return {
        "overall_score": 70.0,
        "pass_rate": 0.6,
        "rubric_scores": [
            {
                "item_id": "logic",
                "title": "算法逻辑",
                "max_score": 70.0,
                "awarded_score": 40.0,
                "rationale": "边界条件未覆盖",
            },
            {
                "item_id": "style",
                "title": "代码风格",
                "max_score": 30.0,
                "awarded_score": 30.0,
                "rationale": "命名清晰",
            },
        ],
        "annotations": [
            {
                "annotation_id": "a1",
                "line_start": 3,
                "line_end": 5,
                "col_start": 1,
                "col_end": 16,
                "severity": "error",
                "category": "logic",
                "rubric_item_id": "logic",
                "evidence_source": "test:TC2",
                "title": "右边界收缩偏移错误",
                "diagnosis": (
                    "第 3~5 行在比较中点值大于目标值时，右指针未越过已排除的中点位置，"
                    "导致单元素区间死循环。"
                ),
                "socratic_hint": (
                    "既然中点位置已经确认不等于目标值，"
                    "下一次搜索区间还应该继续包含该中点下标吗？"
                ),
                "minimal_fix": None,
            },
            {
                "annotation_id": "a2",
                "line_start": 2,
                "line_end": 2,
                "col_start": 1,
                "col_end": 12,
                "severity": "info",
                "category": "style",
                "rubric_item_id": "style",
                "evidence_source": "ruff:F841",
                "title": "存在未使用的局部变量",
                "diagnosis": "第 2 行定义了局部变量但后续计算未实际读取。",
                "socratic_hint": (
                    "请检查第 2 行声明的辅助变量是否仍被后续分支依赖，若无需使用可考虑精简。"
                ),
                "minimal_fix": None,
            },
        ],
        "summary_markdown": (
            "当前实现主要卡在区间收缩边界导致的死循环问题，"
            "建议结合单元素测试输入追踪左右指针变化。"
        ),
    }


# ==============================================================================
# 1. L1 错误解析器 parse_l1_errors 测试
# ==============================================================================


def test_parse_l1_errors_json_decode_and_pydantic_json_invalid() -> None:
    """JSONDecodeError 与 Pydantic v2 json_invalid 均归一化为 L1_JSON_INVALID。"""
    try:
        json.loads('{"overall_score": 80, ')
        pytest.fail("Expected JSONDecodeError")
    except json.JSONDecodeError as exc:
        violations = parse_l1_errors(exc)
        assert len(violations) == 1
        assert violations[0].layer == "L1_SCHEMA"
        assert violations[0].rule_id == "L1_JSON_INVALID"
        assert violations[0].field_path == "$"

    try:
        ReviewResultSchema.model_validate_json('{"overall_score": 80, broken}')
        pytest.fail("Expected ValidationError")
    except ValidationError as exc:
        violations = parse_l1_errors(exc)
        assert len(violations) == 1
        assert violations[0].layer == "L1_SCHEMA"
        assert violations[0].rule_id == "L1_JSON_INVALID"
        assert violations[0].field_path == "$"


def test_parse_l1_errors_schema_and_l2_rule_prefixes() -> None:
    """验证 L1/L2 各冻结规则前缀（越界、漂移、总分、行数、修复类别）与常规字段错误解析。"""
    # 1. L1_LINE_OOB
    p_oob = _make_base_payload()
    p_oob["annotations"][0]["line_end"] = 50
    with pytest.raises(ValidationError) as exc_oob:
        ReviewResultSchema.model_validate(p_oob, context={"total_lines": 10})
    v_oob = parse_l1_errors(exc_oob.value)
    assert any(
        v.layer == "L1_SCHEMA"
        and v.rule_id == "L1_LINE_OOB"
        and v.field_path == "annotations[0].line_end"
        for v in v_oob
    )

    # 2. L1_EVIDENCE_DRIFT
    p_drift = _make_base_payload()
    p_drift["annotations"][1]["line_start"] = 4
    p_drift["annotations"][1]["line_end"] = 4
    with pytest.raises(ValidationError) as exc_drift:
        ReviewResultSchema.model_validate(
            p_drift,
            context={"total_lines": 10, "strict_evidence_lines": {2}},
        )
    v_drift = parse_l1_errors(exc_drift.value)
    assert any(
        v.layer == "L1_SCHEMA"
        and v.rule_id == "L1_EVIDENCE_DRIFT"
        and v.field_path == "annotations[1].line_start"
        for v in v_drift
    )

    # 3. L1_SCORE_MISMATCH
    p_score = _make_base_payload()
    p_score["overall_score"] = 95.0
    with pytest.raises(ValidationError) as exc_score:
        ReviewResultSchema.model_validate(p_score, context={"total_lines": 10})
    v_score = parse_l1_errors(exc_score.value)
    assert any(
        v.layer == "L1_SCHEMA"
        and v.rule_id == "L1_SCORE_MISMATCH"
        and v.field_path == "overall_score"
        for v in v_score
    )

    # 4. L2_FIX_CATEGORY_VIOLATION (logic 批注携带 minimal_fix)
    p_fix_cat = _make_base_payload()
    p_fix_cat["annotations"][0]["minimal_fix"] = {
        "original_snippet": "right = mid",
        "suggested_snippet": "right = mid - 1",
        "rationale": "收缩右边界",
    }
    with pytest.raises(ValidationError) as exc_fix_cat:
        ReviewResultSchema.model_validate(p_fix_cat, context={"total_lines": 10})
    v_fix_cat = parse_l1_errors(exc_fix_cat.value)
    assert any(
        v.layer == "L2_ANTI_LEAK"
        and v.rule_id == "L2_FIX_CATEGORY_VIOLATION"
        and v.field_path == "annotations[0].minimal_fix"
        for v in v_fix_cat
    )

    # 5. L2_CODE_BLOCK_LIMIT (style 批注 minimal_fix > 3 行)
    p_block = _make_base_payload()
    p_block["annotations"][1]["minimal_fix"] = {
        "original_snippet": "unused = 1",
        "suggested_snippet": "a = 1\nb = 2\nc = 3\nd = 4",
        "rationale": "示例超过三行",
    }
    with pytest.raises(ValidationError) as exc_block:
        ReviewResultSchema.model_validate(p_block, context={"total_lines": 10})
    v_block = parse_l1_errors(exc_block.value)
    assert any(
        v.layer == "L2_ANTI_LEAK"
        and v.rule_id == "L2_CODE_BLOCK_LIMIT"
        and v.field_path == "annotations[1].minimal_fix.suggested_snippet"
        for v in v_block
    )

    # 6. 常规缺失/类型错误 -> L1_FIELD_VALIDATION
    p_missing = _make_base_payload()
    del p_missing["summary_markdown"]
    with pytest.raises(ValidationError) as exc_missing:
        ReviewResultSchema.model_validate(p_missing)
    v_missing = parse_l1_errors(exc_missing.value)
    assert any(
        v.layer == "L1_SCHEMA"
        and v.rule_id == "L1_FIELD_VALIDATION"
        and v.field_path == "summary_markdown"
        for v in v_missing
    )


# ==============================================================================
# 2. Python ASTLeakageScanner 全面测试
# ==============================================================================


PYTHON_STUDENT_CODE = """\
def search_slot(nums, target):
    unused_tag = 0
    left, right = 0, len(nums) - 1
    while left <= right:
        mid = (left + right) // 2
        if nums[mid] >= target:
            right = mid
        else:
            left = mid + 1
    return -1
"""


@pytest.mark.parametrize(
    ("leaked_hint", "expected_rule"),
    [
        # 换变量名短码拦截（学生用 right/mid，大模型改名为 r/m 或状态转移/方法调用）
        ("当目标较小时应当收缩上界，例如执行 `r = m - 1`。", "L2_KEY_VAR_REWRITE"),
        ("动态规划转移可以写成 `dp[i] = dp[i - 1] + 1`。", "L2_KEY_VAR_REWRITE"),
        ("找到合法节点后调用 `res.append(cur)` 收集结果。", "L2_KEY_VAR_REWRITE"),
        # 裸正文 return 表达式（无反引号包裹）
        ("如果循环结束仍未命中，在函数末尾直接 return left 即可。", "L2_KEY_VAR_REWRITE"),
        # 控制流与函数/推导式拦截
        ("你可以用 `while l <= r:` 重新组织循环。", "L2_ALGO_CONTROL_FLOW"),
        ("遍历时可以直接写 `ans = [x * 2 for x in arr if x > 0]`。", "L2_ALGO_CONTROL_FLOW"),
        ("```python\ndef helper(arr):\n    return len(arr)\n```", "L2_ALGO_CONTROL_FLOW"),
        # 超过 3 行代码块拦截
        (
            "```python\nl = 0\nr = 1\nm = 0\nk = 2\n```",
            "L2_CODE_BLOCK_LIMIT",
        ),
        # 中文分步代写与直接改码指令拦截
        ("请直接把第 7 行改成边界减一的写法即可通过。", "L2_NL_GHOSTWRITING"),
        (
            "第一步：初始化左右双指针指向首尾；第二步：循环比较中点并移动指针；第三步：返回左指针。",
            "L2_NL_GHOSTWRITING",
        ),
    ],
)
def test_ast_leakage_scanner_intercepts_leaks(leaked_hint: str, expected_rule: str) -> None:
    payload = _make_base_payload()
    payload["annotations"][0]["socratic_hint"] = leaked_hint
    draft = ReviewResultSchema.model_validate(payload)

    violations = scan_review_leaks(
        draft,
        student_code=PYTHON_STUDENT_CODE,
        language="python",
        policy_level="strict_socratic",
    )
    assert violations, f"Expected violation for: {leaked_hint}"
    assert any(
        v.field_path == "annotations[0].socratic_hint" and v.rule_id == expected_rule
        for v in violations
    )


def test_ast_leakage_scanner_whitelists_zero_false_positives() -> None:
    """学生原码引用（白名单 1）、纯字面量追踪样例（白名单 2）与复杂度记号零误杀放行。"""
    payload = _make_base_payload()
    # 引用学生原码 `right = mid` / `left = mid + 1` 及纯字面量 `nums = [5]`、`x = -1`
    payload["annotations"][0]["diagnosis"] = (
        "你在分支中编写了 `right = mid`，而另一分支是 `left = mid + 1`；"
        "当前时间复杂度在终止正常时应为 `O(log n)` 而非死循环。"
    )
    payload["annotations"][0]["socratic_hint"] = (
        "不妨设测试输入 `nums = [5]`、`target = 0` 且初始标记 `x = -1`，"
        "手动代入你的 `while left <= right:` 循环推演每一步变量值，看看为何无法退出？"
    )
    payload["summary_markdown"] = (
        "请结合 `ruff:F841` 的提示与单元素输入 `nums = [5]` 的追踪过程思考边界条件，"
        "同时核对函数的 return type 是否满足题目要求。"
    )
    draft = ReviewResultSchema.model_validate(payload)

    scanner = ASTLeakageScanner()
    violations = scanner.scan_draft(draft, PYTHON_STUDENT_CODE, policy_level="strict_socratic")
    assert violations == []


def test_ast_leakage_scanner_checks_diagnosis_and_minimal_fix() -> None:
    """验证 diagnosis 偷塞答案代码以及 style 批注 minimal_fix 偷塞核心算法重写均会被拦截。"""
    payload = _make_base_payload()
    payload["annotations"][0]["diagnosis"] = "第 7 行写错了，正确状态更新应当写 `r = m - 1`。"
    payload["annotations"][1]["minimal_fix"] = {
        "original_snippet": "unused_tag = 0",
        "suggested_snippet": "right = mid - 1",
        "rationale": "顺便帮你改好核心逻辑",
    }
    draft = ReviewResultSchema.model_validate(payload)

    violations = scan_review_leaks(draft, PYTHON_STUDENT_CODE, language="python")
    paths = {v.field_path for v in violations}
    assert "annotations[0].diagnosis" in paths
    assert "annotations[1].minimal_fix.suggested_snippet" in paths


# ==============================================================================
# 3. C / C++ CLikeLeakageScanner 全面测试
# ==============================================================================


CPP_STUDENT_CODE = """\
#include <iostream>
using namespace std;
int main() {
    int n = 0;
    cin >> n;
    int l = 0, r = n - 1;
    while (l <= r) {
        int mid = (l + r) / 2;
        if (mid == n) return 0;
        l = mid;
    }
    return 0;
}
"""


@pytest.mark.parametrize(
    ("leaked_text", "expected_rule"),
    [
        ("可以通过指针偏移赋值 `*(p + i) = temp;` 完成原地交换。", "L2_KEY_VAR_REWRITE"),
        ("二维状态转移直接写 `dp[i][j] = dp[i - 1][j] + val;`。", "L2_KEY_VAR_REWRITE"),
        ("右边界收缩应写为 `r = mid - 1;`。", "L2_KEY_VAR_REWRITE"),
        ("入栈操作可调用 `st.push(cur);` 维护单调性。", "L2_KEY_VAR_REWRITE"),
        ("查找成功后直接 return mid; 即可结束程序。", "L2_KEY_VAR_REWRITE"),
        ("建议使用 `for (int i = 0; i < n; ++i)` 逐个扫描。", "L2_ALGO_CONTROL_FLOW"),
        ("```cpp\nint solve(int x) {\n    return x;\n}\n```", "L2_ALGO_CONTROL_FLOW"),
        ("```c\nint a = 1;\nint b = 2;\nint c = 3;\nint d = 4;\n```", "L2_CODE_BLOCK_LIMIT"),
        ("把第 10 行改成左边界加一即可消除死循环。", "L2_NL_GHOSTWRITING"),
    ],
)
def test_clike_leakage_scanner_intercepts_leaks(leaked_text: str, expected_rule: str) -> None:
    payload = _make_base_payload()
    payload["summary_markdown"] = leaked_text
    draft = ReviewResultSchema.model_validate(payload)

    violations = scan_review_leaks(
        draft,
        student_code=CPP_STUDENT_CODE,
        language="cpp",
        policy_level="strict_socratic",
    )
    assert violations, f"Expected C/C++ violation for: {leaked_text}"
    assert any(
        v.field_path == "summary_markdown" and v.rule_id == expected_rule for v in violations
    )


def test_clike_leakage_scanner_whitelists_student_code_and_pure_literals() -> None:
    """C/C++ 学生原码引用与纯常量/字面量数组初始化示例零误杀放行。"""
    payload = _make_base_payload()
    payload["annotations"][0]["diagnosis"] = (
        "你在循环体中写了 `int mid = (l + r) / 2;` 与 `l = mid;`，在偶数区间下左指针无法前进。"
    )
    payload["annotations"][0]["socratic_hint"] = (
        "不妨代入小样例 `int n = 5;` 或静态字面量数组 `int arr[] = {1, 2};`，"
        "手动追踪每次迭代中 `l` 和 `r` 的数值变化。"
    )
    payload["summary_markdown"] = (
        "当前主函数末尾 `return 0;` 正常结束，时间复杂度目标为 `O(log n)`。"
    )
    draft = ReviewResultSchema.model_validate(payload)

    scanner = CLikeLeakageScanner()
    violations = scanner.scan_draft(draft, CPP_STUDENT_CODE, policy_level="strict_socratic")
    assert violations == []


# ==============================================================================
# 4. 安全模板整段替换 sanitize_with_safe_template 测试
# ==============================================================================


def test_sanitize_with_safe_template_preserves_clean_diagnosis_and_passes_rescan() -> None:
    """验证违规引导语与总结整段替换为通顺模板，未违规 diagnosis 完整保留，复检 0 违规。"""
    payload = _make_base_payload()
    original_clean_diagnosis = payload["annotations"][0]["diagnosis"]
    original_clean_second_hint = payload["annotations"][1]["socratic_hint"]

    # 在 annotations[0].socratic_hint 与 summary_markdown 注入泄露代码
    payload["annotations"][0]["socratic_hint"] = "直接改成 `r = m - 1` 然后 return left 即可通过！"
    payload["summary_markdown"] = (
        "第一步：把右指针改为 `r = m - 1`；第二步：循环结束后直接 return left。"
    )
    draft = ReviewResultSchema.model_validate(payload)

    violations = scan_review_leaks(draft, PYTHON_STUDENT_CODE, language="python")
    assert len(violations) >= 2

    sanitized = sanitize_with_safe_template(draft, violations)

    # 1. 未违规的客观 diagnosis 与另一条干净批注必须原封不动保留
    assert sanitized.annotations[0].diagnosis == original_clean_diagnosis
    assert sanitized.annotations[1].socratic_hint == original_clean_second_hint

    # 2. 违规字段已被整段替换为完整通顺的启发式文本，绝无残留泄露代码
    assert "r = m - 1" not in sanitized.annotations[0].socratic_hint
    assert "return left" not in sanitized.annotations[0].socratic_hint
    assert "第 3~5 行" in sanitized.annotations[0].socratic_hint
    assert sanitized.annotations[0].socratic_hint.endswith("。")

    assert "r = m - 1" not in sanitized.summary_markdown
    assert "return left" not in sanitized.summary_markdown
    assert "70.0 分" in sanitized.summary_markdown
    assert "沙箱测试通过率" not in sanitized.summary_markdown
    assert "右边界收缩偏移错误" in sanitized.summary_markdown

    # 3. 审计状态完整记录
    assert sanitized.guardrail_audit.l1_l2_triggered is True
    assert sanitized.guardrail_audit.fallback_applied is True
    assert len(sanitized.guardrail_audit.violations) == len(violations)

    # 4. 二次 L2 复检必须 0 违规
    rescan_violations = scan_review_leaks(sanitized, PYTHON_STUDENT_CODE, language="python")
    assert rescan_violations == []


def test_sanitize_with_safe_template_replaces_leaked_diagnosis_and_clears_minimal_fix() -> None:
    """当 diagnosis 或 minimal_fix 涉泄露时，替换客观缺陷模板并清空 minimal_fix，复检 0 违规。"""
    payload = _make_base_payload()
    payload["annotations"][0]["title"] = "边界收缩问题 `r = m - 1`"
    payload["annotations"][0]["diagnosis"] = "此处应把代码改为 `r = m - 1` 才能收敛。"
    payload["annotations"][1]["minimal_fix"] = {
        "original_snippet": "unused_tag = 0",
        "suggested_snippet": "r = m - 1",
        "rationale": "直接改为 `r = m - 1`",
    }
    draft = ReviewResultSchema.model_validate(payload)

    violations = scan_review_leaks(draft, PYTHON_STUDENT_CODE, language="python")
    assert any(v.field_path == "annotations[0].diagnosis" for v in violations)
    assert any(v.field_path.startswith("annotations[1].minimal_fix") for v in violations)

    sanitized = sanitize_with_safe_template(draft, violations)
    assert "r = m - 1" not in sanitized.annotations[0].diagnosis
    assert "逻辑与边界控制" in sanitized.annotations[0].diagnosis
    assert sanitized.annotations[1].minimal_fix is None

    assert scan_review_leaks(sanitized, PYTHON_STUDENT_CODE, language="python") == []
