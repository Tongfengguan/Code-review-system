"""宿主机单容器加固 Docker 沙箱调度器、外置断言与隐藏用例脱敏模块（Step 2）。

模块边界红线：本模块严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
安全红线：
1. 容器运行强制 network_mode="none"、cap_drop=["ALL"]、no-new-privileges、read_only=True、
   user="1000:1000"、pids_limit=64、mem_limit="256m"、memswap_limit="256m"、nano_cpus=500_000_000。
2. 严禁向容器透传宿主机 os.environ（绝不泄露 LLM_API_KEY / JWT_SECRET / DATABASE_URL）。
3. 所有 docker-py 同步 SDK 调用 100% 通过 asyncio.to_thread() 异步非阻塞包装，受全局信号量保护。
4. 写入容器的 cases.json 通过 StrippedCaseInput (extra="forbid") 物理剥离全部 expected 真值；
   隐藏用例在返回结果中强制脱敏为 [HIDDEN_CASE_REDACTED]。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
import weakref
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import docker
from docker.errors import APIError, DockerException, NotFound
from pydantic import BaseModel, Field, field_validator

from review_engine.redaction import normalize_newlines as _normalize_newlines
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    SENTINEL_END,
    SENTINEL_START,
    CaseExecutionResult,
    ContainerSingleCaseEnvelope,
    EntrySignatureSpec,
    PathTraversalError,
    ProgrammingLanguage,
    SandboxRunResult,
    SandboxStatus,
    SandboxTestCaseSpec,
)

DEFAULT_SANDBOX_IMAGE = "educode-sandbox:alpine"
DEFAULT_SANDBOX_TIMEOUT_SEC = 5
DEFAULT_SANDBOX_CONCURRENCY_LIMIT = 4
MAX_OUTPUT_CHARS = 65536
MAX_CONTAINER_LOG_BYTES = 512 * 1024
SANDBOX_INFRA_ERROR_MSG = "沙箱容器基础设施暂不可用，请稍后重试或联系管理员"


class SandboxRuntimeConfig(BaseModel):
    """纯内核沙箱运行时配置对象（由应用层 Settings 统一注入，禁止在内核内直读 os.getenv）。"""

    image: str = Field(default=DEFAULT_SANDBOX_IMAGE, min_length=1)
    timeout_sec: int = Field(default=DEFAULT_SANDBOX_TIMEOUT_SEC, ge=1, le=300)
    concurrency_limit: int = Field(default=DEFAULT_SANDBOX_CONCURRENCY_LIMIT, ge=1, le=64)
    runtime_dir: Path | None = None

    @field_validator("image")
    @classmethod
    def validate_image(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("SANDBOX_IMAGE 不能为空白字符串")
        return cleaned

    @field_validator("runtime_dir", mode="before")
    @classmethod
    def validate_runtime_dir(cls, v: Any) -> Path | None:
        if v is None:
            return None
        raw = str(v).strip()
        if not raw:
            return None
        if "\x00" in raw:
            raise ValueError("EDUCODE_RUNTIME_DIR 不能包含空字符")
        resolved = Path(raw).resolve()
        if resolved.exists() and not resolved.is_dir():
            raise ValueError(f"EDUCODE_RUNTIME_DIR 指向已存在的非目录路径: {resolved}")
        return resolved

    @property
    def resolved_runtime_dir(self) -> Path:
        """返回跨平台宿主机沙箱临时运行根目录（未指定时回退至系统临时目录）。"""
        if self.runtime_dir is not None:
            return self.runtime_dir.resolve()
        return (Path(tempfile.gettempdir()) / "educode_runtime").resolve()


_ACTIVE_SANDBOX_CONFIG = SandboxRuntimeConfig()
SANDBOX_IMAGE = _ACTIVE_SANDBOX_CONFIG.image
SANDBOX_CONCURRENCY_LIMIT = _ACTIVE_SANDBOX_CONFIG.concurrency_limit
SANDBOX_CONCURRENCY_SEM = asyncio.Semaphore(SANDBOX_CONCURRENCY_LIMIT)

__all__ = [
    "DEFAULT_SANDBOX_CONCURRENCY_LIMIT",
    "DEFAULT_SANDBOX_IMAGE",
    "DEFAULT_SANDBOX_TIMEOUT_SEC",
    "MAX_OUTPUT_CHARS",
    "RawContainerExecResult",
    "SANDBOX_CONCURRENCY_LIMIT",
    "SANDBOX_CONCURRENCY_SEM",
    "SANDBOX_IMAGE",
    "SANDBOX_INFRA_ERROR_MSG",
    "SandboxRuntimeConfig",
    "build_hardened_container_kwargs",
    "build_sentinel_markers",
    "build_sentinel_regex",
    "cleanup_orphan_containers",
    "close_docker_client",
    "configure_sandbox",
    "execute_in_hardened_container",
    "extract_last_sentinel_envelope",
    "get_runtime_dir",
    "get_sandbox_config",
    "run_command_on_source_in_sandbox",
    "run_tests_in_sandbox",
    "validate_safe_filename",
]

_LOOP_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    tuple[int, asyncio.Semaphore],
] = weakref.WeakKeyDictionary()
_DOCKER_CLIENT: docker.DockerClient | None = None

_SENTINEL_RE = re.compile(
    rf"{re.escape(SENTINEL_START)}\s*\n(.*?)\n{re.escape(SENTINEL_END)}",
    re.DOTALL,
)
_ISO_NANO_RE = re.compile(r"\.(\d{6})\d+")


def build_sentinel_markers(nonce: str = "") -> tuple[str, str]:
    """按可选动态 Nonce 生成定界哨兵对（空串回退旧版固定哨兵）。"""
    cleaned = nonce.strip()
    if not cleaned:
        return SENTINEL_START, SENTINEL_END
    return (
        f"===EDUCODE_RESULT_BEGIN_{cleaned}===",
        f"===EDUCODE_RESULT_END_{cleaned}===",
    )


def build_sentinel_regex(nonce: str = "") -> re.Pattern[str]:
    """构造匹配指定 Nonce 定界哨兵块的正则表达式。"""
    if not nonce.strip():
        return _SENTINEL_RE
    start_tag, end_tag = build_sentinel_markers(nonce)
    return re.compile(
        rf"{re.escape(start_tag)}\s*\n(.*?)\n{re.escape(end_tag)}",
        re.DOTALL,
    )


def extract_last_sentinel_envelope(
    stdout: str,
    nonce: str = "",
) -> tuple[dict[str, Any] | None, str | None]:
    """提取最后一个带指定 Nonce 的哨兵块并容错解析 JSON，抵御学生代码抢先伪造或污染输出。

    返回值：(envelope_dict, parse_error_msg)
    - 未找到任何匹配哨兵块：(None, None)
    - 找到哨兵块但 JSON 畸形或非字典：(None, <错误说明>)
    - 正常解析：(envelope_dict, None)
    """
    pattern = build_sentinel_regex(nonce)
    matches = list(pattern.finditer(stdout))
    if not matches:
        return None, None

    raw_json = matches[-1].group(1)
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None, "沙箱执行器哨兵输出 JSON 解析失败（标准输出可能被异常篡改或截断）"

    if not isinstance(parsed, dict):
        return None, "沙箱执行器哨兵载荷格式非法（非 JSON 对象）"

    return parsed, None


@dataclass(frozen=True, slots=True)
class RawContainerExecResult:
    """通用加固容器单次执行原始结果（可供 C/C++ 容器化 -fsyntax-only 静态检查复用）。"""

    run_id: str
    timed_out: bool
    oom_killed: bool
    exit_code: int
    duration_ms: int
    stdout: str
    stderr: str
    infra_error: bool = False


def configure_sandbox(config: SandboxRuntimeConfig) -> SandboxRuntimeConfig:
    """由上层应用统一注入沙箱运行时配置，并同步更新内核默认配置快照与并发信号量。"""
    global _ACTIVE_SANDBOX_CONFIG, SANDBOX_IMAGE, SANDBOX_CONCURRENCY_LIMIT, SANDBOX_CONCURRENCY_SEM
    validated = (
        config
        if isinstance(config, SandboxRuntimeConfig)
        else SandboxRuntimeConfig.model_validate(config)
    )
    limit_changed = validated.concurrency_limit != _ACTIVE_SANDBOX_CONFIG.concurrency_limit
    _ACTIVE_SANDBOX_CONFIG = validated
    SANDBOX_IMAGE = validated.image
    SANDBOX_CONCURRENCY_LIMIT = validated.concurrency_limit
    if limit_changed:
        SANDBOX_CONCURRENCY_SEM = asyncio.Semaphore(validated.concurrency_limit)
        _LOOP_SEMAPHORES.clear()
    return validated


def get_sandbox_config() -> SandboxRuntimeConfig:
    """获取当前生效的沙箱运行时配置快照。"""
    return _ACTIVE_SANDBOX_CONFIG


def get_runtime_dir(sandbox_config: SandboxRuntimeConfig | None = None) -> Path:
    """获取跨平台宿主机沙箱临时运行根目录（优先使用显式配置或全局注入的 Settings 配置）。"""
    cfg = sandbox_config if sandbox_config is not None else _ACTIVE_SANDBOX_CONFIG
    return cfg.resolved_runtime_dir


def _get_sandbox_semaphore(concurrency_limit: int | None = None) -> asyncio.Semaphore:
    """按当前运行事件循环与生效并发上限获取沙箱并发信号量。"""
    loop = asyncio.get_running_loop()
    limit = max(
        1,
        int(
            concurrency_limit
            if concurrency_limit is not None
            else _ACTIVE_SANDBOX_CONFIG.concurrency_limit
        ),
    )
    cached = _LOOP_SEMAPHORES.get(loop)
    if cached is None or cached[0] != limit:
        sem = asyncio.Semaphore(limit)
        _LOOP_SEMAPHORES[loop] = (limit, sem)
        return sem
    return cached[1]


def _build_docker_client_from_env() -> docker.DockerClient:
    """在宿主机线程内初始化 docker-py 客户端（兼容 Windows Docker Desktop desktop-linux 管道）。"""
    if os.name == "nt" and not os.environ.get("DOCKER_HOST"):
        try:
            return docker.from_env()
        except DockerException:
            desktop_pipe = "npipe:////./pipe/dockerDesktopLinuxEngine"
            fallback_env = {**os.environ, "DOCKER_HOST": desktop_pipe}
            return docker.from_env(environment=fallback_env)
    return docker.from_env()


_DOCKER_CLIENT_LOCK = threading.Lock()
_WINDOWS_RESERVED_STEMS = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_ILLEGAL_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _get_or_init_docker_client_sync() -> docker.DockerClient:
    """线程安全懒加载 docker-py 客户端，防止并发冷启动重复创建连接池（M-03）。"""
    global _DOCKER_CLIENT
    client = _DOCKER_CLIENT
    if client is not None:
        return client
    with _DOCKER_CLIENT_LOCK:
        if _DOCKER_CLIENT is None:
            _DOCKER_CLIENT = _build_docker_client_from_env()
        return _DOCKER_CLIENT


async def _get_docker_client() -> docker.DockerClient:
    """懒加载并缓存 docker-py 客户端（通过 asyncio.to_thread 避免阻塞事件循环）。"""
    if _DOCKER_CLIENT is not None:
        return _DOCKER_CLIENT
    return await asyncio.to_thread(_get_or_init_docker_client_sync)


def _drop_docker_client_ref() -> None:
    """温和丢弃全局客户端引用，避免强关连接池打断同一时刻正在运行的并发容器（M-03）。"""
    global _DOCKER_CLIENT
    with _DOCKER_CLIENT_LOCK:
        _DOCKER_CLIENT = None


def _reset_docker_client_sync() -> None:
    """关闭并重置全局 docker-py 客户端，释放底层 HTTP/npipe 适配器连接池。"""
    global _DOCKER_CLIENT
    with _DOCKER_CLIENT_LOCK:
        client = _DOCKER_CLIENT
        _DOCKER_CLIENT = None
    if client is not None:
        with contextlib.suppress(Exception):
            client.close()


async def close_docker_client() -> None:
    """异步关闭并重置全局 docker-py 客户端（供异常重建与 FastAPI lifespan 停机调用）。"""
    await asyncio.to_thread(_reset_docker_client_sync)


def _safe_rmtree_sync(path: Path, retries: int = 3) -> bool:
    """带短退避重试的宿主机临时目录删除，缓解 Windows Docker Desktop 短暂句柄锁残留（M-04）。"""
    if not path.exists():
        return True
    for attempt in range(retries):
        try:
            shutil.rmtree(path)
            return True
        except OSError:
            if attempt + 1 < retries:
                time.sleep(0.08 * (attempt + 1))
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


async def _safe_rmtree(path: Path) -> bool:
    return await asyncio.to_thread(_safe_rmtree_sync, path)


def validate_safe_filename(filename: str) -> str:
    """校验源码文件名不含目录分隔符、路径穿越、Windows 保留设备名或 CLI 选项前缀（M-06）。"""
    cleaned = filename.strip()
    stem_upper = Path(cleaned).stem.upper() if cleaned else ""
    if (
        not cleaned
        or len(cleaned) > 128
        or cleaned in {".", ".."}
        or cleaned.startswith("-")
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or ":" in filename
        or "\x00" in filename
        or _ILLEGAL_FILENAME_CHARS_RE.search(cleaned) is not None
        or stem_upper in _WINDOWS_RESERVED_STEMS
    ):
        raise PathTraversalError(f"ERR_PATH_TRAVERSAL: 非法源码文件名 {filename!r}")
    return cleaned


def resolve_language_filename(filename: str | None, language: ProgrammingLanguage) -> str:
    """校验文件名路径穿越风险并确保扩展名与目标语言编译器兼容。"""
    safe = (
        validate_safe_filename(filename)
        if filename is not None and filename.strip()
        else {"python": "solution.py", "c": "main.c"}.get(language, "main.cpp")
    )
    lower = safe.lower()
    if language == "python":
        return safe if lower.endswith(".py") else "solution.py"
    if language == "c":
        return safe if lower.endswith(".c") else "main.c"
    return safe if lower.endswith((".cpp", ".cc", ".cxx")) else "main.cpp"


_OOM_ERROR_MSG = (
    "触发 256MB 内存硬限额（OOM/SIGKILL 137），请排查超大规模内存分配或无限递归"
)


def _create_safe_workspace(
    *,
    prefix: str,
    filename: str,
    source_code: str,
    runtime_dir: Path | None = None,
    run_id: str | None = None,
    extra_subdirs: Sequence[str] = (),
) -> tuple[str, Path, Path, dict[str, Path]]:
    """安全准备隔离运行目录与只读 UTF-8/LF 源码文件，并执行双重路径穿越校验。"""
    safe_name = validate_safe_filename(filename)
    runtime_root = (runtime_dir or get_runtime_dir()).resolve()
    runtime_root.mkdir(parents=True, exist_ok=True)

    actual_run_id = run_id or uuid.uuid4().hex
    run_dir = (runtime_root / f"{prefix}_{actual_run_id}").resolve()
    work_dir = (run_dir / "workspace").resolve()
    src_file = (work_dir / safe_name).resolve()
    extras = {name: (run_dir / name).resolve() for name in extra_subdirs}

    if (
        not run_dir.is_relative_to(runtime_root)
        or not work_dir.is_relative_to(run_dir)
        or not src_file.is_relative_to(work_dir)
        or src_file.parent != work_dir
        or any(not p.is_relative_to(run_dir) for p in extras.values())
    ):
        raise PathTraversalError("ERR_PATH_TRAVERSAL: 临时挂载文件路径越界")

    work_dir.mkdir(parents=True, exist_ok=True)
    for extra_path in extras.values():
        extra_path.mkdir(parents=True, exist_ok=True)

    with open(src_file, "w", encoding="utf-8", newline="\n") as src_fh:
        src_fh.write(_normalize_newlines(source_code))
    with contextlib.suppress(OSError):
        os.chmod(src_file, 0o644)

    return actual_run_id, run_dir, src_file, extras


def _safe_prepare_single_case_files(
    source_code: str,
    filename: str,
    case: SandboxTestCaseSpec,
    language: ProgrammingLanguage,
    entry_name: str | None,
    runtime_dir: Path | None = None,
) -> tuple[str, Path, Path, Path]:
    """在宿主机安全准备单用例隔离运行目录、只读源码文件与单用例纯输入 case.json。"""
    run_id, run_dir, src_file, extras = _create_safe_workspace(
        prefix="run",
        filename=filename,
        source_code=source_code,
        runtime_dir=runtime_dir,
        extra_subdirs=("input",),
    )
    case_file = (extras["input"] / "case.json").resolve()
    if not case_file.is_relative_to(run_dir):
        raise PathTraversalError("ERR_PATH_TRAVERSAL: 临时挂载文件路径越界")

    envelope = ContainerSingleCaseEnvelope(
        language=language,
        entry_name=entry_name,
        input=case.input,
    )
    with open(case_file, "w", encoding="utf-8", newline="\n") as case_fh:
        case_fh.write(envelope.model_dump_json())
    with contextlib.suppress(OSError):
        os.chmod(case_file, 0o644)

    return run_id, run_dir, src_file, case_file


def build_hardened_container_kwargs(
    *,
    command: list[str],
    volumes: dict[str, dict[str, str]],
    language: ProgrammingLanguage,
    run_id: str,
    image: str | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> dict[str, Any]:
    """构造不可妥协的单容器安全加固参数字典（严禁注入宿主机环境变量）。"""
    effective_image = (
        image
        if image is not None
        else (sandbox_config or _ACTIVE_SANDBOX_CONFIG).image
    )
    tmpfs_mounts: dict[str, str] = {
        "/tmp": "rw,noexec,nosuid,nodev,size=32m",
    }
    if language in ("c", "cpp"):
        tmpfs_mounts["/build"] = "rw,exec,nosuid,nodev,size=32m,uid=1000,gid=1000"

    return {
        "image": effective_image,
        "command": command,
        "network_mode": "none",
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "read_only": True,
        "user": "1000:1000",
        "pids_limit": 64,
        "mem_limit": "256m",
        "memswap_limit": "256m",
        "nano_cpus": 500_000_000,
        "tmpfs": tmpfs_mounts,
        "volumes": volumes,
        "environment": {},
        "use_config_proxy": False,
        "labels": {
            "educode.sandbox": "true",
            "educode.run_id": run_id,
        },
        "detach": True,
    }


def _read_container_logs_bounded(
    container: Any,
    *,
    stdout: bool,
    stderr: bool,
    max_bytes: int = MAX_CONTAINER_LOG_BYTES,
) -> bytes:
    """有界流式读取容器 stdout/stderr 日志，防止恶意模板错误或刷屏耗尽宿主机内存。"""
    raw = container.logs(stdout=stdout, stderr=stderr, stream=True)
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw[:max_bytes])

    chunks: list[bytes] = []
    collected = 0
    try:
        for chunk in raw:
            if not chunk:
                continue
            chunk_bytes = chunk if isinstance(chunk, (bytes, bytearray)) else bytes(chunk)
            remaining = max_bytes - collected
            if remaining <= 0:
                break
            if len(chunk_bytes) > remaining:
                chunks.append(bytes(chunk_bytes[:remaining]))
                collected = max_bytes
                break
            chunks.append(bytes(chunk_bytes))
            collected += len(chunk_bytes)
    finally:
        close_fn = getattr(raw, "close", None)
        if callable(close_fn):
            with contextlib.suppress(Exception):
                close_fn()
    return b"".join(chunks)


async def _force_remove_container(container: Any) -> None:
    """无条件强制销毁沙箱容器及匿名卷，对瞬态冲突做极短退避重试以确保 0 容器残留。"""
    for attempt in range(3):
        try:
            await asyncio.to_thread(container.remove, force=True, v=True)
            return
        except NotFound:
            return
        except (APIError, DockerException, OSError):
            if attempt < 2:
                await asyncio.sleep(0.1)


async def execute_in_hardened_container(
    command: list[str],
    volumes: dict[str, dict[str, str]],
    *,
    language: ProgrammingLanguage = "python",
    timeout_sec: float | None = None,
    run_id: str | None = None,
    image: str | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> RawContainerExecResult:
    """在加固单容器中异步非阻塞执行命令，start() 后开始挂钟计时并在 finally 无条件销毁容器。"""
    global _DOCKER_CLIENT
    cfg = sandbox_config if sandbox_config is not None else _ACTIVE_SANDBOX_CONFIG
    effective_timeout = float(timeout_sec if timeout_sec is not None else cfg.timeout_sec)
    actual_run_id = run_id or uuid.uuid4().hex
    create_kwargs = build_hardened_container_kwargs(
        command=command,
        volumes=volumes,
        language=language,
        run_id=actual_run_id,
        image=image,
        sandbox_config=cfg,
    )

    sem = _get_sandbox_semaphore(cfg.concurrency_limit)
    async with sem:
        container = None
        t_infra0 = time.perf_counter()
        try:
            client = await _get_docker_client()
            container = await asyncio.to_thread(client.containers.create, **create_kwargs)
            await asyncio.to_thread(container.start)

            # 严格在 container.start() 完成后开始挂钟超时计时，消除 Windows 跨盘挂载启动抖动
            t0 = time.perf_counter()
            wait_socket_timeout = max(1.0, effective_timeout + 2.0)
            try:
                wait_res = await asyncio.wait_for(
                    asyncio.to_thread(container.wait, timeout=wait_socket_timeout),
                    timeout=effective_timeout,
                )
                duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
                exit_code = int(wait_res.get("StatusCode", -1))
            except TimeoutError:
                duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
                with contextlib.suppress(NotFound, APIError, DockerException, OSError):
                    await asyncio.to_thread(container.kill)
                timeout_err = (
                    f"代码执行超过 {effective_timeout}s 时限触发挂钟强杀"
                    "（请排查死循环或阻塞等待）"
                )
                return RawContainerExecResult(
                    run_id=actual_run_id,
                    timed_out=True,
                    oom_killed=False,
                    exit_code=-1,
                    duration_ms=duration_ms,
                    stdout="",
                    stderr=timeout_err,
                )

            oom_killed = exit_code == 137
            if not oom_killed:
                with contextlib.suppress(NotFound, APIError, DockerException, OSError):
                    await asyncio.to_thread(container.reload)
                    state = container.attrs.get("State", {})
                    if isinstance(state, dict) and state.get("OOMKilled"):
                        oom_killed = True

            raw_stdout: bytes = await asyncio.to_thread(
                _read_container_logs_bounded,
                container,
                stdout=True,
                stderr=False,
            )
            raw_stderr: bytes = await asyncio.to_thread(
                _read_container_logs_bounded,
                container,
                stdout=False,
                stderr=True,
            )
            stdout_str = _normalize_newlines(raw_stdout.decode("utf-8", errors="replace"))
            stderr_str = _normalize_newlines(raw_stderr.decode("utf-8", errors="replace"))

            return RawContainerExecResult(
                run_id=actual_run_id,
                timed_out=False,
                oom_killed=oom_killed,
                exit_code=exit_code,
                duration_ms=duration_ms,
                stdout=stdout_str,
                stderr=stderr_str,
            )
        except (DockerException, OSError):
            _drop_docker_client_ref()
            duration_ms = max(0, int((time.perf_counter() - t_infra0) * 1000))
            return RawContainerExecResult(
                run_id=actual_run_id,
                timed_out=False,
                oom_killed=False,
                exit_code=-1,
                duration_ms=duration_ms,
                stdout="",
                stderr=SANDBOX_INFRA_ERROR_MSG,
                infra_error=True,
            )
        finally:
            if container is not None:
                await _force_remove_container(container)


async def run_command_on_source_in_sandbox(
    source_code: str,
    filename: str,
    command: list[str],
    *,
    language: ProgrammingLanguage = "c",
    timeout_sec: float | None = None,
    run_id: str | None = None,
    runtime_dir: Path | None = None,
    image: str | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> RawContainerExecResult:
    """将单份学生源码以只读 UTF-8+LF 挂载至 /workspace/<filename> 并在加固容器内执行命令。

    专供 C/C++ 容器化 -fsyntax-only 编译语法检查等零宿主执行场景复用同一套安全限额与信号量。
    """
    cfg = sandbox_config if sandbox_config is not None else _ACTIVE_SANDBOX_CONFIG
    actual_run_id, run_dir, src_file, _ = _create_safe_workspace(
        prefix="syntax",
        filename=filename,
        source_code=source_code,
        runtime_dir=runtime_dir or get_runtime_dir(cfg),
        run_id=run_id,
    )
    safe_name = src_file.name
    try:
        volumes = {
            str(src_file.resolve()): {
                "bind": f"/workspace/{safe_name}",
                "mode": "ro",
            }
        }
        return await execute_in_hardened_container(
            command=command,
            volumes=volumes,
            language=language,
            timeout_sec=timeout_sec,
            run_id=actual_run_id,
            image=image,
            sandbox_config=cfg,
        )
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def _normalize_clike_output(text: Any) -> str:
    """规范化 C/C++ 标准输出：统一 LF、去除首尾多余空行并逐行 rstrip()。"""
    raw = _normalize_newlines(text if isinstance(text, str) else str(text))
    lines = [ln.rstrip() for ln in raw.splitlines()]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _python_values_equal(actual: Any, expected: Any, depth: int = 0) -> bool:
    """Python 返回值递归严格等价断言：严格隔离 bool 与 int（防 True == 1 误判），支持浮点近似。"""
    if depth > 64:
        return False

    # 1. 严格区分 bool 与 int / float（Python 中 isinstance(True, int) 为 True，必须用 type() 隔离）
    if (type(actual) is bool) or (type(expected) is bool):
        return (type(actual) is bool) and (type(expected) is bool) and (actual is expected)

    if actual is None or expected is None:
        return actual is None and expected is None

    # 2. 整数与浮点数比对（大整数保持精确相等，涉及 float 时启用 rel_tol=1e-6, abs_tol=1e-9）
    if type(actual) is int and type(expected) is int:
        return actual == expected

    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        fa, fb = float(actual), float(expected)
        if not (math.isfinite(fa) and math.isfinite(fb)):
            return False
        return math.isclose(fa, fb, rel_tol=1e-6, abs_tol=1e-9)

    # 3. 序列递归比对（JSON 反序列化后 tuple 变为 list，统一按有序序列逐项递归校验）
    if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
        if len(actual) != len(expected):
            return False
        return all(
            _python_values_equal(a, b, depth + 1)
            for a, b in zip(actual, expected, strict=True)
        )

    # 4. 字典递归比对
    if isinstance(actual, dict) and isinstance(expected, dict):
        if len(actual) != len(expected):
            return False
        norm_expected = {str(k): v for k, v in expected.items()}
        if set(actual.keys()) != set(norm_expected.keys()):
            return False
        return all(
            _python_values_equal(actual[k], norm_expected[k], depth + 1)
            for k in actual
        )

    if type(actual) is str and type(expected) is str:
        return _normalize_newlines(actual) == _normalize_newlines(expected)

    return (type(actual) is type(expected)) and (actual == expected)


def _outputs_equal(actual: Any, expected: Any, language: ProgrammingLanguage = "python") -> bool:
    """宿主机外置等价性断言分发入口。"""
    if language in ("c", "cpp"):
        if actual is None:
            return False
        return _normalize_clike_output(actual) == _normalize_clike_output(expected)
    return _python_values_equal(actual, expected)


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


def _redact_hidden_error(error_msg: str | None, case: SandboxTestCaseSpec) -> str | None:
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


def _normalize_test_cases(
    test_cases: Sequence[SandboxTestCaseSpec | dict[str, Any]],
) -> list[SandboxTestCaseSpec]:
    return [
        c if isinstance(c, SandboxTestCaseSpec) else SandboxTestCaseSpec.model_validate(c)
        for c in test_cases
    ]


def _extract_entry_name(
    language: ProgrammingLanguage,
    entry_signature: EntrySignatureSpec | dict[str, Any] | None,
) -> str | None:
    if language != "python" or not entry_signature:
        return None
    if isinstance(entry_signature, EntrySignatureSpec):
        return entry_signature.name
    if isinstance(entry_signature, dict):
        name = entry_signature.get("name")
        return str(name) if name else None
    return None


def _build_aborted_result(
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
            error=stderr_msg[:500] if c.is_public else _redact_hidden_error(stderr_msg[:500], c),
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


def _build_case_execution_result(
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
            _normalize_clike_output(actual_val)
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
        error=_redact_hidden_error(err_msg, case),
        error_line=err_line,
    )


async def _compile_clike_once_for_batch(
    *,
    source_code: str,
    filename: str,
    language: ProgrammingLanguage,
    active_cases: Sequence[SandboxTestCaseSpec],
    timeout_sec: float,
    sandbox_config: SandboxRuntimeConfig,
) -> tuple[Path | None, Path | None, int, SandboxRunResult | None]:
    """为 C/C++ 测试集执行单次加固容器编译，产出可只读复用的宿主机二进制文件。

    返回：(compile_dir, precompiled_bin_path, compile_duration_ms, aborted_result_or_none)
    - 若编译失败、超时、OOM 或遭遇基础设施故障，自动清理临时目录并返回 aborted_result；
    - 若编译成功，保留 compile_dir 交由外层 run_tests_in_sandbox 的 finally 无条件清理。
    """
    batch_id, compile_dir, src_file, extras = _create_safe_workspace(
        prefix="compile",
        filename=filename,
        source_code=source_code,
        runtime_dir=sandbox_config.resolved_runtime_dir,
        extra_subdirs=("out",),
    )
    safe_name = src_file.name
    out_dir = extras["out"]
    host_bin_file = (out_dir / "app_bin").resolve()
    if not host_bin_file.is_relative_to(out_dir):
        shutil.rmtree(compile_dir, ignore_errors=True)
        raise PathTraversalError("ERR_PATH_TRAVERSAL: 编译临时挂载路径越界")

    keep_dir = False
    try:
        if os.name != "nt":
            host_uid = getattr(os, "geteuid", lambda: -1)()
            with contextlib.suppress(OSError):
                # 宿主机同 UID=1000 时仅保留属主权限；异 UID 时加粘滞位 0o1777 防止跨用户篡改
                os.chmod(out_dir, 0o700 if host_uid == 1000 else 0o1777)

        compile_nonce = secrets.token_hex(8)
        volumes = {
            str(src_file.resolve()): {"bind": f"/workspace/{safe_name}", "mode": "ro"},
            str(out_dir.resolve()): {"bind": "/compile_out", "mode": "rw"},
        }
        command = [
            "python3",
            "/runner/exec_runner.py",
            "--compile-only",
            language,
            f"/workspace/{safe_name}",
            "/compile_out/app_bin",
            compile_nonce,
        ]
        comp_res = await execute_in_hardened_container(
            command=command,
            volumes=volumes,
            language=language,
            timeout_sec=min(5.0, max(1.0, float(timeout_sec))),
            run_id=batch_id,
            sandbox_config=sandbox_config,
        )

        def _abort(
            status: SandboxStatus, exit_code: int, stderr_msg: str
        ) -> tuple[Path | None, Path | None, int, SandboxRunResult | None]:
            return (
                None,
                None,
                comp_res.duration_ms,
                _build_aborted_result(
                    active_cases=active_cases,
                    status=status,
                    exit_code=exit_code,
                    duration_ms=comp_res.duration_ms,
                    stderr_msg=stderr_msg,
                ),
            )

        if comp_res.infra_error:
            return _abort("infra_error", -1, SANDBOX_INFRA_ERROR_MSG)
        if comp_res.timed_out:
            return _abort(
                "compile_error", 1, "编译超过 5s 时限（请排查宏展开炸弹或深层模板递归）"
            )
        if comp_res.oom_killed:
            return _abort("oom", 137, "编译阶段触发 256MB 内存硬限额（OOM/SIGKILL 137）")

        envelope, parse_err = extract_last_sentinel_envelope(comp_res.stdout, compile_nonce)
        if envelope is None:
            comp_err = (
                parse_err or comp_res.stderr.strip() or "沙箱编译器未返回合法哨兵输出"
            )
            return _abort(
                "compile_error",
                comp_res.exit_code if comp_res.exit_code != 0 else 1,
                comp_err,
            )

        if str(envelope.get("status", "ok")) != "ok":
            comp_err = str(
                envelope.get("compile_stderr") or envelope.get("student_stderr") or "编译失败"
            )
            return _abort("compile_error", int(envelope.get("exit_code", 1) or 1), comp_err)

        with contextlib.suppress(OSError):
            if host_bin_file.is_file():
                os.chmod(host_bin_file, 0o755)

        keep_dir = host_bin_file.is_file()
        return (
            compile_dir if keep_dir else None,
            host_bin_file if keep_dir else None,
            comp_res.duration_ms,
            None,
        )
    finally:
        if not keep_dir:
            await _safe_rmtree(compile_dir)


async def _run_single_case_in_isolated_container(
    *,
    source_code: str,
    filename: str,
    case: SandboxTestCaseSpec,
    language: ProgrammingLanguage,
    entry_name: str | None,
    timeout_sec: float | None,
    sandbox_config: SandboxRuntimeConfig | None = None,
    sentinel_nonce: str = "",
    precompiled_bin_path: Path | None = None,
) -> RawContainerExecResult:
    """为单条测试用例启动独立加固容器，仅挂载当前单条用例输入 /runner_input/case.json。"""
    cfg = sandbox_config if sandbox_config is not None else _ACTIVE_SANDBOX_CONFIG
    run_id, run_dir, src_file, case_file = _safe_prepare_single_case_files(
        source_code=source_code,
        filename=filename,
        case=case,
        language=language,
        entry_name=entry_name,
        runtime_dir=cfg.resolved_runtime_dir,
    )
    try:
        safe_name = src_file.name
        volumes = {
            str(src_file.resolve()): {
                "bind": f"/workspace/{safe_name}",
                "mode": "ro",
            },
            str(case_file.resolve()): {
                "bind": "/runner_input/case.json",
                "mode": "ro",
            },
        }
        if precompiled_bin_path is not None and precompiled_bin_path.is_file():
            volumes[str(precompiled_bin_path.resolve())] = {
                "bind": "/runner_bin/app_bin",
                "mode": "ro",
            }
        effective_t = float(timeout_sec) if timeout_sec is not None else float(cfg.timeout_sec)
        case_inner_timeout = max(1.0, min(30.0, effective_t - 0.5))
        command = [
            "python3",
            "/runner/exec_runner.py",
            f"/workspace/{safe_name}",
            "/runner_input/case.json",
            sentinel_nonce or "",
            f"{case_inner_timeout:.2f}",
        ]
        return await execute_in_hardened_container(
            command=command,
            volumes=volumes,
            language=language,
            timeout_sec=timeout_sec,
            run_id=run_id,
            sandbox_config=cfg,
        )
    finally:
        await _safe_rmtree(run_dir)


async def run_tests_in_sandbox(
    source_code: str,
    filename: str,
    test_cases: Sequence[SandboxTestCaseSpec | dict[str, Any]],
    language: ProgrammingLanguage = "python",
    entry_signature: EntrySignatureSpec | dict[str, Any] | None = None,
    public_only: bool = False,
    timeout_sec: int | float | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> SandboxRunResult:
    """按单用例隔离容器边界执行测试集，并在宿主机内存中完成外置断言与隐藏用例脱敏。

    每条用例运行在独立容器实例中，仅可接触当前单条用例必需的纯输入，
    杜绝通过 /runner_input/cases.json、进程内存、全局变量或 /tmp 跨用例窥探其他隐藏输入。
    """
    validate_safe_filename(filename)
    normalized_cases = _normalize_test_cases(test_cases)
    active_cases = [c for c in normalized_cases if c.is_public] if public_only else normalized_cases
    entry_name = _extract_entry_name(language, entry_signature)

    if not active_cases:
        return SandboxRunResult(
            ok=True,
            status="ok",
            exit_code=0,
            duration_ms=0,
            passed_count=0,
            total_count=0,
            pass_rate=0.0,
            public_passed=0,
            public_total=0,
            hidden_passed=0,
            hidden_total=0,
            stdout="",
            stderr="",
            case_results=[],
        )

    case_results: list[CaseExecutionResult] = []
    public_stdout_parts: list[str] = []
    public_stderr_parts: list[str] = []
    passed_count = 0
    pub_passed = 0
    pub_total = 0
    hid_passed = 0
    hid_total = 0
    total_duration_ms = 0
    final_exit_code = 0
    overall_status: SandboxStatus = "ok"

    cfg = sandbox_config if sandbox_config is not None else _ACTIVE_SANDBOX_CONFIG
    effective_timeout = float(timeout_sec if timeout_sec is not None else cfg.timeout_sec)

    compile_dir: Path | None = None
    precompiled_bin_path: Path | None = None

    try:
        if language in ("c", "cpp"):
            (
                compile_dir,
                precompiled_bin_path,
                comp_ms,
                comp_aborted,
            ) = await _compile_clike_once_for_batch(
                source_code=source_code,
                filename=filename,
                language=language,
                active_cases=active_cases,
                timeout_sec=effective_timeout,
                sandbox_config=cfg,
            )
            total_duration_ms += comp_ms
            if comp_aborted is not None:
                return comp_aborted

        def _append_aborted_tail(
            remaining: Sequence[SandboxTestCaseSpec],
            *,
            err_msg: str,
            err_line: int | None = None,
            record_public_stderr: bool = True,
        ) -> None:
            nonlocal pub_total, hid_total
            for rem in remaining:
                if rem.is_public:
                    pub_total += 1
                    if record_public_stderr:
                        public_stderr_parts.append(err_msg)
                else:
                    hid_total += 1
                case_results.append(
                    _build_case_execution_result(
                        case=rem,
                        passed=False,
                        actual_val=None,
                        err_msg=err_msg[:500] if err_line is None else err_msg,
                        err_line=err_line,
                        language=language,
                    )
                )

        for idx, case in enumerate(active_cases):
            case_nonce = secrets.token_hex(8)
            try:
                raw_res = await _run_single_case_in_isolated_container(
                    source_code=source_code,
                    filename=filename,
                    case=case,
                    language=language,
                    entry_name=entry_name,
                    timeout_sec=effective_timeout,
                    sandbox_config=cfg,
                    sentinel_nonce=case_nonce,
                    precompiled_bin_path=precompiled_bin_path,
                )
            except (DockerException, OSError):
                raw_res = None

            if raw_res is None or raw_res.infra_error:
                if raw_res is not None:
                    total_duration_ms += raw_res.duration_ms
                return _build_aborted_result(
                    active_cases=active_cases,
                    status="infra_error",
                    exit_code=-1,
                    duration_ms=total_duration_ms,
                    stderr_msg=SANDBOX_INFRA_ERROR_MSG,
                )

            total_duration_ms += raw_res.duration_ms

            if raw_res.timed_out or raw_res.oom_killed:
                is_oom = raw_res.oom_killed
                abort_status: SandboxStatus = "oom" if is_oom else "timeout"
                abort_code = 137 if is_oom else -1
                abort_msg = _OOM_ERROR_MSG if is_oom else raw_res.stderr
                overall_status, final_exit_code = abort_status, abort_code
                if idx == 0:
                    return _build_aborted_result(
                        active_cases=active_cases,
                        status=abort_status,
                        exit_code=abort_code,
                        duration_ms=total_duration_ms,
                        stderr_msg=abort_msg,
                    )
                _append_aborted_tail(active_cases[idx:], err_msg=abort_msg)
                break

            envelope_or_none, sentinel_parse_err = extract_last_sentinel_envelope(
                raw_res.stdout,
                case_nonce,
            )
            if envelope_or_none is None:
                err_msg = (
                    sentinel_parse_err
                    or raw_res.stderr.strip()
                    or "沙箱执行器未返回合法哨兵输出（可能进程异常终止）"
                )
                if overall_status == "ok":
                    overall_status = "runtime_error"
                if final_exit_code == 0:
                    final_exit_code = raw_res.exit_code if raw_res.exit_code != 0 else 1
                _append_aborted_tail([case], err_msg=err_msg)
                continue

            envelope: dict[str, Any] = envelope_or_none
            env_status = str(envelope.get("status", "ok"))

            if env_status == "compile_error" and language in ("c", "cpp"):
                comp_err = str(
                    envelope.get("compile_stderr")
                    or envelope.get("student_stderr")
                    or "编译失败"
                )
                return _build_aborted_result(
                    active_cases=active_cases,
                    status="compile_error",
                    exit_code=int(envelope.get("exit_code", 1)) or 1,
                    duration_ms=total_duration_ms,
                    stderr_msg=comp_err,
                )

            if env_status == "timeout":
                rec_t = envelope.get("result")
                t_msg = (
                    str(rec_t.get("error"))
                    if isinstance(rec_t, dict) and rec_t.get("error")
                    else f"程序运行超过 {float(effective_timeout):g}s 时间限制（TLE）"
                )
                overall_status, final_exit_code = "timeout", 124
                if idx == 0:
                    return _build_aborted_result(
                        active_cases=active_cases,
                        status="timeout",
                        exit_code=124,
                        duration_ms=total_duration_ms,
                        stderr_msg=t_msg,
                    )
                _append_aborted_tail(active_cases[idx:], err_msg=t_msg)
                break

            if env_status == "oom":
                overall_status, final_exit_code = "oom", 137
                if idx == 0:
                    return _build_aborted_result(
                        active_cases=active_cases,
                        status="oom",
                        exit_code=137,
                        duration_ms=total_duration_ms,
                        stderr_msg=_OOM_ERROR_MSG,
                    )
                _append_aborted_tail(active_cases[idx:], err_msg=_OOM_ERROR_MSG)
                break

            load_error: str | None = envelope.get("load_error")
            load_error_line: int | None = envelope.get("load_error_line")
            if load_error is not None:
                overall_status = "runtime_error"
                final_exit_code = raw_res.exit_code if raw_res.exit_code != 0 else 1
                top_out = str(envelope.get("student_stdout") or "")
                top_err = str(envelope.get("student_stderr") or load_error)
                if top_out and case.is_public:
                    public_stdout_parts.append(top_out)
                if top_err and case.is_public:
                    public_stderr_parts.append(top_err)
                _append_aborted_tail(
                    active_cases[idx:],
                    err_msg=load_error,
                    err_line=load_error_line,
                    record_public_stderr=False,
                )
                break

            rec = envelope.get("result")
            if not isinstance(rec, dict):
                actual_val = None
                err_msg = "未获取到该用例运行结果"
                err_line = None
                passed = False
                if overall_status == "ok":
                    overall_status = "runtime_error"
            else:
                actual_val = rec.get("output")
                err_msg = rec.get("error")
                err_line = rec.get("line")
                if case.is_public:
                    top_out = str(envelope.get("student_stdout") or "")
                    top_err = str(envelope.get("student_stderr") or "")
                    c_out = str(rec.get("stdout") or "")
                    c_err = str(rec.get("stderr") or "")
                    for chunk in (top_out, c_out):
                        if chunk:
                            public_stdout_parts.append(chunk)
                    for chunk in (top_err, c_err, raw_res.stderr.strip()):
                        if chunk:
                            public_stderr_parts.append(chunk)

                if err_msg is not None:
                    passed = False
                    if overall_status == "ok":
                        overall_status = "runtime_error"
                    if final_exit_code == 0 and raw_res.exit_code != 0:
                        final_exit_code = raw_res.exit_code
                else:
                    passed = _outputs_equal(actual_val, case.expected, language=language)

            if passed:
                passed_count += 1
            if case.is_public:
                pub_total += 1
                if passed:
                    pub_passed += 1
            else:
                hid_total += 1
                if passed:
                    hid_passed += 1

            case_results.append(
                _build_case_execution_result(
                    case=case,
                    passed=passed,
                    actual_val=actual_val,
                    err_msg=err_msg,
                    err_line=err_line,
                    language=language,
                )
            )
    finally:
        if compile_dir is not None:
            await _safe_rmtree(compile_dir)

    total_count = len(active_cases)
    pass_rate = round(passed_count / total_count, 4) if total_count > 0 else 0.0
    agg_stdout = "\n".join(p for p in public_stdout_parts if p)[:MAX_OUTPUT_CHARS]
    agg_stderr = "\n".join(p for p in public_stderr_parts if p)[:MAX_OUTPUT_CHARS]

    return SandboxRunResult(
        ok=(overall_status == "ok"),
        status=overall_status,
        exit_code=final_exit_code,
        duration_ms=total_duration_ms,
        passed_count=passed_count,
        total_count=total_count,
        pass_rate=pass_rate,
        public_passed=pub_passed,
        public_total=pub_total,
        hidden_passed=hid_passed,
        hidden_total=hid_total,
        stdout=agg_stdout,
        stderr=agg_stderr,
        case_results=case_results,
    )


def _parse_docker_created_utc(created_raw: str) -> datetime | None:
    """解析 Docker 容器 Created ISO-8601 时间戳并严格归一化为 UTC aware datetime。"""
    if not created_raw:
        return None
    cleaned = created_raw.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    cleaned = _ISO_NANO_RE.sub(r".\1", cleaned)
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def cleanup_orphan_containers(
    max_age_sec: int = 60,
    *,
    run_id: str | None = None,
    now_utc: datetime | None = None,
) -> int:
    """清理存活时间超过 max_age_sec 的 educode.sandbox=true 孤儿容器（严格基于 UTC 时间差计算）。"""
    global _DOCKER_CLIENT
    try:
        client = await _get_docker_client()
        labels: list[str] = ["educode.sandbox=true"]
        if run_id:
            labels.append(f"educode.run_id={run_id}")
        containers = await asyncio.to_thread(
            client.containers.list,
            all=True,
            filters={"label": labels},
        )
    except (DockerException, OSError):
        _drop_docker_client_ref()
        return 0
    if now_utc is None:
        ref_utc = datetime.now(UTC)
    elif now_utc.tzinfo is None:
        ref_utc = now_utc.replace(tzinfo=UTC)
    else:
        ref_utc = now_utc.astimezone(UTC)
    removed_count = 0

    for container in containers:
        attrs = getattr(container, "attrs", None) or {}
        created_raw = str(attrs.get("Created", ""))
        created_utc = _parse_docker_created_utc(created_raw)
        if created_utc is None:
            continue
        age_sec = (ref_utc - created_utc).total_seconds()
        if age_sec > float(max_age_sec):
            await _force_remove_container(container)
            removed_count += 1

    return removed_count


def _cleanup_stale_runtime_dirs_sync(
    max_age_sec: int,
    runtime_dir: Path,
) -> tuple[int, int]:
    """清理宿主机临时运行目录中超期的沙箱子目录（缓解 Windows 句柄锁残留 M-04）。"""
    if not runtime_dir.exists() or not runtime_dir.is_dir():
        return 0, 0
    cutoff_ts = time.time() - float(max_age_sec)
    removed_dirs = 0
    freed_bytes = 0
    for child in list(runtime_dir.iterdir()):
        if not child.is_dir():
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        if st.st_mtime >= cutoff_ts:
            continue
        dir_bytes = 0
        for fp in child.rglob("*"):
            if fp.is_file():
                with contextlib.suppress(OSError):
                    dir_bytes += fp.stat().st_size
        if _safe_rmtree_sync(child, retries=3):
            removed_dirs += 1
            freed_bytes += dir_bytes
    return removed_dirs, freed_bytes


async def cleanup_stale_runtime_dirs(
    max_age_sec: int = 60,
    runtime_dir: Path | None = None,
) -> tuple[int, int]:
    """异步清理超期的宿主机沙箱临时运行子目录，返回 (清理目录数, 释放字节数)。"""
    target_dir = (runtime_dir or get_runtime_dir()).resolve()
    return await asyncio.to_thread(_cleanup_stale_runtime_dirs_sync, max_age_sec, target_dir)


def _inspect_sandbox_health_sync(max_age_sec: int, image_name: str) -> dict[str, Any]:
    """探测 Docker 守护进程、沙箱镜像、活跃及孤儿容器数量（供管理员看板展示）。"""
    try:
        client = _get_or_init_docker_client_sync()
        client.ping()
    except Exception:
        _drop_docker_client_ref()
        return {
            "docker_ok": False,
            "image_ready": False,
            "active_containers": 0,
            "orphan_containers": 0,
        }

    image_ready = False
    with contextlib.suppress(Exception):
        client.images.get(image_name)
        image_ready = True

    active_cnt = 0
    orphan_cnt = 0
    ref_utc = datetime.now(UTC)
    with contextlib.suppress(Exception):
        containers = client.containers.list(all=True, filters={"label": ["educode.sandbox=true"]})
        for c in containers:
            attrs = getattr(c, "attrs", None) or {}
            c_status = str(getattr(c, "status", "")).lower()
            if c_status == "running":
                active_cnt += 1
            created_utc = _parse_docker_created_utc(str(attrs.get("Created", "")))
            if created_utc is not None and (ref_utc - created_utc).total_seconds() > float(
                max_age_sec
            ):
                orphan_cnt += 1

    return {
        "docker_ok": True,
        "image_ready": image_ready,
        "active_containers": active_cnt,
        "orphan_containers": orphan_cnt,
    }


async def inspect_sandbox_health(
    max_age_sec: int = 60,
    image: str | None = None,
) -> dict[str, Any]:
    """异步探测沙箱健康状态（不阻塞事件循环）。"""
    img = image or _ACTIVE_SANDBOX_CONFIG.image
    return await asyncio.to_thread(_inspect_sandbox_health_sync, max_age_sec, img)
