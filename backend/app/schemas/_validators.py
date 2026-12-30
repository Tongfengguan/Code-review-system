"""业务网关 Schema 层公共校验器与上限常量（发题/题库校验、自定义输入载荷校验）。"""

from __future__ import annotations

import json
from typing import Any

from app.schemas.enums import AssignmentLanguage
from review_engine.schemas import (
    EntrySignatureSpec,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
)

# 单题允许配置的测试用例总数硬上限（出题、私有题库、ZIP 导题与参考答案验题统一对齐）
MAX_TEST_CASE_COUNT = 50

# 自定义试运行 JSON 载荷上限（256 KB，学生自测与教师自定义运行统一对齐）
MAX_CUSTOM_RUN_PAYLOAD_BYTES = 262_144


def validate_json_payload_size(
    payload_obj: dict[str, Any],
    *,
    max_bytes: int = MAX_CUSTOM_RUN_PAYLOAD_BYTES,
    label: str = "自定义测试数据",
) -> None:
    """校验对象可序列化为合法 JSON 且 UTF-8 字节数不超过 max_bytes。"""
    try:
        serialized = json.dumps(payload_obj, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}无法序列化为合法 JSON: {exc}") from exc

    byte_len = len(serialized.encode("utf-8"))
    if byte_len > max_bytes:
        kb = max_bytes // 1024
        raise ValueError(
            f"{label}体积 ({byte_len} 字节) 超过上限 {max_bytes} 字节 ({kb} KB)"
        )


def validate_assignment_rules(
    language: AssignmentLanguage,
    entry_signature: EntrySignatureSpec | dict[str, Any] | None,
    rubric_config: list[RubricDimensionSpec],
    test_cases_config: list[SandboxTestCaseSpec],
    ai_pass_threshold: float,
    max_score: float,
) -> EntrySignatureSpec | dict[str, Any]:
    """发题、更新作业与私有题库标记 ready 时的公共业务约束校验。"""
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
