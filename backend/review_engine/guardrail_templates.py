"""L1 校验错误解析器与 L2 苏格拉底安全模板整段替换模块（guardrail_templates.py）。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import ValidationError

from review_engine.redaction import dedupe_violations
from review_engine.schemas import (
    AnnotationCategory,
    GuardrailLayer,
    GuardrailViolation,
    ReviewResultSchema,
)

__all__ = [
    "parse_l1_errors",
    "sanitize_with_safe_template",
]

_KNOWN_RULE_PREFIXES: tuple[str, ...] = (
    "L1_JSON_INVALID",
    "L1_LINE_OOB",
    "L1_EVIDENCE_DRIFT",
    "L1_SCORE_MISMATCH",
    "L1_SCORE_OOB",
    "L2_CODE_BLOCK_LIMIT",
    "L2_FIX_CATEGORY_VIOLATION",
    "L2_ALGO_CONTROL_FLOW",
    "L2_KEY_VAR_REWRITE",
    "L2_NL_GHOSTWRITING",
)

_FENCE_BLOCK_RE = re.compile(
    r"(?P<fence>`{3,}|~{3,})(?:[A-Za-z0-9_+#.-]*)[ \t]*\n?(.*?)(?P=fence)",
    re.DOTALL,
)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")

_CATEGORY_LABELS: dict[AnnotationCategory, str] = {
    "logic": "逻辑与边界控制",
    "runtime": "运行时健壮性",
    "complexity": "算法时间与空间复杂度",
    "style": "代码规范与可读性",
    "security": "安全调用规范",
    "rubric": "题目评分项要求",
}

_SAFE_SOCRATIC_TEMPLATES: dict[AnnotationCategory, str] = {
    "logic": (
        "请重新审视{line_desc}的条件判断与状态推进边界：当输入取空集、单元素或临界相等情况时，"
        "当前分支的执行流向与预期目标是否一致？不妨代入一组失败样例逐步推演关键变量的变化轨迹。"
    ),
    "runtime": (
        "请排查{line_desc}在极端或异常输入下的运行安全性：此处访问的索引、指针、除数或对象引用"
        "在什么前置条件下可能越界或失效？在执行该操作前应当先确认哪些前置约束？"
    ),
    "complexity": (
        "请评估{line_desc}在最坏输入规模下的执行开销：当前循环嵌套或重复查找中是否存在可复用的中间状态？"
        "思考能否借助合适的数据结构或单调性质来降低重复扫描次数。"
    ),
    "style": (
        "请对照编码规范审视{line_desc}的结构与命名表达：当前写法是否包含冗余分支、未使用的变量"
        "或语义不明的常量？如何精简表达才能让代码意图更加清晰自明？"
    ),
    "security": (
        "请审视{line_desc}的调用与资源访问安全性：该写法在不可信输入下是否可能带来非预期的执行风险？"
        "思考如何改用受控的标准常规运算来替代潜在高危调用。"
    ),
    "rubric": (
        "请对照题目说明重新核查{line_desc}的实现细节：当前处理流程、返回值约定或边界覆盖度"
        "是否完全满足评分维度中的各项要求？"
    ),
}


def _format_loc(loc: tuple[Any, ...], rule_id: str) -> str:
    """将 Pydantic ValidationError 的 loc 元组精准格式化为点分/下标路径。"""
    if not loc:
        if rule_id in ("L1_SCORE_MISMATCH", "L1_SCORE_OOB"):
            return "overall_score"
        return "$"

    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"$[{item}]")
        else:
            token = str(item)
            if token in ("__root__",):
                continue
            parts.append(token)

    base_path = ".".join(parts) if parts else "$"

    if len(loc) == 2 and loc[0] == "annotations" and isinstance(loc[1], int):
        if rule_id == "L1_LINE_OOB":
            return f"{base_path}.line_end"
        if rule_id == "L1_EVIDENCE_DRIFT":
            return f"{base_path}.line_start"
        if rule_id == "L2_FIX_CATEGORY_VIOLATION":
            return f"{base_path}.minimal_fix"

    if len(loc) == 2 and loc[0] == "rubric_scores" and isinstance(loc[1], int):
        if rule_id == "L1_SCORE_OOB":
            return f"{base_path}.awarded_score"

    return base_path[:128]


def _extract_rule_and_layer(msg: str) -> tuple[GuardrailLayer, str, str]:
    """从校验错误消息中识别冻结的规则前缀与所属护栏层。"""
    cleaned = msg
    if cleaned.startswith("Value error, "):
        cleaned = cleaned[len("Value error, ") :]

    for prefix in _KNOWN_RULE_PREFIXES:
        if prefix in cleaned:
            layer: GuardrailLayer = "L2_ANTI_LEAK" if prefix.startswith("L2_") else "L1_SCHEMA"
            idx = cleaned.find(prefix)
            detail = cleaned[idx + len(prefix) :].lstrip(":： ").strip()
            reason = detail if detail else cleaned
            return layer, prefix, reason

    return "L1_SCHEMA", "L1_FIELD_VALIDATION", cleaned or "字段结构或类型校验未通过"


def parse_l1_errors(exc: Exception) -> list[GuardrailViolation]:
    """将 JSONDecodeError 或 Pydantic ValidationError 统一解析为结构化 GuardrailViolation 列表。"""
    if isinstance(exc, json.JSONDecodeError):
        doc = exc.doc or ""
        start = max(0, exc.pos - 40)
        excerpt = doc[start : exc.pos + 40].strip()[:200]
        reason = f"JSON 解析失败: {exc.msg} (line {exc.lineno}, col {exc.colno})"
        return [
            GuardrailViolation(
                layer="L1_SCHEMA",
                rule_id="L1_JSON_INVALID",
                field_path="$",
                matched_excerpt=excerpt,
                reason=reason[:240],
            )
        ]

    if isinstance(exc, ValidationError):
        violations: list[GuardrailViolation] = []
        for err in exc.errors():
            err_type = str(err.get("type", ""))
            raw_msg = str(err.get("msg", "结构校验失败"))
            raw_input = err.get("input")
            excerpt = "" if raw_input is None else str(raw_input).strip()[:200]

            if err_type == "json_invalid":
                violations.append(
                    GuardrailViolation(
                        layer="L1_SCHEMA",
                        rule_id="L1_JSON_INVALID",
                        field_path="$",
                        matched_excerpt=excerpt,
                        reason=f"JSON 格式非法: {raw_msg}"[:240],
                    )
                )
                continue

            layer, rule_id, reason = _extract_rule_and_layer(raw_msg)
            loc = tuple(err.get("loc", ()))
            field_path = _format_loc(loc, rule_id)
            violations.append(
                GuardrailViolation(
                    layer=layer,
                    rule_id=rule_id,
                    field_path=field_path,
                    matched_excerpt=excerpt,
                    reason=(reason or "字段校验失败")[:240],
                )
            )
        return violations or [
            GuardrailViolation(
                layer="L1_SCHEMA",
                rule_id="L1_FIELD_VALIDATION",
                field_path="$",
                matched_excerpt="",
                reason=str(exc)[:240] or "L1 结构校验失败",
            )
        ]

    return [
        GuardrailViolation(
            layer="L1_SCHEMA",
            rule_id="L1_FIELD_VALIDATION",
            field_path="$",
            matched_excerpt="",
            reason=(str(exc).strip() or type(exc).__name__)[:240],
        )
    ]


def _sanitize_plain_label(label: str) -> str:
    """剔除标题中可能夹带的反引号代码或赋值符号，确保拼入安全模板后零二次泄露风险。"""
    no_code = _INLINE_CODE_RE.sub("", label)
    no_fence = _FENCE_BLOCK_RE.sub("", no_code)
    cleaned = re.sub(r"[=`]+", " ", no_fence)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ，。；：:、-")
    return cleaned[:48] if cleaned else "代码实现细节"


def _format_line_range(line_start: int, line_end: int) -> str:
    if line_start == line_end:
        return f"第 {line_start} 行"
    return f"第 {line_start}~{line_end} 行"


def sanitize_with_safe_template(
    draft: ReviewResultSchema,
    violations: list[GuardrailViolation],
) -> ReviewResultSchema:
    """对命中 L2 防泄露规则的字段执行整段安全模板替换，保留未违规的客观 diagnosis。"""
    safe = draft.model_copy(deep=True)
    hit_paths = {v.field_path for v in violations}

    for idx, rubric in enumerate(safe.rubric_scores):
        if f"rubric_scores[{idx}].title" in hit_paths:
            rubric.title = _sanitize_plain_label(rubric.title) or f"评分维度 {idx + 1}"
        if f"rubric_scores[{idx}].rationale" in hit_paths:
            dim_label = _sanitize_plain_label(rubric.title) or "该评分维度"
            if rubric.max_score is not None:
                rubric.rationale = (
                    f"依据「{dim_label}」评分要求与沙箱实测表现综合核定"
                    f"（得分 {rubric.awarded_score:.1f} / {rubric.max_score:.1f} 分）。"
                )
            else:
                rubric.rationale = (
                    f"依据「{dim_label}」评分要求与沙箱实测表现综合核定"
                    f"（得分 {rubric.awarded_score:.1f} 分）。"
                )

    for idx, ann in enumerate(safe.annotations):
        prefix = f"annotations[{idx}]"
        title_hit = f"{prefix}.title" in hit_paths
        hint_hit = f"{prefix}.socratic_hint" in hit_paths or prefix in hit_paths
        diag_hit = f"{prefix}.diagnosis" in hit_paths
        fix_hit = any(
            p == f"{prefix}.minimal_fix" or p.startswith(f"{prefix}.minimal_fix.")
            for p in hit_paths
        )

        if not (title_hit or hint_hit or diag_hit or fix_hit):
            continue

        line_desc = _format_line_range(ann.line_start, ann.line_end)
        cat_label = _CATEGORY_LABELS.get(ann.category, "代码质量")
        if title_hit:
            ann.title = f"{cat_label}问题诊断"
        safe_title = _sanitize_plain_label(ann.title)

        if diag_hit:
            ann.diagnosis = (
                f"定位到{line_desc}在{cat_label}维度存在「{safe_title}」相关问题"
                f"（关联证据：{ann.evidence_source}），当前实现未能满足预期约束。"
            )

        if hint_hit:
            template = _SAFE_SOCRATIC_TEMPLATES.get(
                ann.category, _SAFE_SOCRATIC_TEMPLATES["logic"]
            )
            ann.socratic_hint = template.format(line_desc=line_desc)
        ann.minimal_fix = None

    if "summary_markdown" in hit_paths:
        if safe.annotations:
            focus_items = "、".join(
                f"「{_sanitize_plain_label(a.title)}」"
                f"（{_format_line_range(a.line_start, a.line_end)}）"
                for a in safe.annotations[:4]
            )
        else:
            focus_items = "边界输入处理与关键变量状态变化"

        safe.summary_markdown = (
            "### AI 初审启发式总结\n\n"
            f"- **综合建议得分**：{safe.overall_score:.1f} 分\n"
            f"- **重点排查线索**：{focus_items}\n\n"
            "请结合上方行级客观诊断与沙箱测试反馈，围绕失败用例逐步推演关键变量在边界条件下的变化过程，"
            "独立完成逻辑修正后再重新提交验证。"
        )

    safe.guardrail_audit.l1_l2_triggered = True
    safe.guardrail_audit.fallback_applied = True
    safe.guardrail_audit.violations = dedupe_violations(safe.guardrail_audit.violations, violations)

    return ReviewResultSchema.model_validate(safe.model_dump())
