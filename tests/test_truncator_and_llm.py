"""truncator.py 与 llm_client.py 确定性离线单元测试（零真实网络请求）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import openai
import pytest
from pydantic import ValidationError

from review_engine.llm_client import (
    AsyncLLMClient,
    extract_json_object,
    parse_and_validate_review,
)
from review_engine.schemas import ReviewResultSchema, UpstreamLLMError
from review_engine.truncator import format_numbered_source, truncate_head_tail


def _build_valid_review_dict() -> dict:
    return {
        "overall_score": 75.0,
        "pass_rate": 0.75,
        "rubric_scores": [
            {
                "item_id": "correctness",
                "title": "功能正确性",
                "max_score": 60.0,
                "awarded_score": 45.0,
                "rationale": "公开用例通过，隐藏边界用例未通过",
            },
            {
                "item_id": "quality",
                "title": "代码规范",
                "max_score": 40.0,
                "awarded_score": 30.0,
                "rationale": "结构清晰",
            },
        ],
        "annotations": [
            {
                "annotation_id": "ann-1",
                "line_start": 4,
                "line_end": 5,
                "col_start": 1,
                "col_end": 20,
                "severity": "warning",
                "category": "logic",
                "rubric_item_id": "correctness",
                "evidence_source": "test:TC_HIDDEN_1",
                "title": "区间收缩边界未覆盖相等情形",
                "diagnosis": (
                    "第 4~5 行在目标值等于中点元素时的分支流向与题目查找左边界要求不一致。"
                ),
                "socratic_hint": (
                    "请思考当数组中存在重复目标元素时，"
                    "命中相等分支后左右指针应如何移动才能继续向左逼近？"
                ),
                "minimal_fix": None,
            }
        ],
        "summary_markdown": "整体思路接近正确，建议重点检查重复元素场景下的二分收缩边界。",
    }


def _mock_chat_response(content: str | None, total_tokens: int = 328) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(total_tokens=total_tokens),
    )


def _make_httpx_response(status_code: int) -> httpx.Response:
    req = httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    return httpx.Response(status_code=status_code, request=req)


# ==============================================================================
# 1. truncate_head_tail 与 format_numbered_source 测试
# ==============================================================================


def test_truncate_head_tail_50k_recursion_stack() -> None:
    """50,000+ 字符死递归堆栈：精确保留头 600 + 尾 450 字符及准确截断字符数。"""
    entry_header = (
        "Traceback (most recent call last):\n"
        '  File "solution.py", line 18, in <module>\n'
        "    ans = dfs(0)\n"
    )
    repeated_frame = '  File "solution.py", line 9, in dfs\n    return dfs(depth + 1)\n'
    crash_footer = (
        '  File "solution.py", line 9, in dfs\n'
        "    return dfs(depth + 1)\n"
        "RecursionError: maximum recursion depth exceeded in comparison\n"
    )

    repeat_count = (52_000 // len(repeated_frame)) + 1
    huge_trace = entry_header + (repeated_frame * repeat_count) + crash_footer
    assert len(huge_trace) > 50_000

    result = truncate_head_tail(huge_trace, head=600, tail=450)
    expected_dropped = len(huge_trace) - 600 - 450
    expected_marker = f"\n... [已截断 {expected_dropped} 字符，仅保留首尾关键信息] ...\n"

    assert expected_marker in result
    assert result.startswith(huge_trace[:600])
    assert result.endswith(huge_trace[-450:])
    assert "Traceback (most recent call last):" in result
    assert "RecursionError: maximum recursion depth exceeded" in result
    assert len(result) == 600 + len(expected_marker) + 450


def test_truncate_head_tail_boundaries_and_crlf() -> None:
    """验证 CRLF 归一化、阈值边界、tail=0 无 [-0:] 切片缺陷及负数参数校验。"""
    assert truncate_head_tail("") == ""

    crlf_short = "line1\r\nline2\r\nline3"
    assert truncate_head_tail(crlf_short, head=600, tail=450) == "line1\nline2\nline3"

    exact_1050 = "A" * 600 + "B" * 450
    assert truncate_head_tail(exact_1050, head=600, tail=450) == exact_1050

    over_by_one = "A" * 600 + "X" + "B" * 450
    truncated_one = truncate_head_tail(over_by_one, head=600, tail=450)
    assert "[已截断 1 字符，仅保留首尾关键信息]" in truncated_one
    assert truncated_one.startswith("A" * 600)
    assert truncated_one.endswith("B" * 450)

    # tail=0 时绝不能因为 text[-0:] 把全文拼回尾部
    head_only = truncate_head_tail("H" * 10 + "T" * 20, head=10, tail=0)
    assert head_only == "H" * 10 + "\n... [已截断 20 字符，仅保留首尾关键信息] ...\n"

    with pytest.raises(ValueError):
        truncate_head_tail("abc", head=-1, tail=10)
    with pytest.raises(ValueError):
        truncate_head_tail("abc", head=10, tail=-5)


def test_format_numbered_source() -> None:
    src = "def add(a, b):\r\n    return a + b"
    numbered = format_numbered_source(src)
    assert numbered == "L001: def add(a, b):\nL002:     return a + b"


# ==============================================================================
# 2. AsyncLLMClient 与 JSON 提取校验离线单测
# ==============================================================================


def test_async_llm_client_enforces_sdk_max_retries_zero(tmp_path) -> None:
    """强制验证底层 AsyncOpenAI 实例 max_retries=0 且支持 .env 轻量读取。"""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_API_KEY=sk-from-dotenv\n"
        "LLM_BASE_URL=https://api.deepseek.com\n"
        "LLM_MODEL=deepseek-chat\n"
        "LLM_TIMEOUT_SEC=25.0\n"
        "LLM_MAX_RETRIES=3\n",
        encoding="utf-8",
    )

    with patch.dict("os.environ", {}, clear=True):
        with patch("review_engine.llm_client.AsyncOpenAI") as mock_sdk_cls:
            sdk_instance = MagicMock()
            mock_sdk_cls.return_value = sdk_instance
            client = AsyncLLMClient(env_file=env_file)

            mock_sdk_cls.assert_called_once_with(
                api_key="sk-from-dotenv",
                base_url="https://api.deepseek.com",
                max_retries=0,
                timeout=25.0,
            )
            assert client.max_retries == 3
            assert client.openai_client is sdk_instance

    real_wrapper = AsyncLLMClient(api_key="sk-unit-test-key")
    assert real_wrapper.openai_client is not None
    assert real_wrapper.openai_client.max_retries == 0


async def test_missing_api_key_raises_upstream_llm_error(tmp_path) -> None:
    empty_env = tmp_path / ".env"
    empty_env.write_text("LLM_API_KEY=填入你的API_KEY\n", encoding="utf-8")
    with patch.dict("os.environ", {}, clear=True):
        client = AsyncLLMClient(env_file=empty_env)
        with pytest.raises(UpstreamLLMError, match="LLM_API_KEY"):
            await client.complete_json([{"role": "user", "content": "输出 json"}])


async def test_json_keyword_injection_and_markdown_fence_stripping() -> None:
    """验证 Prompt 不含 'json' 时自动补齐以满足 DeepSeek 校验，且正确剥离 ```json 围栏。"""
    payload_dict = _build_valid_review_dict()
    fenced_content = f"```json\n{json.dumps(payload_dict, ensure_ascii=False, indent=2)}\n```"
    assert extract_json_object(fenced_content).startswith("{")

    mock_create = AsyncMock(return_value=_mock_chat_response(fenced_content, total_tokens=412))
    fake_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )

    client = AsyncLLMClient(openai_client=fake_openai)  # type: ignore[arg-type]
    original_messages = [
        {"role": "system", "content": "你是严谨的课程代码助教。"},
        {"role": "user", "content": "请评审以下代码并给出结构化结果。"},
    ]

    review, tokens = await client.generate_structured_review(
        messages=original_messages,
        validation_context={"total_lines": 15, "strict_evidence_lines": {2, 4}},
    )

    assert tokens == 412
    assert isinstance(review, ReviewResultSchema)
    assert review.overall_score == 75.0
    assert review.total_tokens == 412
    # 调用方原始列表未被原地篡改
    assert "json" not in original_messages[0]["content"].lower()

    called_kwargs = mock_create.await_args.kwargs
    assert called_kwargs["response_format"] == {"type": "json_object"}
    sent_messages = called_kwargs["messages"]
    assert any("json" in m["content"].lower() for m in sent_messages)


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: openai.RateLimitError(
            "429 Too Many Requests",
            response=_make_httpx_response(429),
            body={"error": {"message": "rate limit"}},
        ),
        lambda: openai.InternalServerError(
            "503 Service Unavailable",
            response=_make_httpx_response(503),
            body={"error": {"message": "overloaded"}},
        ),
        lambda: openai.APITimeoutError(
            request=httpx.Request("POST", "https://api.deepseek.com/chat/completions")
        ),
    ],
)
async def test_transient_errors_full_jitter_backoff_then_upstream_error(exc_factory) -> None:
    """验证 OpenAI max_retries 惯例：max_retries=3 对 429/503/Timeout 执行 1 首调 + 3 重试。"""
    recorded_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    mock_create = AsyncMock(
        side_effect=[exc_factory(), exc_factory(), exc_factory(), exc_factory()]
    )
    fake_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )
    client = AsyncLLMClient(
        openai_client=fake_openai,  # type: ignore[arg-type]
        max_retries=3,
        sleep_fn=fake_sleep,
    )

    with pytest.raises(UpstreamLLMError):
        await client.complete_json([{"role": "user", "content": "请返回 json"}])

    assert mock_create.await_count == 4
    assert len(recorded_delays) == 3
    assert 0.0 <= recorded_delays[0] <= 1.0
    assert 0.0 <= recorded_delays[1] <= 2.0
    assert 0.0 <= recorded_delays[2] <= 4.0


async def test_max_retries_zero_openai_convention_and_negative_rejected() -> None:
    """验证 OpenAI 惯例：max_retries=0 表示不重试（仅尝试 1 次），负数抛出 ValueError。"""
    sleep_mock = AsyncMock()
    timeout_err = openai.APITimeoutError(
        request=httpx.Request("POST", "https://api.deepseek.com/chat/completions")
    )
    mock_create = AsyncMock(side_effect=[timeout_err])
    fake_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )
    client = AsyncLLMClient(
        openai_client=fake_openai,  # type: ignore[arg-type]
        max_retries=0,
        sleep_fn=sleep_mock,
    )
    assert client.max_retries == 0
    with pytest.raises(UpstreamLLMError, match="第 1/1 次尝试"):
        await client.complete_json([{"role": "user", "content": "请返回 json"}])
    assert mock_create.await_count == 1
    sleep_mock.assert_not_awaited()

    with pytest.raises(ValueError, match="max_retries"):
        AsyncLLMClient(openai_client=fake_openai, max_retries=-1)  # type: ignore[arg-type]


async def test_rate_limit_429_recovers_on_second_attempt() -> None:
    """验证首次 HTTP 429 限流后第 2 次请求成功恢复。"""
    recorded_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded_delays.append(delay)

    rate_err = openai.RateLimitError(
        "429 rate limited",
        response=_make_httpx_response(429),
        body=None,
    )
    valid_json = json.dumps(_build_valid_review_dict(), ensure_ascii=False)
    mock_create = AsyncMock(
        side_effect=[rate_err, _mock_chat_response(valid_json, total_tokens=290)]
    )
    fake_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )
    client = AsyncLLMClient(
        openai_client=fake_openai,  # type: ignore[arg-type]
        max_retries=3,
        sleep_fn=fake_sleep,
    )

    review, tokens = await client.generate_structured_review(
        messages=[{"role": "user", "content": "请输出 json 评审"}],
        validation_context={"total_lines": 10},
    )

    assert mock_create.await_count == 2
    assert len(recorded_delays) == 1
    assert 0.0 <= recorded_delays[0] <= 1.0
    assert tokens == 290
    assert review.overall_score == 75.0


async def test_auth_401_does_not_retry_and_raises_upstream_error() -> None:
    """鉴权失败 (401) 属于不可恢复错误，不应退避重试，立即抛 UpstreamLLMError。"""
    sleep_mock = AsyncMock()
    auth_err = openai.AuthenticationError(
        "401 Unauthorized",
        response=_make_httpx_response(401),
        body=None,
    )
    mock_create = AsyncMock(side_effect=auth_err)
    fake_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create))
    )
    client = AsyncLLMClient(
        openai_client=fake_openai,  # type: ignore[arg-type]
        max_retries=3,
        sleep_fn=sleep_mock,
    )

    with pytest.raises(UpstreamLLMError):
        await client.complete_json([{"role": "user", "content": "返回 json"}])

    assert mock_create.await_count == 1
    sleep_mock.assert_not_awaited()


async def test_malformed_json_and_l1_error_separated_from_upstream_error() -> None:
    """HTTP 200 返回畸形 JSON 或 L1 越界时不触发网络重试，
    严格抛出 JSONDecodeError / ValidationError。
    """
    sleep_mock = AsyncMock()

    # 1. 畸形 JSON -> json.JSONDecodeError (非 UpstreamLLMError)，仅请求 1 次
    mock_create_bad_json = AsyncMock(
        return_value=_mock_chat_response("```json\n{\"overall_score\": 80, broken\n```", 120)
    )
    client_bad_json = AsyncLLMClient(
        openai_client=SimpleNamespace(  # type: ignore[arg-type]
            chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create_bad_json))
        ),
        max_retries=3,
        sleep_fn=sleep_mock,
    )
    with pytest.raises(json.JSONDecodeError):
        await client_bad_json.generate_structured_review(
            messages=[{"role": "user", "content": "json"}]
        )
    assert mock_create_bad_json.await_count == 1
    sleep_mock.assert_not_awaited()

    # 2. 合法 JSON 但行号越界 (L1_LINE_OOB) -> pydantic.ValidationError，仅请求 1 次
    oob_payload = _build_valid_review_dict()
    oob_payload["annotations"][0]["line_end"] = 99
    mock_create_oob = AsyncMock(
        return_value=_mock_chat_response(json.dumps(oob_payload, ensure_ascii=False), 210)
    )
    client_oob = AsyncLLMClient(
        openai_client=SimpleNamespace(  # type: ignore[arg-type]
            chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create_oob))
        ),
        max_retries=3,
        sleep_fn=sleep_mock,
    )
    with pytest.raises(ValidationError) as exc_info:
        await client_oob.generate_structured_review(
            messages=[{"role": "user", "content": "json"}],
            validation_context={"total_lines": 10},
        )
    assert "L1_LINE_OOB" in str(exc_info.value)
    assert mock_create_oob.await_count == 1
    sleep_mock.assert_not_awaited()

    # 独立校验辅助函数同样满足异常契约
    with pytest.raises(json.JSONDecodeError):
        parse_and_validate_review("{not_json")


async def test_async_llm_client_aclose_and_shared_pool_reuse() -> None:
    """验证 AsyncLLMClient 异步上下文关闭行为，以及服务层同循环单例复用与释放。"""
    from app.services.review_service import close_shared_llm_clients, get_review_pipeline

    # 1. 内部自建客户端支持 async with / aclose() 优雅释放
    owned_sdk = MagicMock()
    owned_sdk.close = AsyncMock()
    with patch("review_engine.llm_client.AsyncOpenAI", return_value=owned_sdk):
        async with AsyncLLMClient(api_key="sk-owned-close-test") as client:
            assert client.openai_client is owned_sdk
        owned_sdk.close.assert_awaited_once()
        assert client.openai_client is None

    # 2. 外部注入客户端不应被 AsyncLLMClient.aclose() 关闭
    injected_sdk = MagicMock()
    injected_sdk.close = AsyncMock()
    injected_wrapper = AsyncLLMClient(openai_client=injected_sdk)
    await injected_wrapper.aclose()
    injected_sdk.close.assert_not_awaited()

    # 3. 同一事件循环下 get_review_pipeline() 复用同一个 AsyncLLMClient 并在关闭时释放
    pooled_sdk = MagicMock()
    pooled_sdk.close = AsyncMock()
    await close_shared_llm_clients()
    with (
        patch("app.services.review_service.settings.LLM_API_KEY", "sk-shared-pool-key"),
        patch("review_engine.llm_client.AsyncOpenAI", return_value=pooled_sdk) as mock_cls,
    ):
        p1 = get_review_pipeline()
        p2 = get_review_pipeline()
        assert p1.llm_client is p2.llm_client
        mock_cls.assert_called_once()
        await close_shared_llm_clients()
        pooled_sdk.close.assert_awaited_once()
