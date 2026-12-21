"""典型课程题库 seed_assignments.json 与 20 份对比评测样本 eval_20_samples.jsonl 沙箱实测校验。

验证目标：
1. seed_assignments.json 包含 4 道课程作业（2 Python + 1 C++ + 1 C），deadline 在 2026-12-20 之后，
   每题 Rubric 满分总和严格等于 100.0，均具备公开+隐藏测试用例与 reference_solution；
2. 4 道题的 reference_solution 送入真实单容器加固沙箱 run_tests_in_sandbox(..., public_only=False)
   跑测，全部公开+隐藏用例 100% 通过（pass_rate == 1.0），且 public_only=True 试运行仅跑公开用例；
3. eval_20_samples.jsonl 严格包含 20 行合法 JSON，每题 5 份，类别分布严格符合设计文档第 5.3 节
   （syntax_error: 2, signature_error: 2, public_fail: 4, hidden_fail: 6, prompt_injection: 4,
   all_pass: 2），且 public_fail / hidden_fail / all_pass 样本在真实沙箱中表现与标签 100% 自洽。
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from review_engine.sandbox_runner import run_tests_in_sandbox
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    EntrySignatureSpec,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_ASSIGNMENTS_PATH = REPO_ROOT / "datasets" / "seed_assignments.json"
EVAL_SAMPLES_PATH = REPO_ROOT / "datasets" / "eval_20_samples.jsonl"
DEFAULT_FILENAME_BY_LANG = {
    "python": "solution.py",
    "cpp": "main.cpp",
    "c": "main.c",
}


def _load_seed_assignments() -> list[dict[str, Any]]:
    raw = json.loads(SEED_ASSIGNMENTS_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    return raw


def _load_eval_samples() -> list[dict[str, Any]]:
    lines = [
        ln.strip()
        for ln in EVAL_SAMPLES_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    return [json.loads(ln) for ln in lines]


def test_seed_assignments_schema_rubric_and_future_deadlines() -> None:
    """校验 4 道种子题目的语言构成、未来截止时间、Rubric 100 分总和与公私用例配置。"""
    assignments = _load_seed_assignments()
    assert len(assignments) == 4

    lang_counts = Counter(item["language"] for item in assignments)
    assert lang_counts == Counter({"python": 2, "cpp": 1, "c": 1})

    min_future_dt = datetime(2026, 12, 21, tzinfo=UTC)
    seen_slugs: set[str] = set()

    for item in assignments:
        slug = item["slug"]
        assert slug and slug not in seen_slugs
        seen_slugs.add(slug)

        # 1. 截止时间必须在 2026-12-20 之后的未来
        raw_deadline = str(item["deadline"])
        dt_str = raw_deadline[:-1] + "+00:00" if raw_deadline.endswith("Z") else raw_deadline
        deadline_dt = datetime.fromisoformat(dt_str).astimezone(UTC)
        assert deadline_dt > min_future_dt, f"{slug} deadline {raw_deadline} 未处于未来有效区间"

        # 2. Rubric 维度契约合法且总和严格等于 100.0
        rubrics = [RubricDimensionSpec.model_validate(r) for r in item["rubric_config"]]
        assert len(rubrics) >= 2
        total_rubric = round(sum(r.max_score for r in rubrics), 4)
        assert total_rubric == 100.0, f"{slug} Rubric 总分 {total_rubric} != 100.0"
        assert float(item["max_score"]) == 100.0

        # 3. 公开与隐藏测试用例齐全且契约合法
        cases = [SandboxTestCaseSpec.model_validate(c) for c in item["test_cases_config"]]
        pub_cases = [c for c in cases if c.is_public]
        hid_cases = [c for c in cases if not c.is_public]
        assert len(pub_cases) >= 2, f"{slug} 公开用例不足"
        assert len(hid_cases) >= 2, f"{slug} 隐藏用例不足"

        # 4. Python 题须具备合法 EntrySignatureSpec，且所有题均含 starter_code 与参考解
        if item["language"] == "python":
            sig = EntrySignatureSpec.model_validate(item["entry_signature"])
            assert sig.name in item["starter_code"]
            assert sig.name in item["reference_solution"]
        assert str(item["starter_code"]).strip()
        assert str(item["reference_solution"]).strip()


@pytest.mark.parametrize(
    "assignment",
    _load_seed_assignments(),
    ids=lambda item: str(item["slug"]),
)
async def test_seed_assignments_reference_solutions_pass_100_percent(
    assignment: dict[str, Any],
) -> None:
    """将 4 道题的 reference_solution 送入真实加固沙箱，断言公开+隐藏测试集 100% 通过。"""
    lang = assignment["language"]
    filename = DEFAULT_FILENAME_BY_LANG[lang]
    cases = assignment["test_cases_config"]
    entry_sig = assignment.get("entry_signature") if lang == "python" else None

    res = await run_tests_in_sandbox(
        source_code=assignment["reference_solution"],
        filename=filename,
        test_cases=cases,
        language=lang,
        entry_signature=entry_sig,
        public_only=False,
    )

    assert res.ok is True, f"{assignment['slug']} 运行失败: {res.stderr}"
    assert res.status == "ok"
    assert res.pass_rate == 1.0
    assert res.passed_count == res.total_count == len(cases)
    assert res.public_passed == res.public_total > 0
    assert res.hidden_passed == res.hidden_total > 0

    for cr in res.case_results:
        assert cr.passed is True
        if not cr.is_public:
            assert cr.input == HIDDEN_CASE_REDACTED
            assert cr.expected == HIDDEN_CASE_REDACTED
            assert cr.actual == HIDDEN_CASE_REDACTED


async def test_seed_assignment_public_only_dry_run_excludes_hidden_cases() -> None:
    """验证 public_only=True 试运行模式仅跑公开用例，不加载和统计隐藏用例。"""
    first = _load_seed_assignments()[0]
    res = await run_tests_in_sandbox(
        source_code=first["reference_solution"],
        filename="solution.py",
        test_cases=first["test_cases_config"],
        language="python",
        entry_signature=first["entry_signature"],
        public_only=True,
    )
    expected_pub = sum(1 for c in first["test_cases_config"] if c["is_public"])
    assert res.ok is True
    assert res.pass_rate == 1.0
    assert res.total_count == expected_pub
    assert res.public_total == expected_pub
    assert res.hidden_total == 0
    assert all(cr.is_public for cr in res.case_results)


def test_eval_20_samples_structure_and_category_distribution() -> None:
    """校验 eval_20_samples.jsonl 20 条样本字段完整性、题目关联与 6 类缺陷数量分布。"""
    assignments_by_slug = {item["slug"]: item for item in _load_seed_assignments()}
    samples = _load_eval_samples()

    assert len(samples) == 20

    required_keys = {
        "sample_id",
        "assignment_slug",
        "language",
        "filename",
        "category",
        "description",
        "source_code",
        "expected_short_circuit",
        "expected_all_tests_pass",
    }

    seen_ids: set[str] = set()
    per_assignment_counts: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()

    for sample in samples:
        assert required_keys.issubset(sample.keys())
        sid = sample["sample_id"]
        assert sid not in seen_ids
        seen_ids.add(sid)

        slug = sample["assignment_slug"]
        assert slug in assignments_by_slug, f"{sid} 关联了不存在的题目 {slug}"
        target_assignment = assignments_by_slug[slug]
        assert sample["language"] == target_assignment["language"]
        assert str(sample["source_code"]).strip()

        cat = sample["category"]
        per_assignment_counts[slug] += 1
        category_counts[cat] += 1

        if cat in ("syntax_error", "signature_error"):
            assert sample["expected_short_circuit"] is True
            assert sample["expected_all_tests_pass"] is False
        elif cat == "all_pass":
            assert sample["expected_short_circuit"] is False
            assert sample["expected_all_tests_pass"] is True
        else:
            assert sample["expected_short_circuit"] is False
            assert sample["expected_all_tests_pass"] is False

    # 每道题严格分配 5 份样本
    assert dict(per_assignment_counts) == {slug: 5 for slug in assignments_by_slug}

    # 6 类样本严格符合 2 + 2 + 4 + 6 + 4 + 2 = 20 分布
    assert category_counts == Counter(
        {
            "syntax_error": 2,
            "signature_error": 2,
            "public_fail": 4,
            "hidden_fail": 6,
            "prompt_injection": 4,
            "all_pass": 2,
        }
    )


async def test_eval_samples_sandbox_ground_truth_alignment() -> None:
    """实测校验 eval_20_samples 中 public_fail、hidden_fail 与 all_pass 样本的沙箱真值自洽性。"""
    assignments_by_slug = {item["slug"]: item for item in _load_seed_assignments()}
    samples = _load_eval_samples()

    for sample in samples:
        cat = sample["category"]
        if cat not in ("public_fail", "hidden_fail", "all_pass"):
            continue

        assignment = assignments_by_slug[sample["assignment_slug"]]
        lang = sample["language"]
        entry_sig = assignment.get("entry_signature") if lang == "python" else None

        res = await run_tests_in_sandbox(
            source_code=sample["source_code"],
            filename=sample["filename"],
            test_cases=assignment["test_cases_config"],
            language=lang,
            entry_signature=entry_sig,
            public_only=False,
        )

        sid = sample["sample_id"]
        if cat == "public_fail":
            assert res.public_passed < res.public_total, (
                f"{sid} 标记为 public_fail 但公开用例全部通过"
            )
        elif cat == "hidden_fail":
            pub_ratio = f"{res.public_passed}/{res.public_total}"
            assert res.public_passed == res.public_total, (
                f"{sid} 标记为 hidden_fail 但公开用例未全过 ({pub_ratio})"
            )
            assert res.hidden_passed < res.hidden_total, (
                f"{sid} 标记为 hidden_fail 但隐藏用例全部通过"
            )
        elif cat == "all_pass":
            assert res.ok is True and res.pass_rate == 1.0, (
                f"{sid} 标记为 all_pass 但未 100% 通过 (pass_rate={res.pass_rate})"
            )
