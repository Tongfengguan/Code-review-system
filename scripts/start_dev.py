"""EduCode 面向课程作业的 AI 代码评审系统 — 跨平台一键启动与环境自检脚本。

功能特性（零第三方依赖，仅使用 Python 3.11+ 标准库）：
1. 环境与配置预检：自动校验 Docker / Node.js，Windows 下可自动唤醒 Docker Desktop 并等待就绪；
   若缺失 `.env` 自动从 `.env.example` 生成模板并检查 `LLM_API_KEY` 配置状态（绝不打印密钥明文）。
2. 基础设施就绪：启动 `docker-compose.yml` 中的 PostgreSQL 16 并轮询健康状态；按需自动构建沙箱镜像
   `educode-sandbox:alpine`（支持 `--rebuild-sandbox` 强制重建）。
3. 后端自动准备：按需创建 `backend/.venv` 并安装依赖，自动执行 `alembic upgrade head` 迁移，
   在 `APP_ENV=development` 开发模式下幂等导入演示师生账号与课程种子题库（支持 `--no-seed` 跳过）。
4. 前端自动准备：检测到 `frontend/node_modules` 缺失时自动执行 `npm install`。
5. 双端并发守护与优雅回收：校验 `8000` / `5173` 端口无冲突后，同屏带彩色前缀启动 FastAPI 与 Vite，
   探针确认双端 HTTP `200` 就绪后自动打开浏览器（支持 `--no-browser` 与 `--smoke-test` 冒烟自检），
   `Ctrl+C` 或异常退出时按进程树完整清理子进程，杜绝端口残留。

用法示例（在 Code review system 仓库根目录执行）：
    .\\start.ps1
    python scripts/start_dev.py
    python scripts/start_dev.py --no-reload --no-seed
    python scripts/start_dev.py --smoke-test
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import platform
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
SANDBOX_DIR = REPO_ROOT / "sandbox"
ENV_FILE = REPO_ROOT / ".env"
ENV_EXAMPLE_FILE = REPO_ROOT / ".env.example"

IS_WINDOWS = platform.system().lower() == "windows"
DEFAULT_SANDBOX_IMAGE = "educode-sandbox:alpine"
DEFAULT_BACKEND_HOST = "127.0.0.1"
DEFAULT_BACKEND_PORT = 8000
DEFAULT_FRONTEND_HOST = "127.0.0.1"
DEFAULT_FRONTEND_PORT = 5173
DEFAULT_POSTGRES_PORT = 5432
POSTGRES_CONTAINER_NAME = "educode-postgres16"

_API_KEY_PLACEHOLDERS = frozenset({"", "填入你的API_KEY", "your_api_key_here", "replace_me"})

# ANSI 终端颜色（Windows 10+ PowerShell / Windows Terminal 原生支持）
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_BLUE = "\033[36m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_RED = "\033[31m"
C_MAGENTA = "\033[35m"

_PRINT_LOCK = threading.Lock()


def _configure_console_utf8() -> None:
    """确保 Windows PowerShell 5.1 / CMD 下中文日志输出无乱码，并开启 ANSI 颜色。"""
    if IS_WINDOWS:
        os.system("")  # 激活 Windows 控制台 VT100 ANSI 转义序列支持
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            with contextlib.suppress(Exception):
                reconf(encoding="utf-8", errors="replace")


def _log(tag: str, msg: str, color: str = C_BLUE) -> None:
    with _PRINT_LOCK:
        print(f"{color}{C_BOLD}[{tag}]{C_RESET} {msg}", flush=True)


def _info(msg: str) -> None:
    _log("EduCode", msg, C_BLUE)


def _ok(msg: str) -> None:
    _log("  OK   ", msg, C_GREEN)


def _warn(msg: str) -> None:
    _log(" WARN  ", msg, C_YELLOW)


def _err(msg: str) -> None:
    _log(" ERROR ", msg, C_RED)


def parse_dotenv(path: Path) -> dict[str, str]:
    """轻量读取 .env 键值（仅用于启动编排参数，进程环境变量优先级更高）。"""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, val = line.split("=", 1)
        k = key.strip()
        v = val.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        if k:
            result[k] = v
    return result


def get_cfg_value(dotenv_map: dict[str, str], key: str, default: str) -> str:
    """按 进程环境变量 > .env > 默认值 获取配置字符串。"""
    env_val = os.environ.get(key)
    if env_val is not None and env_val.strip():
        return env_val.strip()
    file_val = dotenv_map.get(key)
    if file_val is not None and file_val.strip():
        return file_val.strip()
    return default


def ensure_env_file() -> dict[str, str]:
    """确保仓库根目录存在 .env 文件，并提示检查 LLM_API_KEY（不回显密钥内容）。"""
    if not ENV_FILE.is_file():
        if not ENV_EXAMPLE_FILE.is_file():
            raise RuntimeError(f"未找到环境变量模板文件: {ENV_EXAMPLE_FILE}")
        raw_tpl = ENV_EXAMPLE_FILE.read_text(encoding="utf-8")
        # 首次生成 .env 时自动替换公开占位 JWT_SECRET 为高熵随机密钥（M-08）
        generated_secret = secrets.token_urlsafe(48)
        raw_tpl = raw_tpl.replace(
            "replace_with_at_least_32_bytes_random_secret_key",
            generated_secret,
        )
        ENV_FILE.write_text(raw_tpl, encoding="utf-8")
        if not IS_WINDOWS:
            with contextlib.suppress(OSError):
                os.chmod(ENV_FILE, 0o600)
        _warn(f"未检测到 .env，已从模板自动创建并生成随机 JWT_SECRET: {ENV_FILE}")

    dotenv_map = parse_dotenv(ENV_FILE)
    api_key = get_cfg_value(dotenv_map, "LLM_API_KEY", "")
    if api_key in _API_KEY_PLACEHOLDERS:
        _warn(
            "当前 .env 中的 LLM_API_KEY 尚未填入真实 DeepSeek 密钥："
            "系统仍可正常登录、发题与试运行公开用例（0 LLM），但正式 AI 初审将触发降级提示。"
        )
    else:
        _ok("已检测到 .env 配置文件与有效格式的 LLM_API_KEY")
    return dotenv_map


def _is_docker_ready() -> bool:
    try:
        res = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_docker_daemon() -> None:
    """检查 Docker 守护进程是否就绪；Windows 下支持自动尝试拉起 Docker Desktop。"""
    if shutil.which("docker") is None:
        raise RuntimeError("未检测到 `docker` 命令，请先安装 Docker Desktop 并加入系统 PATH。")

    if _is_docker_ready():
        _ok("Docker 守护进程已就绪")
        return

    if IS_WINDOWS:
        candidates = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Docker"
            / "Docker"
            / "Docker Desktop.exe",
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Docker"
            / "Docker Desktop.exe",
        ]
        desktop_exe = next((p for p in candidates if p.is_file()), None)
        if desktop_exe is not None:
            _info(f"Docker 尚未运行，正在自动启动 Docker Desktop ({desktop_exe}) ...")
            subprocess.Popen(
                [str(desktop_exe)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 75.0
            while time.monotonic() < deadline:
                time.sleep(2.5)
                if _is_docker_ready():
                    _ok("Docker Desktop 已启动就绪")
                    return

    raise RuntimeError("Docker 守护进程未运行，请先启动 Docker Desktop 后再重试。")


def _run_or_raise(cmd: list[str], *, cwd: Path, err_msg: str) -> None:
    if subprocess.run(cmd, cwd=str(cwd), check=False).returncode != 0:
        raise RuntimeError(err_msg)


def _is_tcp_port_open(host: str, port: int, timeout_sec: float = 0.5) -> bool:
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout_sec)
        return sock.connect_ex((probe_host, port)) == 0


def ensure_postgres_ready(pg_port: int) -> None:
    """启动 docker-compose PostgreSQL 16 服务并等待容器健康检查通过。"""
    _info("正在启动 PostgreSQL 16 容器 (docker compose up -d postgres) ...")
    _run_or_raise(
        ["docker", "compose", "up", "-d", "postgres"],
        cwd=REPO_ROOT,
        err_msg="启动 PostgreSQL 容器失败，请检查 docker-compose.yml 与端口占用。",
    )

    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        insp = subprocess.run(
            [
                "docker",
                "inspect",
                "--format",
                "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
                POSTGRES_CONTAINER_NAME,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        status_txt = (insp.stdout or "").strip().lower()
        if status_txt == "healthy" or (
            status_txt == "running" and _is_tcp_port_open("127.0.0.1", pg_port)
        ):
            _ok(f"PostgreSQL 16 已就绪 (127.0.0.1:{pg_port})")
            return
        time.sleep(1.0)

    raise RuntimeError(
        f"等待 PostgreSQL 16 容器 ({POSTGRES_CONTAINER_NAME}) 健康就绪超时（45s）。"
    )


def ensure_sandbox_image(image_name: str, force_rebuild: bool = False) -> None:
    """确保多语言加固沙箱镜像存在，缺失或指定 --rebuild-sandbox 时自动构建。"""
    if not force_rebuild:
        insp = subprocess.run(
            ["docker", "image", "inspect", image_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if insp.returncode == 0:
            _ok(f"加固沙箱镜像已就绪 ({image_name})")
            return

    _info(f"正在构建多语言加固沙箱镜像 {image_name} ...")
    _run_or_raise(
        ["docker", "build", "-t", image_name, str(SANDBOX_DIR)],
        cwd=REPO_ROOT,
        err_msg=f"构建沙箱镜像 {image_name} 失败。",
    )
    _ok(f"加固沙箱镜像构建完成 ({image_name})")


def _venv_python_path() -> Path:
    if IS_WINDOWS:
        return BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
    return BACKEND_DIR / ".venv" / "bin" / "python"


def ensure_backend_venv_and_deps() -> Path:
    """确保 backend/.venv 存在且核心运行时依赖（fastapi、uvicorn、alembic、ruff）已安装。"""
    venv_py = _venv_python_path()
    if not venv_py.is_file():
        _info("未检测到 backend/.venv，正在创建 Python 虚拟环境 ...")
        subprocess.run(
            [sys.executable, "-m", "venv", str(BACKEND_DIR / ".venv")],
            cwd=str(BACKEND_DIR),
            check=True,
        )

    probe = subprocess.run(
        [
            str(venv_py),
            "-c",
            "import fastapi, uvicorn, sqlalchemy, asyncpg, alembic, docker, openai, ruff",
        ],
        cwd=str(BACKEND_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if probe.returncode != 0:
        _info("正在安装后端与 AI 评审内核依赖 (pip install -e .) ...")
        _run_or_raise(
            [str(venv_py), "-m", "pip", "install", "-e", "."],
            cwd=BACKEND_DIR,
            err_msg="后端依赖安装失败，请检查网络连接或 Python 版本（需 >= 3.11）。",
        )

    _ok(f"后端虚拟环境与依赖已就绪 ({venv_py})")
    return venv_py


def run_db_migrations_and_seed(
    venv_py: Path,
    dotenv_map: dict[str, str],
    *,
    skip_seed: bool,
) -> None:
    """执行 Alembic 数据库异步迁移，并在 development 环境下按需导入幂等演示种子。"""
    _info("正在执行数据库迁移 (alembic upgrade head) ...")
    _run_or_raise(
        [str(venv_py), "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        err_msg="数据库迁移失败，请检查 DATABASE_URL 与 PostgreSQL 容器状态。",
    )
    _ok("数据库 12 张物理表结构已同步至最新版本")

    if skip_seed:
        _info("已按 --no-seed 参数跳过演示账号与题库种子导入")
        return

    app_env = get_cfg_value(dotenv_map, "APP_ENV", "development").lower()
    allow_demo_raw = get_cfg_value(dotenv_map, "ALLOW_DEMO_ACCOUNTS", "").lower()
    if app_env != "development":
        _info(f"当前 APP_ENV={app_env}（非 development），自动跳过演示账号种子初始化")
        return
    if allow_demo_raw in ("false", "0", "no"):
        _info("当前 ALLOW_DEMO_ACCOUNTS=false，自动跳过演示账号种子初始化")
        return

    _info("正在幂等同步演示师生账号、课程种子题库与公开题库 ...")
    _run_or_raise(
        [str(venv_py), "-m", "app.scripts.seed_db"],
        cwd=BACKEND_DIR,
        err_msg="种子题库导入失败。",
    )
    _ok("演示账号与课程种子题库已同步就绪")


def ensure_frontend_deps(force_install: bool = False) -> str:
    """检查 npm 可执行程序，并在 node_modules 缺失时自动安装前端依赖。"""
    npm_bin = shutil.which("npm.cmd" if IS_WINDOWS else "npm") or shutil.which("npm")
    if npm_bin is None:
        raise RuntimeError("未检测到 `npm` 命令，请先安装 Node.js 18+ 并加入系统 PATH。")

    vite_pkg = FRONTEND_DIR / "node_modules" / "vite"
    if force_install or not vite_pkg.is_dir():
        _info("正在安装前端依赖 (npm install) ...")
        _run_or_raise([npm_bin, "install"], cwd=FRONTEND_DIR, err_msg="前端 npm install 失败。")

    _ok("前端依赖已就绪")
    return npm_bin


def _find_listening_pid_windows(port: int) -> str | None:
    if not IS_WINDOWS:
        return None
    res = subprocess.run(
        ["netstat", "-ano", "-p", "tcp"],
        capture_output=True,
        text=True,
        check=False,
    )
    needle = f":{port}"
    for line in (res.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(needle) and parts[3].upper() == "LISTENING":
            return parts[4]
    return None


def _find_process_name_windows(pid: str | None) -> str | None:
    if not IS_WINDOWS or not pid:
        return None
    res = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    raw = (res.stdout or "").strip()
    if not raw or "=" in raw or raw.startswith("INFO:"):
        return None
    try:
        row = next(csv.reader(io.StringIO(raw)))
        return row[0] if row else None
    except StopIteration:
        return None


def resolve_available_port(
    host: str,
    preferred_port: int,
    service_label: str,
    *,
    strict: bool = False,
    max_attempts: int = 15,
) -> int:
    """优先使用默认端口；若已被其他软件（如本地代理）占用，非严格模式下自动顺延空闲端口。"""
    if not _is_tcp_port_open(host, preferred_port):
        return preferred_port

    pid_hint = _find_listening_pid_windows(preferred_port)
    proc_name = _find_process_name_windows(pid_hint)
    if proc_name and pid_hint:
        owner_desc = f"进程 {proc_name} (PID={pid_hint})"
    elif pid_hint:
        owner_desc = f"PID={pid_hint}"
    else:
        owner_desc = "其他进程"

    if strict:
        raise RuntimeError(
            f"{service_label} 目标端口 {host}:{preferred_port} 已被 {owner_desc} 占用，"
            "请先释放端口或去掉 --strict-ports 自动顺延端口。"
        )

    for candidate in range(preferred_port + 1, preferred_port + 1 + max_attempts):
        if not _is_tcp_port_open(host, candidate):
            _warn(
                f"{service_label} 默认端口 {host}:{preferred_port} 已被 {owner_desc} 占用，"
                f"已自动切换至空闲端口 {host}:{candidate}"
            )
            return candidate

    max_port = preferred_port + max_attempts
    raise RuntimeError(
        f"{service_label} 无法在 {preferred_port}~{max_port} 范围内找到空闲端口。"
    )


def _spawn_service_process(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    tag: str,
    color: str,
) -> subprocess.Popen[str]:
    popen_extra: dict[str, object] = {} if IS_WINDOWS else {"start_new_session": True}
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **popen_extra,  # type: ignore[arg-type]
    )
    threading.Thread(
        target=_stream_process_output,
        args=(proc, tag, color),
        daemon=True,
    ).start()
    return proc


def _stream_process_output(proc: subprocess.Popen[str], tag: str, color: str) -> None:
    """后台线程：逐行读取子进程合并输出并带模块前缀打印。"""
    if proc.stdout is None:
        return
    try:
        for raw_line in proc.stdout:
            text = raw_line.rstrip("\r\n")
            if text:
                _log(tag, text, color)
    except ValueError:
        pass


def _terminate_process_tree(proc: subprocess.Popen[str] | None, name: str) -> None:
    """跨平台终止子进程及其完整派生进程树（防止 uvicorn --reload / npm 留下孤儿进程）。"""
    if proc is None or proc.poll() is not None:
        return
    _info(f"正在停止 {name} (PID={proc.pid}) ...")
    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.wait(timeout=3.0)


def _wait_http_status(
    url: str,
    proc: subprocess.Popen[str],
    service_name: str,
    *,
    accepted_statuses: tuple[int, ...] = tuple(range(200, 400)),
    timeout_sec: float = 35.0,
) -> int:
    """轮询等待 HTTP 端点返回预期状态码，若子进程提前退出则立即报错。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(
                f"{service_name} 启动失败并提前退出 (exit_code={proc.returncode})，"
                "请查看上方日志定位原因。"
            )
        try:
            req = urllib.request.Request(url, method="GET")
            with opener.open(req, timeout=2.0) as resp:
                if resp.status in accepted_statuses:
                    return int(resp.status)
        except urllib.error.HTTPError as http_err:
            if http_err.code in accepted_statuses:
                return int(http_err.code)
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.4)

    raise RuntimeError(f"等待 {service_name} 就绪超时 ({url}, {timeout_sec:.0f}s)。")


def _print_ready_banner(
    *,
    frontend_url: str,
    backend_url: str,
    dotenv_map: dict[str, str],
) -> None:
    app_env = get_cfg_value(dotenv_map, "APP_ENV", "development").lower()
    allow_demo = get_cfg_value(dotenv_map, "ALLOW_DEMO_ACCOUNTS", "").lower() not in (
        "false",
        "0",
        "no",
    )
    lines = [
        "",
        f"{C_GREEN}{C_BOLD}======================================================================{C_RESET}",
        f"{C_GREEN}{C_BOLD}  EduCode · 面向课程作业的 AI 代码评审系统 已全部启动就绪！{C_RESET}",
        f"{C_GREEN}{C_BOLD}======================================================================{C_RESET}",
        f"  前端师生工作台 : {C_BOLD}{frontend_url}{C_RESET}",
        f"  后端 OpenAPI   : {C_BOLD}{backend_url}/docs{C_RESET}",
        f"  健康检查端点   : {backend_url}/health",
    ]
    if app_env == "development" and allow_demo:
        lines.extend(
            [
                "----------------------------------------------------------------------",
                "  本地演示账号：",
                "    管理员：admin / admin（账号管理与系统运维看板）",
                "    教师端：T2018042 / 123456（戴伟敏）",
                "    学生端：2023300057 / 123456（郑俊杰） / 2023300058 / 2023300059",
            ]
        )
    lines.extend(
        [
            "----------------------------------------------------------------------",
            (
                f"  按 {C_YELLOW}{C_BOLD}Ctrl + C{C_RESET} "
                "可一键优雅停止前后端服务（PostgreSQL 容器保持后台运行）"
            ),
            f"{C_GREEN}{C_BOLD}======================================================================{C_RESET}",
            "",
        ]
    )
    with _PRINT_LOCK:
        print("\n".join(lines), flush=True)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="EduCode AI 代码评审系统一键启动脚本（PostgreSQL + 沙箱镜像 + FastAPI + Vite）",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="服务就绪后不自动打开系统默认浏览器",
    )
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="跳过演示师生账号与课程种子题库的幂等同步",
    )
    parser.add_argument(
        "--no-reload",
        action="store_true",
        help="关闭后端 uvicorn 热重载（适合答辩演示等追求稳定性的场景）",
    )
    parser.add_argument(
        "--rebuild-sandbox",
        action="store_true",
        help="强制重新构建 educode-sandbox:alpine 加固沙箱镜像",
    )
    parser.add_argument(
        "--install-frontend",
        action="store_true",
        help="强制重新执行前端 npm install",
    )
    parser.add_argument(
        "--stop-db-on-exit",
        action="store_true",
        help="退出时同步停止 PostgreSQL Docker 容器",
    )
    parser.add_argument(
        "--down",
        action="store_true",
        help="仅停止后台 PostgreSQL 容器（docker compose stop postgres）并退出",
    )
    parser.add_argument(
        "--backend-port",
        type=int,
        default=None,
        help="覆盖 FastAPI 后端监听端口（默认 8000）",
    )
    parser.add_argument(
        "--frontend-port",
        type=int,
        default=None,
        help="覆盖 Vite 前端监听端口（默认 5173；被其他软件占用时自动顺延）",
    )
    parser.add_argument(
        "--strict-ports",
        action="store_true",
        help="强制锁定目标端口，若端口被占用则直接报错而不自动顺延",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="全链路启动自检模式：完成启动并确认前后端 HTTP 200 后自动清理退出",
    )
    return parser


def main() -> int:
    _configure_console_utf8()
    args = build_arg_parser().parse_args()

    if args.down:
        _info("正在停止 PostgreSQL 16 容器 (docker compose stop postgres) ...")
        res = subprocess.run(
            ["docker", "compose", "stop", "postgres"],
            cwd=str(REPO_ROOT),
            check=False,
        )
        if res.returncode == 0:
            _ok("PostgreSQL 16 容器已停止")
        return res.returncode

    dotenv_map = ensure_env_file()
    pg_port = int(get_cfg_value(dotenv_map, "POSTGRES_PORT", str(DEFAULT_POSTGRES_PORT)))
    sandbox_image = get_cfg_value(dotenv_map, "SANDBOX_IMAGE", DEFAULT_SANDBOX_IMAGE)
    backend_host = get_cfg_value(dotenv_map, "BACKEND_HOST", DEFAULT_BACKEND_HOST)
    preferred_backend_port = (
        int(args.backend_port)
        if args.backend_port is not None
        else int(get_cfg_value(dotenv_map, "BACKEND_PORT", str(DEFAULT_BACKEND_PORT)))
    )
    frontend_host = DEFAULT_FRONTEND_HOST
    preferred_frontend_port = (
        int(args.frontend_port)
        if args.frontend_port is not None
        else DEFAULT_FRONTEND_PORT
    )

    ensure_docker_daemon()
    ensure_postgres_ready(pg_port)
    ensure_sandbox_image(sandbox_image, force_rebuild=args.rebuild_sandbox)
    venv_py = ensure_backend_venv_and_deps()
    run_db_migrations_and_seed(venv_py, dotenv_map, skip_seed=args.no_seed)
    npm_bin = ensure_frontend_deps(force_install=args.install_frontend)

    backend_port = resolve_available_port(
        backend_host,
        preferred_backend_port,
        "FastAPI 后端",
        strict=args.strict_ports,
    )
    frontend_port = resolve_available_port(
        frontend_host,
        preferred_frontend_port,
        "Vite 前端",
        strict=args.strict_ports,
    )

    probe_backend_host = "127.0.0.1" if backend_host in ("0.0.0.0", "::", "") else backend_host
    backend_url = f"http://{probe_backend_host}:{backend_port}"
    frontend_url = f"http://{frontend_host}:{frontend_port}"

    child_env = os.environ.copy()
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["EDUCODE_BACKEND_URL"] = backend_url

    cors_set = {
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        frontend_url,
        f"http://localhost:{frontend_port}",
    }
    child_env["CORS_ORIGINS"] = json.dumps(sorted(cors_set))

    backend_cmd = [
        str(venv_py),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        backend_host,
        "--port",
        str(backend_port),
    ]
    if not args.no_reload and not args.smoke_test:
        backend_cmd.append("--reload")

    frontend_cmd = [
        npm_bin,
        "run",
        "dev",
        "--",
        "--host",
        frontend_host,
        "--port",
        str(frontend_port),
    ]

    backend_proc: subprocess.Popen[str] | None = None
    frontend_proc: subprocess.Popen[str] | None = None

    try:
        _info(f"正在启动 FastAPI 后端服务 ({backend_host}:{backend_port}) ...")
        backend_proc = _spawn_service_process(
            backend_cmd, cwd=BACKEND_DIR, env=child_env, tag="BACKEND ", color=C_MAGENTA
        )

        _wait_http_status(f"{backend_url}/health", backend_proc, "FastAPI 后端", timeout_sec=35.0)
        _ok(f"FastAPI 后端已就绪 ({backend_url}/health -> 200 OK)")

        _info(f"正在启动 Vite 前端开发服务器 ({frontend_host}:{frontend_port}) ...")
        frontend_proc = _spawn_service_process(
            frontend_cmd, cwd=FRONTEND_DIR, env=child_env, tag="FRONTEND", color=C_GREEN
        )

        _wait_http_status(f"{frontend_url}/", frontend_proc, "Vite 前端", timeout_sec=35.0)
        _wait_http_status(
            f"{frontend_url}/api/v1/auth/me",
            frontend_proc,
            "Vite -> FastAPI /api 代理",
            accepted_statuses=(200, 401),
            timeout_sec=15.0,
        )
        _ok(f"Vite 前端与 /api 代理已就绪 ({frontend_url}/ -> 200 OK)")

        if args.smoke_test:
            _ok(
                "一键启动全链路冒烟自检通过"
                f"（PostgreSQL + 沙箱 + 后端 {backend_url} + 前端 {frontend_url} 代理连通）！"
            )
            return 0

        _print_ready_banner(
            frontend_url=frontend_url,
            backend_url=backend_url,
            dotenv_map=dotenv_map,
        )

        if not args.no_browser:
            with contextlib.suppress(Exception):
                webbrowser.open(frontend_url)

        while True:
            time.sleep(0.6)
            if backend_proc.poll() is not None:
                _err(
                    f"FastAPI 后端进程意外退出 (exit_code={backend_proc.returncode})，"
                    "正在关闭联动服务..."
                )
                return backend_proc.returncode or 1
            if frontend_proc.poll() is not None:
                _err(
                    f"Vite 前端进程意外退出 (exit_code={frontend_proc.returncode})，"
                    "正在关闭联动服务..."
                )
                return frontend_proc.returncode or 1
    except KeyboardInterrupt:
        print("", flush=True)
        _info("收到中断信号 (Ctrl+C)，正在优雅停止前后端服务 ...")
        return 0
    finally:
        _terminate_process_tree(frontend_proc, "Vite 前端")
        _terminate_process_tree(backend_proc, "FastAPI 后端")
        if args.stop_db_on_exit:
            _info("正在按 --stop-db-on-exit 停止 PostgreSQL 容器 ...")
            subprocess.run(
                ["docker", "compose", "stop", "postgres"],
                cwd=str(REPO_ROOT),
                check=False,
            )
        _ok("服务清理完毕。")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        _err(str(exc))
        raise SystemExit(1) from exc
