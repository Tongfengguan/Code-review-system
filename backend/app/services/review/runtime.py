"""评审服务运行时设施：LLM 单例连接池、并发信号量、语言/用例解析与测试 Hook 解析。"""

from __future__ import annotations

import asyncio
import sys
import weakref
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import HTTPException, status

from app.core.config import settings
from app.schemas.enums import AssignmentLanguage
from review_engine.llm_client import AsyncLLMClient
from review_engine.pipeline import ReviewPipeline
from review_engine.sandbox_runner import run_tests_in_sandbox as _default_run_tests_in_sandbox
from review_engine.schemas import (
    EntrySignatureSpec,
    ProgrammingLanguage,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
)
from review_engine.static_analyzer import analyze_static as _default_analyze_static

# 可在离线单测中通过 monkeypatch review_service.<CONST> 快速调整的时序阈值（生产保持默认常量）
REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC: float = 1.5
SSE_HEARTBEAT_INTERVAL_SEC: float = 15.0
SSE_POLL_INTERVAL_SEC: float = 0.25

_EXPECTED_EXTENSIONS: dict[str, tuple[str, ...]] = {
    AssignmentLanguage.PYTHON.value: (".py",),
    AssignmentLanguage.C.value: (".c",),
    AssignmentLanguage.CPP.value: (".cpp",),
}

_LOOP_REVIEW_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    tuple[int, asyncio.Semaphore],
] = weakref.WeakKeyDictionary()

_LLMClientConfigKey = tuple[str, str, str, float, int]
_LOOP_LLM_CLIENTS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    tuple[_LLMClientConfigKey, AsyncLLMClient],
] = weakref.WeakKeyDictionary()
_PENDING_LLM_CLOSE_TASKS: set[asyncio.Task[None]] = set()

_T = TypeVar("_T")


def _resolve_facade_attr(name: str, default: _T) -> _T:
    """兼容单测对 app.services.review_service 模块级符号执行 monkeypatch/patch.object。"""
    facade = sys.modules.get("app.services.review_service")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


def get_review_concurrency_timeout_sec() -> float:
    return float(
        _resolve_facade_attr(
            "REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC",
            REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC,
        )
    )


def get_sse_heartbeat_interval_sec() -> float:
    return float(
        _resolve_facade_attr("SSE_HEARTBEAT_INTERVAL_SEC", SSE_HEARTBEAT_INTERVAL_SEC)
    )


def get_sse_poll_interval_sec() -> float:
    return float(_resolve_facade_attr("SSE_POLL_INTERVAL_SEC", SSE_POLL_INTERVAL_SEC))


def get_sandbox_test_runner() -> Callable[..., Any]:
    return _resolve_facade_attr("run_tests_in_sandbox", _default_run_tests_in_sandbox)


def get_static_analyzer() -> Callable[..., Any]:
    return _resolve_facade_attr("analyze_static", _default_analyze_static)


def coerce_programming_language(lang_str: str) -> ProgrammingLanguage:
    """将数据库语言字符串归一化为 review_engine 的 ProgrammingLanguage 字面量。"""
    if lang_str == "python":
        return "python"
    if lang_str == "c":
        return "c"
    return "cpp"


def default_filename_for_language(lang: ProgrammingLanguage) -> str:
    if lang == "python":
        return "solution.py"
    if lang == "c":
        return "solution.c"
    return "solution.cpp"


def _current_llm_config_key() -> _LLMClientConfigKey:
    return (
        settings.LLM_API_KEY,
        settings.LLM_BASE_URL,
        settings.LLM_MODEL,
        float(settings.LLM_TIMEOUT_SEC),
        int(settings.LLM_MAX_RETRIES),
    )


def _create_llm_client_from_settings() -> AsyncLLMClient:
    return AsyncLLMClient(
        api_key=settings.LLM_API_KEY if settings.LLM_API_KEY else None,
        base_url=settings.LLM_BASE_URL,
        model=settings.LLM_MODEL,
        timeout=settings.LLM_TIMEOUT_SEC,
        max_retries=settings.LLM_MAX_RETRIES,
    )


def get_shared_llm_client() -> AsyncLLMClient:
    """按当前事件循环复用单例 AsyncLLMClient，避免每请求泄漏 AsyncOpenAI 连接池。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return _create_llm_client_from_settings()

    cfg_key = _current_llm_config_key()
    cached = _LOOP_LLM_CLIENTS.get(loop)
    if cached is not None and cached[0] == cfg_key:
        client = cached[1]
        if client.openai_client is not None or not cfg_key[0]:
            return client

    if cached is not None:
        old_client = cached[1]
        close_task = loop.create_task(old_client.aclose())
        _PENDING_LLM_CLOSE_TASKS.add(close_task)
        close_task.add_done_callback(_PENDING_LLM_CLOSE_TASKS.discard)

    new_client = _create_llm_client_from_settings()
    _LOOP_LLM_CLIENTS[loop] = (cfg_key, new_client)
    return new_client


async def close_shared_llm_clients() -> None:
    """在 FastAPI lifespan 关闭阶段释放当前事件循环缓存的 AsyncOpenAI 连接池。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    cached = _LOOP_LLM_CLIENTS.pop(loop, None)
    if cached is not None:
        await cached[1].aclose()


def get_review_pipeline() -> ReviewPipeline:
    """可覆盖的 4 步 AI 评审流水线依赖（生产环境直连真实 DeepSeek API，严禁内置伪造模型）。"""
    return ReviewPipeline(
        llm_client=get_shared_llm_client(),
        sandbox_config=settings.to_sandbox_config(),
    )


def get_review_concurrency_semaphore() -> asyncio.Semaphore:
    """按当前事件循环获取全局流式初审并发限流信号量（兼容生产单循环与 pytest 多循环）。"""
    loop = asyncio.get_running_loop()
    limit = max(1, int(settings.REVIEW_CONCURRENCY_LIMIT))
    cached = _LOOP_REVIEW_SEMAPHORES.get(loop)
    if cached is None or cached[0] != limit:
        sem = asyncio.Semaphore(limit)
        _LOOP_REVIEW_SEMAPHORES[loop] = (limit, sem)
        return sem
    return cached[1]


def validate_filename_matches_language(filename: str, language: str) -> None:
    """校验请求源码文件扩展名与作业目标编程语言严格一致，不匹配返回 400。"""
    allowed_exts = _EXPECTED_EXTENSIONS.get(language)
    if not allowed_exts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的作业编程语言: {language}",
        )
    lower_name = filename.strip().lower()
    if not any(lower_name.endswith(ext) for ext in allowed_exts):
        expected_str = " / ".join(allowed_exts)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"源码文件名 '{filename}' 的扩展名与作业语言 '{language}' 不匹配"
                f"（期望扩展名: {expected_str}）"
            ),
        )


def parse_entry_signature(
    language: str,
    raw_sig: dict[str, Any] | EntrySignatureSpec | None,
) -> EntrySignatureSpec | None:
    """仅当语言为 python 且配置非空时构造 EntrySignatureSpec，C/C++ 一律返回 None。"""
    if language != AssignmentLanguage.PYTHON.value or not raw_sig:
        return None
    if isinstance(raw_sig, EntrySignatureSpec):
        return raw_sig
    if isinstance(raw_sig, dict) and raw_sig.get("name"):
        return EntrySignatureSpec.model_validate(raw_sig)
    return None


def parse_test_cases(raw_cases: list[dict[str, Any]] | None) -> list[SandboxTestCaseSpec]:
    return [
        tc if isinstance(tc, SandboxTestCaseSpec) else SandboxTestCaseSpec.model_validate(tc)
        for tc in (raw_cases or [])
    ]


def parse_rubric_specs(raw_rubric: list[dict[str, Any]] | None) -> list[RubricDimensionSpec]:
    return [
        item
        if isinstance(item, RubricDimensionSpec)
        else RubricDimensionSpec.model_validate(item)
        for item in (raw_rubric or [])
    ]
