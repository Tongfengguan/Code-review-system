"""纯内部脱敏、隐藏用例投影与跨模块轻量工具（零 Web / ORM 依赖）。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    CaseExecutionResult,
    GuardrailViolation,
    HiddenTestCoarseStatus,
    PublicCaseExecutionResult,
    SandboxRunResult,
    SandboxTestCaseSpec,
    StudentSandboxSummary,
    build_student_sandbox_summary,
    compute_hidden_test_status,
)


def normalize_newlines(text: str) -> str:
    """将 Windows CRLF / CR 换行符统一归一化为 LF (\\n)。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def dedupe_violations(
    *groups: Sequence[GuardrailViolation],
) -> list[GuardrailViolation]:
    """合并多组护栏违规记录并按关键属性去重，保留原始顺序。"""
    merged: list[GuardrailViolation] = []
    seen: set[tuple[str, str, str, str]] = set()
    for group in groups:
        for v in group:
            key = (v.layer, v.rule_id, v.field_path, v.matched_excerpt)
            if key not in seen:
                seen.add(key)
                merged.append(v)
    return merged


def collect_hidden_case_tokens(
    test_cases: Sequence[SandboxTestCaseSpec | dict[str, Any]] | None,
) -> tuple[set[str], list[str], list[str]]:
    """提取隐藏用例 ID 集合与按长度降序排列的 ID / 名称列表，用于安全清洗。"""
    hidden_id_set: set[str] = set()
    hidden_names: list[str] = []
    for tc in test_cases or ():
        if isinstance(tc, SandboxTestCaseSpec):
            is_pub = tc.is_public
            raw_cid, raw_name = tc.case_id, tc.name
        elif isinstance(tc, dict):
            is_pub = bool(tc.get("is_public", True))
            raw_cid, raw_name = tc.get("case_id"), tc.get("name")
        else:
            continue
        if is_pub:
            continue
        cid = str(raw_cid or "").strip()
        if cid:
            hidden_id_set.add(cid)
        cname = str(raw_name or "").strip()
        if cname and len(cname) >= 2:
            hidden_names.append(cname)

    hidden_ids_sorted = sorted(hidden_id_set, key=len, reverse=True)
    hidden_names_sorted = sorted(set(hidden_names), key=len, reverse=True)
    return hidden_id_set, hidden_ids_sorted, hidden_names_sorted


def _compile_token_pattern(token: str) -> re.Pattern[str]:
    """构造边界感知且大小写不敏感的替换正则，避免短 ID（如 '1'）误替换 '100'/'O(1)'。"""
    escaped = re.escape(token)
    if re.fullmatch(r"[A-Za-z0-9_]+", token):
        return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def scrub_hidden_text(
    text: str,
    hidden_ids: Sequence[str],
    hidden_names: Sequence[str],
) -> str:
    """清除文本中可能混入的隐藏用例 case_id 或名称（边界感知 + 大小写不敏感）。"""
    if not text or (not hidden_ids and not hidden_names):
        return text
    cleaned = text
    for cid in hidden_ids:
        cleaned = re.sub(
            rf"(?<![A-Za-z0-9_])sandbox:{re.escape(cid)}(?![A-Za-z0-9_])",
            "sandbox:hidden_boundary",
            cleaned,
            flags=re.IGNORECASE,
        )
        # 仅当 case_id 长度 >= 2 或含非纯数字特征时执行全局独立标识符替换，避免单数字破坏正常数字
        if len(cid) >= 2 or not cid.isdigit():
            cleaned = _compile_token_pattern(cid).sub("隐藏边界用例", cleaned)
    for cname in hidden_names:
        cleaned = _compile_token_pattern(cname).sub("隐藏边界用例", cleaned)
    return cleaned


def scrub_annotation_dict(
    ann: dict[str, Any],
    hidden_ids: Sequence[str],
    hidden_names: Sequence[str],
) -> dict[str, Any]:
    """对单条批注字典执行学生端隐藏标识清洗。"""
    cleaned = dict(ann)
    for field_name in ("evidence_source", "title", "diagnosis", "socratic_hint"):
        if isinstance(cleaned.get(field_name), str):
            cleaned[field_name] = scrub_hidden_text(cleaned[field_name], hidden_ids, hidden_names)
    return cleaned


def scrub_violation_dicts(
    violations: list[Any],
    hidden_ids: Sequence[str],
    hidden_names: Sequence[str],
) -> list[Any]:
    """剥离违规列表中的 matched_excerpt 并清洗 reason 中的隐藏用例标识。"""
    return [
        {
            **v,
            "matched_excerpt": "",
            "reason": scrub_hidden_text(str(v.get("reason", "")), hidden_ids, hidden_names),
        }
        if isinstance(v, dict)
        else v
        for v in violations
    ]


def project_student_sandbox_summary(
    raw_tests: Any,
    test_cases: Sequence[SandboxTestCaseSpec | dict[str, Any]] | None,
    *,
    public_passed_override: int | None = None,
    public_total_override: int | None = None,
    hidden_status_override: HiddenTestCoarseStatus | None = None,
) -> StudentSandboxSummary | None:
    """将 tests 载荷强制投影为 StudentSandboxSummary（物理剥离隐藏用例明细与精确计数）。"""
    if raw_tests is None:
        return None
    if isinstance(raw_tests, SandboxRunResult):
        return build_student_sandbox_summary(raw_tests)
    if isinstance(raw_tests, StudentSandboxSummary):
        return raw_tests
    if not isinstance(raw_tests, dict):
        return None

    hidden_id_set, _, _ = collect_hidden_case_tokens(test_cases)
    raw_cases = raw_tests.get("public_case_results")
    if raw_cases is None:
        raw_cases = raw_tests.get("case_results")

    public_case_results: list[PublicCaseExecutionResult] = []
    if isinstance(raw_cases, list):
        for cr in raw_cases:
            if not isinstance(cr, dict):
                continue
            cid = str(cr.get("case_id", ""))
            if not (bool(cr.get("is_public", True)) and cid not in hidden_id_set):
                continue
            public_case_results.append(
                PublicCaseExecutionResult(
                    case_id=cid,
                    is_public=True,
                    passed=bool(cr.get("passed", False)),
                    input=cr.get("input"),
                    expected=cr.get("expected"),
                    actual=cr.get("actual"),
                    error=cr.get("error"),
                    error_line=cr.get("error_line"),
                )
            )

    if hidden_status_override is not None:
        hidden_status = hidden_status_override
    else:
        raw_hidden_status = raw_tests.get("hidden_test_status")
        if raw_hidden_status in ("not_configured", "not_evaluated", "all_passed", "not_all_passed"):
            hidden_status = raw_hidden_status
        else:
            hid_passed = int(raw_tests.get("hidden_passed", 0) or 0)
            hid_total = int(raw_tests.get("hidden_total", len(hidden_id_set)) or 0)
            raw_st = str(raw_tests.get("status", "runtime_error"))
            was_evaluated = raw_st not in ("infra_error", "compile_error")
            hidden_status = compute_hidden_test_status(
                hid_passed, hid_total, evaluated=was_evaluated
            )

    pub_passed = (
        public_passed_override
        if public_passed_override is not None
        else int(
            raw_tests.get("public_passed", sum(1 for c in public_case_results if c.passed)) or 0
        )
    )
    pub_total = (
        public_total_override
        if public_total_override is not None
        else int(raw_tests.get("public_total", len(public_case_results)) or 0)
    )

    return StudentSandboxSummary(
        ok=bool(raw_tests.get("ok", False)),
        status=raw_tests.get("status", "runtime_error"),
        duration_ms=max(0, int(raw_tests.get("duration_ms", 0) or 0)),
        public_passed=max(0, int(pub_passed)),
        public_total=max(0, int(pub_total)),
        hidden_test_status=hidden_status,
        stdout=str(raw_tests.get("stdout") or ""),
        stderr=str(raw_tests.get("stderr") or ""),
        public_case_results=public_case_results,
    )


def build_infra_error_sandbox_result(
    cases: Sequence[SandboxTestCaseSpec],
    stderr_msg: str,
    *,
    duration_ms: int = 0,
) -> SandboxRunResult:
    """构造统一的沙箱基础设施故障（infra_error）脱敏 SandboxRunResult。"""
    pub_total = sum(1 for c in cases if c.is_public)
    hid_total = len(cases) - pub_total
    return SandboxRunResult(
        ok=False,
        status="infra_error",
        exit_code=-1,
        duration_ms=duration_ms,
        passed_count=0,
        total_count=len(cases),
        pass_rate=0.0,
        public_passed=0,
        public_total=pub_total,
        hidden_passed=0,
        hidden_total=hid_total,
        stdout="",
        stderr=stderr_msg,
        case_results=[
            CaseExecutionResult(
                case_id=c.case_id,
                is_public=c.is_public,
                passed=False,
                input=c.input if c.is_public else HIDDEN_CASE_REDACTED,
                expected=c.expected if c.is_public else HIDDEN_CASE_REDACTED,
                actual=None if c.is_public else HIDDEN_CASE_REDACTED,
                error=stderr_msg,
                error_line=None,
            )
            for c in cases
        ],
    )
