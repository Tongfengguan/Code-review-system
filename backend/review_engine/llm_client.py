"""Step 3 & Step 4 真实 DeepSeek（OpenAI 兼容接口）异步结构化评审客户端。

模块边界红线：
1. 严禁导入 fastapi、sqlalchemy 或 app 下任何模块；
2. 生产代码 100% 面向真实 DeepSeek OpenAI 兼容 API，严禁内置伪造评审结果的 MockLLMProvider；
3. 强制关闭 AsyncOpenAI SDK 默认重试（max_retries=0），由外层遵循 OpenAI 惯例执行最多
   max_retries 次 Full Jitter 退避重试（0=不重试仅请求 1 次，3=至多重试 3 次即 4 次尝试）。
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import openai
from openai import AsyncOpenAI

from review_engine.schemas import ReviewResultSchema, UpstreamLLMError

DEFAULT_LLM_BASE_URL = "https://api.deepseek.com"
DEFAULT_LLM_MODEL = "deepseek-chat"
DEFAULT_LLM_TIMEOUT_SEC = 25.0
DEFAULT_LLM_MAX_RETRIES = 3

_API_KEY_PLACEHOLDERS = frozenset({"", "填入你的API_KEY", "your_api_key_here", "replace_me"})
_FENCED_JSON_RE = re.compile(r"```(?:json)?[ \t]*\r?\n?(.*?)\r?\n?```", re.DOTALL | re.IGNORECASE)


def _load_dotenv_fallback(env_file: str | Path | None = None) -> dict[str, str]:
    """零第三方依赖的轻量 .env 键值读取器，作为未注入进程环境变量时的兜底配置源。"""
    candidates: list[Path] = []
    if env_file is not None:
        candidates.append(Path(env_file))
    else:
        repo_root = Path(__file__).resolve().parents[2]
        candidates.extend(
            [
                repo_root / ".env",
                Path.cwd() / ".env",
                Path.cwd().parent / ".env",
            ]
        )

    for path in candidates:
        if not path.is_file():
            continue
        parsed: dict[str, str] = {}
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                parsed[key] = val
        return parsed

    return {}


def extract_json_object(raw_text: str) -> str:
    """剥离大模型可能包裹的 Markdown ```json ... ``` 围栏与首尾空白。"""
    stripped = raw_text.strip()
    if not stripped:
        return ""

    # 已是裸 JSON 对象：字符串值内部可能含 ```python 代码块（典型泄题输出），
    # 此时绝不能按围栏截取，否则会误把内层代码当 JSON，导致绕过 L2 泄露检测直接降级。
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped

    if stripped.startswith("```"):
        # 外层围栏：去掉首行 ```json 与末尾 ```，保留内部完整内容（兼容内层嵌套代码块）
        first_newline = stripped.find("\n")
        if first_newline != -1:
            inner = stripped[first_newline + 1 :].rstrip()
            if inner.endswith("```"):
                inner = inner[:-3]
            return inner.strip()
        match = _FENCED_JSON_RE.search(stripped)
        if match:
            return match.group(1).strip()

    match = _FENCED_JSON_RE.search(stripped)
    if match:
        return match.group(1).strip()

    return stripped


def parse_and_validate_review(
    raw_text: str,
    validation_context: dict[str, Any] | None = None,
) -> ReviewResultSchema:
    """剥离围栏后执行 JSON 解析与带上下文的 ReviewResultSchema L1 强校验。

    注意：畸形 JSON 原生抛出 ``json.JSONDecodeError``，结构/行号/总分越界原生抛出
    ``pydantic.ValidationError``，交由 Step 4 护栏层 ``parse_l1_errors`` 捕获并构造定向重试反馈。
    """
    cleaned = extract_json_object(raw_text)
    payload = json.loads(cleaned)
    return ReviewResultSchema.model_validate(payload, context=validation_context)


def _ensure_json_keyword_in_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """确保传入 DeepSeek json_object 模式的 messages 显式包含 'json' 字样（不区分大小写）。"""
    if not messages:
        raise UpstreamLLMError("调用大模型时 messages 列表不能为空")

    prepared = [{"role": str(m["role"]), "content": str(m.get("content", ""))} for m in messages]
    has_json_word = any("json" in m["content"].lower() for m in prepared)
    if has_json_word:
        return prepared

    suffix = "\n请严格输出合法的 JSON 对象（valid json object）。"
    if prepared[0]["role"] == "system":
        prepared[0]["content"] = f"{prepared[0]['content']}{suffix}"
    else:
        prepared.insert(
            0,
            {"role": "system", "content": "请严格输出合法的 JSON 对象（valid json object）。"},
        )
    return prepared


def _is_retryable_exception(exc: BaseException) -> bool:
    """判断异常是否属于瞬态可重试故障（超时、网络断连、HTTP 429 限流或 5xx 服务端错误）。"""
    if isinstance(
        exc,
        (
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.RateLimitError,
            openai.InternalServerError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True

    if isinstance(exc, openai.APIStatusError):
        return exc.status_code in (408, 429) or exc.status_code >= 500

    return False


class AsyncLLMClient:
    """面向 DeepSeek OpenAI 兼容接口的异步评审客户端（支持 Full Jitter 指数退避重试）。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        openai_client: AsyncOpenAI | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        env_file: str | Path | None = None,
    ) -> None:
        dotenv_cfg = _load_dotenv_fallback(env_file)

        def _cfg(key: str, default: str) -> str:
            val = os.environ.get(key)
            if val is not None and val.strip() != "":
                return val.strip()
            file_val = dotenv_cfg.get(key)
            if file_val is not None and file_val.strip() != "":
                return file_val.strip()
            return default

        resolved_key = (
            api_key.strip() if api_key is not None else _cfg("LLM_API_KEY", "")
        )
        self.api_key: str = resolved_key
        self.base_url: str = (
            base_url.strip() if base_url is not None else _cfg("LLM_BASE_URL", DEFAULT_LLM_BASE_URL)
        )
        self.model: str = (
            model.strip() if model is not None else _cfg("LLM_MODEL", DEFAULT_LLM_MODEL)
        )

        raw_timeout = (
            timeout
            if timeout is not None
            else float(_cfg("LLM_TIMEOUT_SEC", str(DEFAULT_LLM_TIMEOUT_SEC)))
        )
        raw_retries = (
            max_retries
            if max_retries is not None
            else int(_cfg("LLM_MAX_RETRIES", str(DEFAULT_LLM_MAX_RETRIES)))
        )
        if raw_timeout <= 0:
            raise ValueError("timeout 必须大于 0")
        if raw_retries < 0:
            raise ValueError("max_retries 不能小于 0")

        self.timeout: float = float(raw_timeout)
        self.max_retries: int = int(raw_retries)
        self._sleep_fn = sleep_fn

        self._owns_client: bool = False
        if openai_client is not None:
            self._client: AsyncOpenAI | None = openai_client
        elif self.api_key not in _API_KEY_PLACEHOLDERS:
            # 强制关闭 SDK 内置重试 (max_retries=0)，避免与外层退避重试叠加
            self._client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                max_retries=0,
                timeout=self.timeout,
            )
            self._owns_client = True
        else:
            self._client = None

    @property
    def openai_client(self) -> AsyncOpenAI | None:
        """暴露底层 AsyncOpenAI 实例（供测试校验 max_retries=0 等配置）。"""
        return self._client

    async def aclose(self) -> None:
        """显式关闭内部自建的 AsyncOpenAI 异步 HTTP 客户端以释放连接池（外部注入实例不关闭）。"""
        if self._owns_client and self._client is not None:
            client = self._client
            self._client = None
            self._owns_client = False
            await client.close()

    async def __aenter__(self) -> AsyncLLMClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
    ) -> tuple[str, int]:
        """调用 DeepSeek JSON 模式获取剥离围栏后的 JSON 字符串与本次消耗的 total_tokens。

        重试与异常语义（遵循 OpenAI SDK max_retries 惯例）：
        - 仅对超时、连接失败、HTTP 429 与 5xx 执行最多 ``self.max_retries`` 次失败后重试
          （共至多 ``1 + self.max_retries`` 次尝试；``max_retries=0`` 表示不重试仅尝试 1 次）；
        - 相邻尝试间采用 Full Jitter 退避 ``random.uniform(0, min(16.0, 1.0 * 2**(attempt - 1)))``；
        - 鉴权失败、配置缺失或重试耗尽统一抛出 ``UpstreamLLMError``。
        """
        if self._client is None:
            raise UpstreamLLMError(
                "未配置有效的 LLM_API_KEY，请在环境变量或仓库根目录 .env 中设置真实 DeepSeek 密钥"
            )

        prepared_messages = _ensure_json_keyword_in_messages(messages)
        last_exc: BaseException | None = None
        max_attempts = self.max_retries + 1

        for attempt in range(1, max_attempts + 1):
            try:
                response = await self._client.chat.completions.create(
                    model=self.model,
                    messages=prepared_messages,  # type: ignore[arg-type]
                    temperature=temperature,
                    response_format={"type": "json_object"},
                )
            except Exception as exc:
                last_exc = exc
                if _is_retryable_exception(exc) and attempt < max_attempts:
                    cap = min(16.0, 1.0 * (2 ** (attempt - 1)))
                    delay = random.uniform(0.0, cap)
                    await self._sleep_fn(delay)
                    continue
                raise UpstreamLLMError(
                    f"上游大模型请求失败（第 {attempt}/{max_attempts} 次尝试, "
                    f"{type(exc).__name__}）: {exc}"
                ) from exc

            choices = getattr(response, "choices", None)
            if not choices:
                raise UpstreamLLMError("上游大模型返回空的 choices 列表")

            message = getattr(choices[0], "message", None)
            raw_content = getattr(message, "content", None)
            if not isinstance(raw_content, str) or not raw_content.strip():
                raise UpstreamLLMError("上游大模型返回空的消息文本内容")

            usage = getattr(response, "usage", None)
            total_tokens = int(getattr(usage, "total_tokens", 0) or 0)
            return extract_json_object(raw_content), total_tokens

        raise UpstreamLLMError(
            f"上游大模型经 {max_attempts} 次尝试（重试 {self.max_retries} 次）后仍不可用: "
            f"{last_exc}"
        ) from last_exc

    async def generate_structured_review(
        self,
        messages: list[dict[str, str]],
        validation_context: dict[str, Any] | None = None,
        temperature: float = 0.2,
    ) -> tuple[ReviewResultSchema, int]:
        """执行单轮 JSON 生成并通过 ReviewResultSchema 完成 L1 结构与证据真值校验。

        返回 ``(validated_review, total_tokens)``。若 HTTP 200 返回内容为畸形 JSON 或违反 L1 规则，
        直接向外抛出 ``json.JSONDecodeError`` 或 ``pydantic.ValidationError``
        （不在网络层重复重试）。
        """
        cleaned_json, tokens = await self.complete_json(
            messages=messages,
            temperature=temperature,
        )
        review = parse_and_validate_review(
            cleaned_json,
            validation_context=validation_context,
        )
        review.total_tokens = tokens
        return review, tokens
