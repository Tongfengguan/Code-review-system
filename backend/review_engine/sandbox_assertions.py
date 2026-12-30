"""宿主机外置等价性断言、隐藏用例报错脱敏与标准化沙箱结果构造器（sandbox_assertions.py）。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

from review_engine.redaction import normalize_newlines as _normalize_newlines
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    CaseExecutionResult,
    ProgrammingLanguage,
    SandboxRunResult,
    SandboxStatus,
    SandboxTestCaseSpec,
)

MAX_OUTPUT_CHARS = 65536
OOM_ERROR_MSG = (
    "触发 256MB 内存硬限额（OOM/SIGKILL 137），请排查超大规模内存分配或无限递归"
)

__all__ = [
    "MAX_OUTPUT_CHARS",
    "OOM_ERROR_MSG",
    "build_aborted_result",
    "build_case_execution_result",
    "normalize_clike_output",
    "outputs_equal",
    "python_values_equal",
    "redact_hidden_error",
]


def normalize_clike_output(text: Any) -> str:
    """规范化 C/C++ 标准输出：统一 LF、去除首尾多余空行并逐行 rstrip()。"""
    raw = _normalize_newlines(text if isinstance(text, str) else str(text))
    lines = [ln.rstrip() for ln in raw.splitlines()]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def python_values_equal(actual: Any, expected: Any, depth: int = 0) -> bool:
    """Python 返回值递归严格等价断言：严格隔离 bool 与 int（防 True == 1 误判），支持浮点近似。"""
    if depth > 64:
        return False

    if (type(actual) is bool) or (type(expected) is bool):
        return (type(actual) is bool) and (type(expected) is bool) and (actual is expected)

    if actual is None or expected is None:
        return actual is None and expected is None

    if type(actual) is int and type(expected) is int:
        return actual == expected

    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        fa, fb = float(actual), float(expected)
        if not (math.isfinite(fa) and math.isfinite(fb)):
            return False
        return math.isclose(fa, fb, rel_tol=1e-6, abs_tol=1e-9)

    if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
        if len(actual) != len(expected):
            return False
        return all(
            python_values_equal(a, b, depth + 1) for a, b in zip(actual, expected, strict=True)
        )

    if isinstance(actual, dict) and isinstance(expected, dict):
        if len(actual) != len(expected):
            return False
        norm_expected = {str(k): v for k, v in expected.items()}
        if set(actual.keys()) != set(norm_expected.keys()):
            return False
        return all(python_values_equal(actual[k], norm_expected[k], depth + 1) for k in actual)

    if type(actual) is str and type(expected) is str:
        return _normalize_newlines(actual) == _normalize_newlines(expected)

    return (type(actual) is type(expected)) and (actual == expected)


def outputs_equal(actual: Any, expected: Any, language: ProgrammingLanguage = "python") -> bool:
    """宿主机外置等价性断言分发入口。"""
    if language in ("c", "cpp"):
        if actual is None:
            return False
        return normalize_clike_output(actual) == normalize_clike_output(expected)
    return python_values_equal(actual, expected)


def _collect_sensitive_tokens(value: Any, out: set[str]) -> None:
    """提取隐藏用例输入/期望中的敏感字面量，防止异常消息回显隐藏数据。"""
    if value is None or type(value) is bool:
        return
    if isinstance(value, (int, float)):
        token = str(value)
        if len(token) >= 2:
            out.add(token)
        return
    if isinstance(value, str):
        stripped = value.strip()
        if len(stripped) >= 2:
            out.add(stripped)
        for line in stripped.splitlines():
            part = line.strip()
            if len(part) >= 2:
                out.add(part)
        return
    if isinstance(value, (list, tuple, set)):
        if value:
            dumped = json.dumps(list(value), ensure_ascii=False)
            if len(dumped) >= 3:
                out.add(dumped)
            out.add(repr(value))
        for item in value:
            _collect_sensitive_tokens(item, out)
        return
    if isinstance(value, dict):
        if value:
            out.add(json.dumps(value, ensure_ascii=False))
            out.add(repr(value))
        for v in value.values():
            _collect_sensitive_tokens(v, out)


def redact_hidden_error(error_msg: str | None, case: SandboxTestCaseSpec) -> str | None:
    """脱敏隐藏用例报错文本，避免学生通过 raise Exception(str(inp)) 套取隐藏测试输入。"""
    if not error_msg:
        return None
    tokens: set[str] = set()
    _collect_sensitive_tokens(case.input, tokens)
    _collect_sensitive_tokens(case.expected, tokens)

    sanitized = error_msg
    for tok in sorted(tokens, key=len, reverse=True):
        if tok in sanitized:
            sanitized = sanitized.replace(tok, HIDDEN_CASE_REDACTED)
    return sanitized


def build_aborted_result(
    *,
    active_cases: Sequence[SandboxTestCaseSpec],
    status: SandboxStatus,
    exit_code: int,
    duration_ms: int,
    stderr_msg: str,
    stdout_msg: str = "",
) -> SandboxRunResult:
    """构造超时、OOM 或编译失败时的标准化脱敏 SandboxRunResult。"""
    pub_total = sum(1 for c in active_cases if c.is_public)
    hid_total = len(active_cases) - pub_total
    case_results = [
        CaseExecutionResult(
            case_id=c.case_id,
            is_public=c.is_public,
            passed=False,
            input=c.input if c.is_public else HIDDEN_CASE_REDACTED,
            expected=c.expected if c.is_public else HIDDEN_CASE_REDACTED,
            actual=None if c.is_public else HIDDEN_CASE_REDACTED,
            error=stderr_msg[:500] if c.is_public else redact_hidden_error(stderr_msg[:500], c),
            error_line=None,
        )
        for c in active_cases
    ]
    return SandboxRunResult(
        ok=False,
        status=status,
        exit_code=exit_code,
        duration_ms=duration_ms,
        passed_count=0,
        total_count=len(active_cases),
        pass_rate=0.0,
        public_passed=0,
        public_total=pub_total,
        hidden_passed=0,
        hidden_total=hid_total,
        stdout=stdout_msg[:MAX_OUTPUT_CHARS],
        stderr=stderr_msg[:MAX_OUTPUT_CHARS],
        case_results=case_results,
    )


def build_case_execution_result(
    *,
    case: SandboxTestCaseSpec,
    passed: bool,
    actual_val: Any,
    err_msg: str | None,
    err_line: int | None,
    language: ProgrammingLanguage,
) -> CaseExecutionResult:
    """按公私可见性构造单条用例执行结果（隐藏用例强制三重脱敏）。"""
    if case.is_public:
        display_actual = (
            normalize_clike_output(actual_val)
            if (language in ("c", "cpp") and actual_val is not None)
            else actual_val
        )
        return CaseExecutionResult(
            case_id=case.case_id,
            is_public=True,
            passed=passed,
            input=case.input,
            expected=case.expected,
            actual=display_actual if err_msg is None else None,
            error=err_msg,
            error_line=err_line,
        )
    return CaseExecutionResult(
        case_id=case.case_id,
        is_public=False,
        passed=passed,
        input=HIDDEN_CASE_REDACTED,
        expected=HIDDEN_CASE_REDACTED,
        actual=HIDDEN_CASE_REDACTED,
        error=redact_hidden_error(err_msg, case),
        error_line=err_line,
    )
