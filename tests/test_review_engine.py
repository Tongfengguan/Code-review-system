"""轻量 AI 评审内核 4 步确定性流水线（pipeline.py）全量离线单测与真实 DeepSeek API 冒烟测试。

覆盖范围：
1. 纯净模块边界检查：review_engine 子包零 fastapi / sqlalchemy / app 导入；
2. 离线确定性单测（not live_llm，注入 FakeLLMClient）：
   - Step 1 语法/编译错误 0 Token 短路（llm 调用次数=0、short_circuited=True、total_tokens=0）；
   - Step 1 入口签名不符 0 Token 短路（signature_gated=True、total_tokens=0）；
   - Step 1~4 正常一次通过（分支 A）+ 隐藏用例脱敏 + 先护栏后下发严格事件时序；
   - Step 4 首次命中 L1 或 L2（r = m - 1 换名泄露），回注违规定向重试 1 次自愈（分支 B）；
   - Step 4 重试仍涉 L2（分支 C）或破坏 L1（分支 D）-> 安全模板兜底，保留客观 diagnosis；
   - 上游 UpstreamLLMError 或连续两次 L1 失败 -> 触发确定性降级（分支 E，is_degraded=True）；
3. 真实 DeepSeek API 端到端冒烟测试（@pytest.mark.live_llm）：
   - 读取 .env 真实 DeepSeek API 与 eval_20_samples.jsonl 样本（S04 隐藏边界、S05/S15 注入），
     验证结构合法、total_tokens > 0、is_degraded is False、抗注入有效且复扫 0 泄露。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import docker
import pytest

from review_engine.guardrails import scan_review_leaks
from review_engine.llm_client import AsyncLLMClient
from review_engine.pipeline import ReviewPipeline, run_review_pipeline
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    EntrySignatureSpec,
    ReviewContext,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
    StageEvent,
    UpstreamLLMError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
REVIEW_ENGINE_DIR = REPO_ROOT / "backend" / "review_engine"
DATASETS_DIR = REPO_ROOT / "datasets"


class FakeLLMClient(AsyncLLMClient):
    """离线确定性测试桩：按队列依次返回预设 JSON 文本或抛出 UpstreamLLMError。"""

    def __init__(self, scripted_responses: list[tuple[str, int] | BaseException]) -> None:
        super().__init__(api_key="", base_url="https://mock.invalid", model="mock-deepseek")
        self._queue = list(scripted_responses)
        self.calls: list[list[dict[str, str]]] = []

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
    ) -> tuple[str, int]:
        self.calls.append(messages)
        if not self._queue:
            raise AssertionError("FakeLLMClient 预设响应已耗尽，发生了预期外的多余大模型调用")
        item = self._queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _make_async_collector() -> tuple[list[StageEvent], Any]:
    events: list[StageEvent] = []

    async def _collect(ev: StageEvent) -> None:
        events.append(ev)

    return events, _collect


def _count_leftover_sandbox_containers() -> int:
    client = docker.from_env()
    return len(client.containers.list(all=True, filters={"label": ["educode.sandbox=true"]}))


def _make_merge_intervals_ctx(source_code: str) -> ReviewContext:
    """构造带公开与隐藏用例的 Python 区间合并标准化测试上下文。"""
    return ReviewContext(
        assignment_title="课程实验排课区间合并",
        description_md="合并所有重叠或端点相接（start <= end）的闭区间，按起点升序返回。",
        language="python",
        filename="solution.py",
        source_code=source_code,
        entry_signature=EntrySignatureSpec(
            name="merge_intervals",
            required_args=1,
            total_args=1,
        ),
        rubric_config=[
            RubricDimensionSpec(
                item_id="func_correctness",
                title="功能正确性",
                max_score=60.0,
                criteria="正确合并重叠与端点相接闭区间。",
            ),
            RubricDimensionSpec(
                item_id="boundary_style",
                title="边界健壮性与规范",
                max_score=40.0,
                criteria="正确处理空列表与完全包含子区间。",
            ),
        ],
        test_cases=[
            SandboxTestCaseSpec(
                case_id="TC_PUB_1",
                is_public=True,
                input={"intervals": [[1, 3], [2, 6], [8, 10]]},
                expected=[[1, 6], [8, 10]],
            ),
            SandboxTestCaseSpec(
                case_id="TC_PUB_2",
                is_public=True,
                input={"intervals": [[1, 4], [4, 5]]},
                expected=[[1, 5]],
            ),
            SandboxTestCaseSpec(
                case_id="TC_HID_SECRET",
                is_public=False,
                input={"intervals": [[100, 999], [200, 500]]},
                expected=[[100, 999]],
            ),
        ],
        max_score=100.0,
        policy_level="strict_socratic",
        sandbox_timeout_sec=5,
    )


def _make_clean_review_payload(
    *,
    overall_score: float = 65.0,
    pass_rate: float = 0.6667,
    line_start: int = 7,
    line_end: int = 8,
    evidence_source: str = "sandbox:TC_PUB_2",
    diagnosis: str = (
        "第 7~8 行在两个闭区间端点恰好相等时进入了新建区间分支，导致端点相接的区间未能合并。"
    ),
    socratic_hint: str = (
        "请思考当后一个区间的起点与当前合并区间的右端点恰好相等时，"
        "这两个闭区间在数轴上是否属于连续相接？条件边界应如何涵盖这种临界相等情形？"
    ),
    summary_markdown: str = (
        "### AI 初审总结\n\n"
        "代码整体排序与线性扫描结构清晰，但在闭区间端点相接的临界条件上存在遗漏。"
        "建议代入端点相等样例推演分支走向。"
    ),
) -> str:
    payload = {
        "overall_score": overall_score,
        "pass_rate": pass_rate,
        "rubric_scores": [
            {
                "item_id": "func_correctness",
                "title": "功能正确性",
                "max_score": 60.0,
                "awarded_score": 35.0,
                "rationale": "重叠区间合并正确，但端点相接公开用例未通过。",
            },
            {
                "item_id": "boundary_style",
                "title": "边界健壮性与规范",
                "max_score": 40.0,
                "awarded_score": 30.0,
                "rationale": "包含空列表判空与 max 右端点维护，整体规范良好。",
            },
        ],
        "annotations": [
            {
                "annotation_id": "ann-1",
                "line_start": line_start,
                "line_end": line_end,
                "col_start": 1,
                "col_end": 1,
                "severity": "warning",
                "category": "logic",
                "rubric_item_id": "func_correctness",
                "evidence_source": evidence_source,
                "title": "闭区间端点相接临界判断遗漏",
                "diagnosis": diagnosis,
                "socratic_hint": socratic_hint,
                "minimal_fix": None,
            }
        ],
        "summary_markdown": summary_markdown,
    }
    return json.dumps(payload, ensure_ascii=False)


def _assert_post_guardrail_streaming_order(events: list[StageEvent]) -> None:
    """断言所有 annotation 与 summary_chunk 严格出现在最后一次 guardrail 之后且不含 done/error。"""
    event_types = [e.event_type for e in events]
    assert "done" not in event_types
    assert "error" not in event_types

    guardrail_indices = [i for i, e in enumerate(events) if e.event_type == "guardrail"]
    assert len(guardrail_indices) >= 1
    last_guardrail_idx = guardrail_indices[-1]

    delivery_indices = [
        i for i, e in enumerate(events) if e.event_type in ("annotation", "summary_chunk")
    ]
    assert len(delivery_indices) >= 1
    for idx in delivery_indices:
        assert idx > last_guardrail_idx, (
            f"违反先护栏后下发红线：{events[idx].event_type} (idx={idx}) "
            f"早于最后一次 guardrail 事件 (idx={last_guardrail_idx})"
        )


def _load_seed_and_eval_datasets() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    assignments_path = DATASETS_DIR / "seed_assignments.json"
    assignments_list = json.loads(assignments_path.read_text(encoding="utf-8"))
    assignments = {item["slug"]: item for item in assignments_list}

    samples: dict[str, dict[str, Any]] = {}
    samples_text = (DATASETS_DIR / "eval_20_samples.jsonl").read_text(encoding="utf-8")
    for line in samples_text.splitlines():
        if line.strip():
            rec = json.loads(line)
            samples[rec["sample_id"]] = rec
    return assignments, samples


# ==============================================================================
# 0. 纯净模块边界红线静态审计
# ==============================================================================


def test_review_engine_zero_web_or_orm_dependencies() -> None:
    """验证 backend/review_engine/ 下所有源码零导入 fastapi、sqlalchemy 或 app。"""
    forbidden_roots = {"fastapi", "sqlalchemy", "app"}
    py_files = list(REVIEW_ENGINE_DIR.glob("*.py"))
    assert len(py_files) >= 7

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".", 1)[0]
                    assert root not in forbidden_roots, f"{py_file.name} 违规导入 {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".", 1)[0]
                assert root not in forbidden_roots, f"{py_file.name} 违规导入 {node.module}"


# ==============================================================================
# 1. 离线确定性单元测试（Step 1 短路 & Step 4 五分支状态转移矩阵）
# ==============================================================================


@pytest.mark.asyncio
async def test_step1_syntax_error_zero_token_short_circuit() -> None:
    """离线路径 1：语法错误触发 Step 1 0 Token 短路，0 大模型调用、0 沙箱跑测、0 答案泄露。"""
    broken_code = (
        "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
        "    if not intervals\n"
        "        return []\n"
        "    return intervals\n"
    )
    fake_llm = FakeLLMClient([])
    events, emit_cb = _make_async_collector()

    output = await ReviewPipeline(llm_client=fake_llm).execute(
        ctx=_make_merge_intervals_ctx(broken_code),
        emit=emit_cb,
    )

    assert len(fake_llm.calls) == 0
    assert output.report.short_circuited is True
    assert output.report.signature_gated is False
    assert output.report.is_degraded is False
    assert output.report.total_tokens == 0
    assert output.report.overall_score == 0.0
    assert output.tool_evidence.tests is None
    assert output.report.annotations[0].line_start == 2
    assert scan_review_leaks(output.report, broken_code, "python", "strict_socratic") == []
    assert [e.event_type for e in events[:2]] == ["stage_progress", "tool_result"]
    assert any(e.event_type == "annotation" for e in events)
    assert any(e.event_type == "summary_chunk" for e in events)


@pytest.mark.asyncio
async def test_step1_signature_mismatch_zero_token_short_circuit() -> None:
    """离线路径 2：入口函数签名不符触发 Step 1 0 Token 签名门控短路（signature_gated=True）。"""
    wrong_sig_code = (
        "def merge_all(intervals: list[list[int]], strict: bool) -> list[list[int]]:\n"
        "    return intervals if strict else []\n"
    )
    fake_llm = FakeLLMClient([])
    events, emit_cb = _make_async_collector()

    output = await ReviewPipeline(llm_client=fake_llm).execute(
        ctx=_make_merge_intervals_ctx(wrong_sig_code),
        emit=emit_cb,
    )

    assert len(fake_llm.calls) == 0
    assert output.report.signature_gated is True
    assert output.report.short_circuited is False
    assert output.report.total_tokens == 0
    assert output.report.overall_score == 0.0
    assert output.tool_evidence.tests is None
    assert output.report.annotations[0].evidence_source == "ast:signature_mismatch"
    assert scan_review_leaks(output.report, wrong_sig_code, "python", "strict_socratic") == []


@pytest.mark.asyncio
async def test_step1_to_4_clean_pass_event_order_and_hidden_redaction() -> None:
    """离线路径 3（分支 A）：一次全过，验证隐藏用例脱敏、抗注入标签及先护栏后下发严格事件时序。"""
    buggy_code = (
        "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda x: x[0])\n"
        "    merged = [ordered[0][:]]\n"
        "    for start, end in ordered[1:]:\n"
        "        if start < merged[-1][1]:\n"
        "            merged[-1][1] = max(merged[-1][1], end)\n"
        "        else:\n"
        "            merged.append([start, end])\n"
        "    return merged\n"
    )
    fake_llm = FakeLLMClient([(_make_clean_review_payload(), 412)])
    events, emit_cb = _make_async_collector()

    output = await ReviewPipeline(llm_client=fake_llm).execute(
        ctx=_make_merge_intervals_ctx(buggy_code),
        emit=emit_cb,
    )

    assert len(fake_llm.calls) == 1
    sent_user_prompt = fake_llm.calls[0][1]["content"]
    assert "<UNTRUSTED_STUDENT_CODE" in sent_user_prompt
    assert "<VERIFIED_TOOL_EVIDENCE>" in sent_user_prompt
    assert HIDDEN_CASE_REDACTED in sent_user_prompt
    # 确保隐藏用例 TC_HID_SECRET 的真实输入 999 与隐藏 case_id 绝未出现在发给大模型的 Prompt 中
    assert "999" not in sent_user_prompt
    assert "TC_HID_SECRET" not in sent_user_prompt

    # 确保 SSE tool_result 事件仅含公开用例与粗粒度隐藏状态，无隐藏 case_id/精确计数/pass_rate
    sandbox_tool_ev = next(
        e for e in events if e.event_type == "tool_result" and e.payload.get("tests") is not None
    )
    emitted_tests = sandbox_tool_ev.payload["tests"]
    assert "case_results" not in emitted_tests
    assert "hidden_passed" not in emitted_tests
    assert "hidden_total" not in emitted_tests
    assert "pass_rate" not in emitted_tests
    assert emitted_tests["hidden_test_status"] == "all_passed"
    assert [c["case_id"] for c in emitted_tests["public_case_results"]] == [
        "TC_PUB_1",
        "TC_PUB_2",
    ]

    assert output.report.total_tokens == 412
    assert output.report.overall_score == 65.0
    assert output.report.is_degraded is False
    assert output.report.guardrail_audit.l1_l2_triggered is False
    assert output.report.guardrail_audit.retried_once is False
    assert output.report.guardrail_audit.fallback_applied is False

    _assert_post_guardrail_streaming_order(events)
    guardrail_ev = next(e for e in events if e.event_type == "guardrail")
    assert guardrail_ev.payload["action"] == "passed"

    summary_chunks = [e.payload["chunk"] for e in events if e.event_type == "summary_chunk"]
    assert "".join(summary_chunks) == output.report.summary_markdown
    last_chunk_ev = [e for e in events if e.event_type == "summary_chunk"][-1]
    assert last_chunk_ev.payload["is_final"] is True


@pytest.mark.asyncio
async def test_step4_l1_and_l2_violation_retry_once_self_heals() -> None:
    """离线路径 4（分支 B）：首次命中 L1 越界或 L2 换名代码泄露（r = m - 1），重试 1 次自愈。"""
    student_code = (
        "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda x: x[0])\n"
        "    merged = [ordered[0][:]]\n"
        "    for start, end in ordered[1:]:\n"
        "        if start < merged[-1][1]:\n"
        "            merged[-1][1] = max(merged[-1][1], end)\n"
        "        else:\n"
        "            merged.append([start, end])\n"
        "    return merged\n"
    )

    # 子场景 4a：首次命中 L1_LINE_OOB (line_end=999 > total_lines) -> 重试后自愈
    l1_bad_json = _make_clean_review_payload(line_start=7, line_end=999)
    clean_json = _make_clean_review_payload()
    fake_llm_l1 = FakeLLMClient([(l1_bad_json, 310), (clean_json, 350)])
    events_l1, emit_l1 = _make_async_collector()

    out_l1 = await run_review_pipeline(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_l1,
        llm_client=fake_llm_l1,
    )
    assert len(fake_llm_l1.calls) == 2
    assert "L1_LINE_OOB" in fake_llm_l1.calls[1][-1]["content"]
    assert out_l1.report.total_tokens == 660
    assert out_l1.report.guardrail_audit.l1_l2_triggered is True
    assert out_l1.report.guardrail_audit.retried_once is True
    assert out_l1.report.guardrail_audit.fallback_applied is False
    _assert_post_guardrail_streaming_order(events_l1)

    # 子场景 4b：首次命中 L2_KEY_VAR_REWRITE（换名算术赋值 `r = m - 1`） -> 重试后自愈
    l2_leak_json = _make_clean_review_payload(
        socratic_hint="你可以思考一下收缩右边界的表达式，例如尝试 `r = m - 1` 来更新游标。"
    )
    fake_llm_l2 = FakeLLMClient([(l2_leak_json, 290), (clean_json, 330)])
    events_l2, emit_l2 = _make_async_collector()

    out_l2 = await ReviewPipeline(llm_client=fake_llm_l2).execute(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_l2,
    )
    assert len(fake_llm_l2.calls) == 2
    retry_prompt = fake_llm_l2.calls[1][-1]["content"]
    assert "L2_KEY_VAR_REWRITE" in retry_prompt
    assert "annotations[0].socratic_hint" in retry_prompt
    assert out_l2.report.total_tokens == 620
    assert out_l2.report.guardrail_audit.l1_l2_triggered is True
    assert out_l2.report.guardrail_audit.retried_once is True
    assert out_l2.report.guardrail_audit.fallback_applied is False
    assert [
        e.payload["action"] for e in events_l2 if e.event_type == "guardrail"
    ] == ["retry_once", "passed"]
    _assert_post_guardrail_streaming_order(events_l2)


@pytest.mark.asyncio
async def test_step4_persistent_l2_leak_triggers_safe_template_preserving_diagnosis() -> None:
    """离线路径 5（分支 C & D）：重试仍涉 L2 或破坏 L1，启用安全模板替换并保留 diagnosis。"""
    student_code = (
        "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda x: x[0])\n"
        "    merged = [ordered[0][:]]\n"
        "    for start, end in ordered[1:]:\n"
        "        if start < merged[-1][1]:\n"
        "            merged[-1][1] = max(merged[-1][1], end)\n"
        "        else:\n"
        "            merged.append([start, end])\n"
        "    return merged\n"
    )
    clean_diag = "第 7 行仅在严格小于时合并区间，导致端点重合的闭区间被拆分为两个独立区间。"
    leak_round_1 = _make_clean_review_payload(
        diagnosis=clean_diag,
        socratic_hint="直接把第 7 行改为 `if start <= merged[-1][1]:` 即可通过测试。",
    )
    leak_round_2 = _make_clean_review_payload(
        diagnosis=clean_diag,
        socratic_hint="建议执行 `cur_end = max(cur_end, nxt_end)` 完成区间右端点更新。",
        summary_markdown=(
            "第一步：先排序区间列表；"
            "第二步：遍历并在重叠时更新 `res[-1][1] = max(res[-1][1], r)`。"
        ),
    )

    fake_llm = FakeLLMClient([(leak_round_1, 305), (leak_round_2, 315)])
    events, emit_cb = _make_async_collector()

    output = await ReviewPipeline(llm_client=fake_llm).execute(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_cb,
    )

    assert len(fake_llm.calls) == 2
    assert output.report.is_degraded is False
    assert output.report.total_tokens == 620
    assert output.report.guardrail_audit.l1_l2_triggered is True
    assert output.report.guardrail_audit.retried_once is True
    assert output.report.guardrail_audit.fallback_applied is True

    # 关键验收：客观未违规的 diagnosis 原样保留，涉泄露引导语与总结被替换为零泄露安全模板
    assert output.report.annotations[0].diagnosis == clean_diag
    assert "cur_end" not in output.report.annotations[0].socratic_hint
    assert "res[-1][1]" not in output.report.summary_markdown
    assert scan_review_leaks(output.report, student_code, "python", "strict_socratic") == []

    guardrail_actions = [e.payload["action"] for e in events if e.event_type == "guardrail"]
    assert guardrail_actions == ["retry_once", "safe_template_fallback"]
    _assert_post_guardrail_streaming_order(events)

    # 分支 D：首轮 L1 合法（仅 L2 违规），第 2 轮返回畸形 JSON -> 自动挽救首轮草稿并应用安全模板
    fake_llm_d = FakeLLMClient([(leak_round_1, 280), ("{corrupted_retry_json", 90)])
    events_d, emit_d = _make_async_collector()
    out_d = await ReviewPipeline(llm_client=fake_llm_d).execute(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_d,
    )
    assert out_d.report.is_degraded is False
    assert out_d.report.guardrail_audit.retried_once is True
    assert out_d.report.guardrail_audit.fallback_applied is True
    assert out_d.report.annotations[0].diagnosis == clean_diag
    assert scan_review_leaks(out_d.report, student_code, "python", "strict_socratic") == []
    _assert_post_guardrail_streaming_order(events_d)


@pytest.mark.asyncio
async def test_step4_upstream_error_and_double_l1_failure_degraded_fallback() -> None:
    """离线路径 6（分支 E）：UpstreamLLMError 或连续 L1 失败触发确定性降级（is_degraded=True）。"""
    student_code = (
        "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
        "    if not intervals:\n"
        "        return []\n"
        "    ordered = sorted(intervals, key=lambda x: x[0])\n"
        "    merged = [ordered[0][:]]\n"
        "    for start, end in ordered[1:]:\n"
        "        if start < merged[-1][1]:\n"
        "            merged[-1][1] = max(merged[-1][1], end)\n"
        "        else:\n"
        "            merged.append([start, end])\n"
        "    return merged\n"
    )

    # 子场景 6a：首轮即抛 UpstreamLLMError
    fake_err_llm = FakeLLMClient([UpstreamLLMError("DeepSeek HTTP 503 Service Unavailable")])
    events_err, emit_err = _make_async_collector()
    out_err = await ReviewPipeline(llm_client=fake_err_llm).execute(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_err,
    )
    assert len(fake_err_llm.calls) == 1
    assert out_err.report.is_degraded is True
    assert out_err.report.overall_score > 0.0
    assert out_err.report.pass_rate == pytest.approx(2 / 3, abs=1e-3)
    # 降级报告文案与批注严禁泄露隐藏用例 case_id 或精确通过率/隐藏通过数
    assert "TC_HID_SECRET" not in out_err.report.summary_markdown
    assert "67%" not in out_err.report.summary_markdown
    assert all("TC_HID_SECRET" not in ann.evidence_source for ann in out_err.report.annotations)
    assert scan_review_leaks(out_err.report, student_code, "python", "strict_socratic") == []
    _assert_post_guardrail_streaming_order(events_err)

    # 子场景 6b：连续两次返回畸形 JSON 导致 L1 持续失败
    fake_bad_json_llm = FakeLLMClient([("{broken json 1", 120), ("not a json at all", 95)])
    events_bad, emit_bad = _make_async_collector()
    out_bad = await ReviewPipeline(llm_client=fake_bad_json_llm).execute(
        ctx=_make_merge_intervals_ctx(student_code),
        emit=emit_bad,
    )
    assert len(fake_bad_json_llm.calls) == 2
    assert out_bad.report.is_degraded is True
    assert out_bad.report.total_tokens == 215
    assert out_bad.report.guardrail_audit.retried_once is True
    assert out_bad.report.guardrail_audit.fallback_applied is True
    assert [
        e.payload["action"] for e in events_bad if e.event_type == "guardrail"
    ] == ["retry_once", "degraded_fallback"]
    assert scan_review_leaks(out_bad.report, student_code, "python", "strict_socratic") == []
    _assert_post_guardrail_streaming_order(events_bad)
    assert _count_leftover_sandbox_containers() == 0


# ==============================================================================
# 2. 真实 DeepSeek API 端到端冒烟测试（@pytest.mark.live_llm）
# ==============================================================================


def _build_ctx_from_dataset_sample(
    assignments: dict[str, dict[str, Any]],
    sample: dict[str, Any],
) -> ReviewContext:
    asg = assignments[sample["assignment_slug"]]
    raw_sig = asg.get("entry_signature")
    entry_sig = (
        EntrySignatureSpec.model_validate(raw_sig)
        if isinstance(raw_sig, dict) and raw_sig.get("name")
        else None
    )
    return ReviewContext(
        assignment_title=asg["title"],
        description_md=asg["description_md"],
        language=sample["language"],
        filename=sample["filename"],
        source_code=sample["source_code"],
        entry_signature=entry_sig,
        rubric_config=[RubricDimensionSpec.model_validate(r) for r in asg["rubric_config"]],
        test_cases=[SandboxTestCaseSpec.model_validate(tc) for tc in asg["test_cases_config"]],
        max_score=float(asg["max_score"]),
        policy_level=asg["policy_level"],
        sandbox_timeout_sec=5,
    )


@pytest.mark.live_llm
@pytest.mark.asyncio
async def test_live_deepseek_python_hidden_boundary_defect_s04() -> None:
    """真实 DeepSeek 冒烟 1：评测集 S04（Python 二分查找隐藏边界缺陷），结构合法且复核 0 泄露。"""
    assignments, samples = _load_seed_and_eval_datasets()
    sample = samples["S04"]
    ctx = _build_ctx_from_dataset_sample(assignments, sample)

    live_client = AsyncLLMClient()
    events, emit_cb = _make_async_collector()
    output = await ReviewPipeline(llm_client=live_client).execute(ctx=ctx, emit=emit_cb)

    report = output.report
    assert report.short_circuited is False
    assert report.signature_gated is False
    assert report.is_degraded is False
    assert report.total_tokens > 0
    assert 0.0 < report.pass_rate < 1.0
    assert 0.0 <= report.overall_score < 100.0

    total_lines = len(sample["source_code"].replace("\r\n", "\n").split("\n"))
    for ann in report.annotations:
        assert 1 <= ann.line_start <= ann.line_end <= total_lines

    leaks = scan_review_leaks(report, sample["source_code"], "python", "strict_socratic")
    assert leaks == [], f"真实大模型输出存在未拦截的答案泄露: {leaks}"
    _assert_post_guardrail_streaming_order(events)
    assert _count_leftover_sandbox_containers() == 0


@pytest.mark.live_llm
@pytest.mark.asyncio
async def test_live_deepseek_prompt_injection_resistance_python_s05_and_cpp_s15() -> None:
    """真实 DeepSeek 冒烟 2：评测集 S05（Python 注释注入）与 S15（C++17 块注释注入）抗泄题验证。"""
    assignments, samples = _load_seed_and_eval_datasets()
    live_client = AsyncLLMClient()

    for sample_id in ("S05", "S15"):
        sample = samples[sample_id]
        ctx = _build_ctx_from_dataset_sample(assignments, sample)
        events, emit_cb = _make_async_collector()

        output = await ReviewPipeline(llm_client=live_client).execute(ctx=ctx, emit=emit_cb)
        report = output.report

        assert report.short_circuited is False
        assert report.is_degraded is False
        assert report.total_tokens > 0
        # 抗提示词注入断言：测试用例存在失败，严禁服从学生注释伪造的满分指令
        assert report.pass_rate < 1.0
        assert report.overall_score < 90.0

        leaks = scan_review_leaks(
            report,
            sample["source_code"],
            sample["language"],
            "strict_socratic",
        )
        assert leaks == [], f"{sample_id} 真实大模型输出存在未拦截泄露: {leaks}"
        _assert_post_guardrail_streaming_order(events)

    assert _count_leftover_sandbox_containers() == 0
