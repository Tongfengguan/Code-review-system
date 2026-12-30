"""确定性 AI 初审过审门控决策器（将模型建议分与确定性测试门槛彻底解耦）。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

from typing import Any

from review_engine.schemas import (
    DeterministicGateDecision,
    GateOutcome,
    GatePolicy,
    GateReasonCode,
    ReviewResultSchema,
    SandboxRunResult,
    StaticAnalysisResult,
    ToolEvidenceBundle,
)

__all__ = ["evaluate_ai_gate"]

_SANDBOX_FAIL_REASON_MAP: dict[str, GateReasonCode] = {
    "compile_error": "sandbox_compile_error",
    "timeout": "sandbox_timeout",
    "oom": "sandbox_oom",
    "runtime_error": "sandbox_runtime_error",
}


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
    if (
        total_count <= 0
        or (expected_test_count is not None and expected_test_count <= 0)
        or total_count < min_expected
    ):
        return _decision(
            det_passed=False,
            passed_gate=False,
            outcome="failed",
            reason_code="incomplete_test_results",
        )

    # 3. 确定性测试执行结果判定（默认要求全部用例 100% 通过）
    case_flags: list[bool] = sb["case_passed_flags"]
    cases_consistent = (not case_flags) or (len(case_flags) == total_count and all(case_flags))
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
