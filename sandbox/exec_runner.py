"""容器内零第三方依赖双语言只读执行器（打入 educode-sandbox:alpine /runner/ 只读层）。

支持模式：
1. Python 3 函数模式：加载 /workspace/<filename>，按 entry_name 调用目标函数，
   使用 64KB 限长 BoundedStringIO 拦截刷屏输出，捕获 BaseException 并提取精确 1-based 行号。
2. C11 / C++17 main() 标准输入输出模式：调用 gcc / g++ 编译至 /build/a.out（限时 5s，
   -fmax-errors=5），逐条喂入 stdin（单条限时 2s，64KB 输出截断），精确映射异常信号退出码。
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

SENTINEL_START = "__EDUCODE_RESULT_START__"
SENTINEL_END = "__EDUCODE_RESULT_END__"
PRECOMPILED_BIN_PATH = Path("/runner_bin/app_bin")
_VALID_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_CAPTURE_CHARS = 65536  # 64 KB 单流捕获上限
MAX_WORKER_RESULT_BYTES = 256 * 1024  # 256 KB 子进程私有通道结果上限（严格小于宿主机 512 KB 日志上限）
MAX_ENVELOPE_BYTES = 256 * 1024  # 256 KB 哨兵 JSON 载荷上限
_RESULT_FD_ENV_KEY = "_EDUCODE_RESULT_FD"
_RUNNER_PID = os.getpid()
_REAL_STDOUT = sys.__stdout__

SIGNAL_HINTS: dict[int, str] = {
    134: "SIGABRT (134) 异常中止（请排查 assert 断言失败或非法内存释放）",
    136: "SIGFPE (136) 算术异常/除零（请排查整数除零或取模零）",
    137: "OOM/SIGKILL (137) 内存超限或被强制终止",
    139: "SIGSEGV (139) 段错误/非法内存访问（请排查数组越界、空指针解引用或栈溢出）",
}


def _normalize_newlines(text: str) -> str:
    """统一将 CRLF / CR 归一化为 LF (\n)。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _build_sentinel_pair(nonce: str = "") -> tuple[str, str]:
    """生成容器输出定界哨兵对；未传或传空串时保持旧版哨兵 100% 向后兼容。"""
    cleaned = nonce.strip()
    if not cleaned:
        return SENTINEL_START, SENTINEL_END
    if not _VALID_NONCE_RE.match(cleaned):
        raise ValueError("Invalid sentinel nonce format")
    return (
        f"===EDUCODE_RESULT_BEGIN_{cleaned}===",
        f"===EDUCODE_RESULT_END_{cleaned}===",
    )


class BoundedStringIO(io.StringIO):
    """限长内存字符流：拦截学生 print() 死循环刷屏，防止在超时前撑爆容器 256MB 内存。"""

    def __init__(self, limit: int = MAX_CAPTURE_CHARS) -> None:
        super().__init__()
        self._limit = limit
        self._written = 0
        self.truncated = False

    def write(self, s: str) -> int:
        if not s:
            return 0
        norm = _normalize_newlines(s)
        if self._written >= self._limit:
            self.truncated = True
            return len(s)
        remain = self._limit - self._written
        chunk = norm[:remain]
        super().write(chunk)
        self._written += len(chunk)
        if len(norm) > remain:
            self.truncated = True
        return len(s)

    def getvalue_bounded(self) -> str:
        val = _normalize_newlines(super().getvalue())
        if len(val) > self._limit:
            return val[: self._limit]
        return val


def _to_json_safe(val: Any, depth: int = 0) -> Any:
    """递归转换为严格符合 RFC 8259 JSON 标准的值，同时保持 bool 与 int 严格区分。"""
    if depth > 64:
        return repr(val)
    if val is None:
        return None
    if type(val) is bool:
        return val
    if type(val) is int:
        return val
    if type(val) is float:
        if math.isnan(val) or math.isinf(val):
            return repr(val)
        return val
    if type(val) is str:
        return _normalize_newlines(val)
    if isinstance(val, (list, tuple)):
        return [_to_json_safe(item, depth + 1) for item in val]
    if isinstance(val, (set, frozenset)):
        return [_to_json_safe(item, depth + 1) for item in val]
    if isinstance(val, dict):
        return {str(k): _to_json_safe(v, depth + 1) for k, v in val.items()}
    return repr(val)


def _extract_student_error_line(exc: BaseException, solution_path: Path) -> int | None:
    """从异常回溯帧中过滤提取学生源文件的精确 1-based 行号。"""
    resolved_target = solution_path.resolve()
    if isinstance(exc, SyntaxError):
        if exc.lineno is not None:
            return int(exc.lineno)
    tb = exc.__traceback__
    if tb is None:
        return None
    frames = traceback.extract_tb(tb)
    matched = []
    for frame in frames:
        try:
            if Path(frame.filename).resolve() == resolved_target:
                matched.append(frame)
        except OSError:
            if frame.filename == str(solution_path):
                matched.append(frame)
    if matched and matched[-1].lineno is not None:
        return int(matched[-1].lineno)
    return None


def _invoke_student_function(fn: Any, case_input: Any) -> Any:
    """按函数签名智能解包并调用学生入口函数。

    调用约定：
    1. 若 case_input 为 {"args": [...], "kwargs": {...}} 包装字典（且目标函数参数不含
       args/kwargs），按 args/kwargs 解包；
    2. 若 case_input 为非空 dict 且其 keys 是目标函数命名参数集合的子集，按 fn(**case_input) 调用；
       若为空 dict {} 且目标函数无位置参数，按 fn() 调用；否则按单参数 fn(case_input) 调用；
    3. 若目标函数 required_args > 1（或仅含 *args）且 case_input 为 list/tuple，按 * 解包调用；
    4. 其余情况（如单列表参数 merge_intervals(intervals)）一律按单参数 fn(case_input) 调用。
    """
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    named_params = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    pos_params = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    required_pos = sum(1 for p in pos_params if p.default is inspect.Parameter.empty)
    total_pos = len(pos_params)
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)

    if isinstance(case_input, dict):
        keys = set(case_input.keys())
        if (
            keys
            and keys.issubset({"args", "kwargs"})
            and not keys.issubset(named_params)
            and isinstance(case_input.get("args", []), (list, tuple))
            and isinstance(case_input.get("kwargs", {}), dict)
        ):
            return fn(*case_input.get("args", []), **case_input.get("kwargs", {}))
        if keys and named_params and keys.issubset(named_params):
            return fn(**case_input)
        if not keys and total_pos == 0 and not has_varargs:
            return fn()
        return fn(case_input)

    if isinstance(case_input, (list, tuple)):
        if required_pos > 1 or (total_pos == 0 and has_varargs):
            return fn(*case_input)
        return fn(case_input)

    return fn(case_input)


def _run_python_single_case(
    solution_path: Path,
    entry_name: str | None,
    case_input: Any,
) -> dict[str, Any]:
    """在独立容器内执行单条 Python 函数模式测试用例（零其他用例接触）。"""
    load_out = BoundedStringIO()
    load_err = BoundedStringIO()

    spec = importlib.util.spec_from_file_location("student_solution", str(solution_path))
    if spec is None or spec.loader is None:
        return {
            "status": "runtime_error",
            "result": None,
            "load_error": f"ImportError: 无法加载源文件 {solution_path.name}",
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": f"ImportError: 无法加载源文件 {solution_path.name}",
        }

    module = importlib.util.module_from_spec(spec)
    try:
        with contextlib.redirect_stdout(load_out), contextlib.redirect_stderr(load_err):
            spec.loader.exec_module(module)
        if os.getpid() != _RUNNER_PID:
            os._exit(1)
    except MemoryError:
        os._exit(137)
    except BaseException as top_exc:
        if os.getpid() != _RUNNER_PID:
            os._exit(1)
        err_line = _extract_student_error_line(top_exc, solution_path)
        err_msg = f"{type(top_exc).__name__}: {top_exc}"
        return {
            "status": "runtime_error",
            "result": None,
            "load_error": err_msg,
            "load_error_line": err_line,
            "student_stdout": load_out.getvalue_bounded(),
            "student_stderr": (load_err.getvalue_bounded() + "\n" + err_msg).strip(),
        }

    if not entry_name:
        return {
            "status": "runtime_error",
            "result": None,
            "load_error": "ValueError: Python 函数模式未指定 entry_name",
            "load_error_line": None,
            "student_stdout": load_out.getvalue_bounded(),
            "student_stderr": load_err.getvalue_bounded(),
        }

    fn = getattr(module, entry_name, None)
    if fn is None or not callable(fn):
        msg = f"AttributeError: 未找到可调用的入口函数 '{entry_name}'"
        return {
            "status": "runtime_error",
            "result": None,
            "load_error": msg,
            "load_error_line": 1,
            "student_stdout": load_out.getvalue_bounded(),
            "student_stderr": (load_err.getvalue_bounded() + "\n" + msg).strip(),
        }

    case_out = BoundedStringIO()
    case_err = BoundedStringIO()
    try:
        with contextlib.redirect_stdout(case_out), contextlib.redirect_stderr(case_err):
            raw_val = _invoke_student_function(fn, case_input)
        if os.getpid() != _RUNNER_PID:
            os._exit(1)
        return {
            "status": "ok",
            "result": {
                "output": _to_json_safe(raw_val),
                "actual_type": type(raw_val).__name__,
                "error": None,
                "line": None,
                "stdout": case_out.getvalue_bounded(),
                "stderr": case_err.getvalue_bounded(),
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": load_out.getvalue_bounded(),
            "student_stderr": load_err.getvalue_bounded(),
        }
    except MemoryError:
        os._exit(137)
    except BaseException as exc:
        if os.getpid() != _RUNNER_PID:
            os._exit(1)
        err_line = _extract_student_error_line(exc, solution_path)
        err_text = f"{type(exc).__name__}: {exc}"
        return {
            "status": "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": _normalize_newlines(err_text)[:2000],
                "line": err_line,
                "stdout": case_out.getvalue_bounded(),
                "stderr": case_err.getvalue_bounded(),
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": load_out.getvalue_bounded(),
            "student_stderr": load_err.getvalue_bounded(),
        }


def _run_binary_bounded(
    bin_path: str,
    stdin_text: str,
    timeout_sec: float = 2.0,
    max_bytes: int = MAX_CAPTURE_CHARS,
) -> tuple[int | None, str, str, bool]:
    """运行编译产物 /build/a.out，限制单条耗时与 stdout/stderr 内存捕获上限（64 KB）。"""
    proc = subprocess.Popen(
        [bin_path],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_len = 0
    err_len = 0

    def _drain_pipe(pipe: Any, sink: list[bytes], is_out: bool) -> None:
        nonlocal out_len, err_len
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                cur = out_len if is_out else err_len
                if cur < max_bytes:
                    keep = chunk[: max_bytes - cur]
                    sink.append(keep)
                    if is_out:
                        out_len += len(keep)
                    else:
                        err_len += len(keep)
        finally:
            with contextlib.suppress(OSError):
                pipe.close()

    t_out = threading.Thread(target=_drain_pipe, args=(proc.stdout, out_chunks, True), daemon=True)
    t_err = threading.Thread(target=_drain_pipe, args=(proc.stderr, err_chunks, False), daemon=True)
    t_out.start()
    t_err.start()

    if proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text.encode("utf-8", errors="replace"))
        except BrokenPipeError:
            pass
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                proc.stdin.close()

    timed_out = False
    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=1.0)

    t_out.join(timeout=1.0)
    t_err.join(timeout=1.0)

    out_str = _normalize_newlines(b"".join(out_chunks).decode("utf-8", errors="replace"))
    err_str = _normalize_newlines(b"".join(err_chunks).decode("utf-8", errors="replace"))
    return proc.returncode, out_str[:max_bytes], err_str[:max_bytes], timed_out


def _map_clike_exit_error(returncode: int, err_txt: str) -> tuple[int, str]:
    """将 C/C++ 子进程信号/退出码精确映射为友好中文诊断消息。"""
    norm_code = (128 - returncode) if returncode < 0 else returncode
    if norm_code in SIGNAL_HINTS:
        return norm_code, SIGNAL_HINTS[norm_code]
    detail = err_txt.strip()[:400]
    if detail:
        return norm_code, f"非零退出码 ({norm_code}): {detail}"
    return norm_code, f"非零退出码 ({norm_code})"


def _compile_clike_source(
    solution_path: Path,
    language: str,
    output_bin_path: Path | None = None,
) -> dict[str, Any]:
    """将 C11 / C++17 源码编译至容器内存 /build/a.out，并按需导出至挂载路径供多用例只读复用。"""
    build_bin = Path("/build/a.out")
    if language == "c":
        compiler_cmd = [
            "gcc",
            "-std=c11",
            "-O2",
            "-Wall",
            "-fmax-errors=5",
            str(solution_path),
            "-o",
            str(build_bin),
            "-lm",
        ]
    else:
        compiler_cmd = [
            "g++",
            "-std=c++17",
            "-O2",
            "-Wall",
            "-fmax-errors=5",
            "-ftemplate-depth=128",
            "-ftemplate-backtrace-limit=5",
            str(solution_path),
            "-o",
            str(build_bin),
        ]

    # 使用 Popen + 有界线程读取 stderr，防止海量编译告警在 5s 内撑爆容器 256 MB 内存（M-09）
    proc = subprocess.Popen(
        compiler_cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    err_chunks: list[bytes] = []

    def _drain_comp_err() -> None:
        total = 0
        assert proc.stderr is not None
        try:
            while True:
                chunk = proc.stderr.read(8192)
                if not chunk:
                    break
                if total < MAX_CAPTURE_CHARS:
                    keep = chunk[: MAX_CAPTURE_CHARS - total]
                    err_chunks.append(keep)
                    total += len(keep)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                proc.stderr.close()

    t_err = threading.Thread(target=_drain_comp_err, daemon=True)
    t_err.start()
    try:
        rc = proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=1.0)
        t_err.join(timeout=0.5)
        msg = "编译超过 5s 时限（请排查宏展开炸弹或深层模板递归）"
        return {
            "status": "compile_error",
            "exit_code": 1,
            "result": None,
            "compile_stderr": msg,
            "student_stdout": "",
            "student_stderr": msg,
        }
    t_err.join(timeout=0.5)

    comp_stderr = _normalize_newlines(
        b"".join(err_chunks).decode("utf-8", errors="replace")
    )[:MAX_CAPTURE_CHARS]
    if rc != 0:
        return {
            "status": "compile_error",
            "exit_code": int(rc),
            "result": None,
            "compile_stderr": comp_stderr,
            "student_stdout": "",
            "student_stderr": comp_stderr,
        }

    if output_bin_path is not None and output_bin_path.resolve() != build_bin.resolve():
        output_bin_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(build_bin, output_bin_path)
        with contextlib.suppress(OSError):
            os.chmod(output_bin_path, 0o755)

    return {
        "status": "ok",
        "exit_code": 0,
        "result": None,
        "compile_stderr": comp_stderr,
        "student_stdout": "",
        "student_stderr": comp_stderr,
    }


def _run_clike_single_case(
    solution_path: Path,
    language: str,
    raw_input: Any,
    timeout_sec: float = 4.0,
) -> dict[str, Any]:
    """在独立容器内执行单条 C11 / C++17 main() 测试用例（优先复用只读预编译二进制）。"""
    bin_path = "/build/a.out"
    comp_stderr = ""

    if PRECOMPILED_BIN_PATH.is_file():
        try:
            shutil.copyfile(PRECOMPILED_BIN_PATH, bin_path)
            os.chmod(bin_path, 0o755)
        except OSError as exc:
            err_detail = f"加载预编译可执行文件失败: {type(exc).__name__}"
            return {
                "status": "runtime_error",
                "result": {
                    "output": None,
                    "actual_type": None,
                    "error": err_detail,
                    "line": None,
                    "stdout": "",
                    "stderr": err_detail,
                },
                "compile_stderr": "",
                "student_stdout": "",
                "student_stderr": err_detail,
            }
    else:
        comp_res = _compile_clike_source(solution_path, language)
        if comp_res["status"] != "ok":
            return comp_res
        comp_stderr = str(comp_res.get("compile_stderr") or "")

    effective_case_timeout = max(0.5, min(30.0, float(timeout_sec)))
    stdin_str = _normalize_newlines(raw_input if isinstance(raw_input, str) else str(raw_input))
    rc, out_txt, err_txt, timed_out = _run_binary_bounded(
        bin_path,
        stdin_str,
        timeout_sec=effective_case_timeout,
        max_bytes=MAX_CAPTURE_CHARS,
    )
    if timed_out:
        return {
            "status": "timeout",
            "result": {
                "output": None,
                "actual_type": None,
                "error": (
                    f"单条用例运行超过 {effective_case_timeout:g}s 时限"
                    "（请排查死循环、时间复杂度过高或输入读取阻塞）"
                ),
                "line": None,
                "stdout": out_txt,
                "stderr": err_txt,
            },
            "compile_stderr": comp_stderr,
            "student_stdout": "",
            "student_stderr": comp_stderr,
        }

    exit_rc = 0 if rc is None else int(rc)
    if exit_rc != 0:
        norm_code, hint = _map_clike_exit_error(exit_rc, err_txt)
        return {
            "status": "oom" if norm_code == 137 else "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": hint,
                "exit_code": norm_code,
                "line": None,
                "stdout": out_txt,
                "stderr": err_txt,
            },
            "compile_stderr": comp_stderr,
            "student_stdout": "",
            "student_stderr": comp_stderr,
        }

    return {
        "status": "ok",
        "result": {
            "output": out_txt,
            "actual_type": "str",
            "error": None,
            "exit_code": 0,
            "line": None,
            "stdout": out_txt,
            "stderr": err_txt,
        },
        "compile_stderr": comp_stderr,
        "student_stdout": "",
        "student_stderr": comp_stderr,
    }


def _write_all_fd(fd: int, data: bytes) -> None:
    """将完整字节流写入私有管道文件描述符。"""
    view = memoryview(data)
    written = 0
    total = len(data)
    while written < total:
        n = os.write(fd, view[written:])
        if n <= 0:
            raise OSError("Short write on private result channel")
        written += n


def _drain_fd_bounded(
    fd: int,
    sink: list[bytes],
    max_bytes: int,
    *,
    stop_on_newline: bool = False,
) -> None:
    """有界读取原始文件描述符，防止子进程刷屏撑爆内存或被 fork 孙进程阻塞。"""
    total = 0
    try:
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            if total < max_bytes:
                keep = chunk[: max_bytes - total]
                sink.append(keep)
                total += len(keep)
            if stop_on_newline and b"\n" in chunk:
                break
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def _run_python_worker_main() -> None:
    """Python 隔离工作子进程入口：剥离 sys.argv 与私有 FD 环境变量，通过私有管道回传结果。"""
    fd_raw = os.environ.pop(_RESULT_FD_ENV_KEY, "")
    if not fd_raw.isdigit() or len(sys.argv) < 4:
        os._exit(2)

    result_fd = int(fd_raw)
    solution_path = Path(sys.argv[2]).resolve()
    case_path = Path(sys.argv[3]).resolve()

    # 彻底剥离 sys.argv，防止学生代码读取任何 runner 参数或 sentinel nonce
    sys.argv[:] = [str(solution_path)]

    payload = json.loads(case_path.read_text(encoding="utf-8"))
    entry_name = payload.get("entry_name")
    case_input = payload.get("input")

    envelope = _run_python_single_case(solution_path, entry_name, case_input)
    if os.getpid() != _RUNNER_PID:
        os._exit(1)

    raw_bytes = (
        json.dumps(envelope, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
    )
    try:
        _write_all_fd(result_fd, raw_bytes)
    finally:
        with contextlib.suppress(OSError):
            os.close(result_fd)


def _run_python_in_subprocess(
    solution_path: Path,
    case_path: Path,
) -> dict[str, Any]:
    """在独立子进程中执行 Python 学生代码，物理隔离 Nonce 与容器 stdout，仅采信私有通道结果。"""
    result_r_fd, result_w_fd = os.pipe()
    child_env = dict(os.environ)
    child_env[_RESULT_FD_ENV_KEY] = str(result_w_fd)

    worker_cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--python-worker",
        str(solution_path),
        str(case_path),
    ]

    try:
        proc = subprocess.Popen(
            worker_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
            close_fds=True,
            pass_fds=(result_w_fd,),
        )
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(result_r_fd)
        with contextlib.suppress(OSError):
            os.close(result_w_fd)
        raise

    # 父进程立即关闭写端，确保子进程异常退出时读端及时感知 EOF
    with contextlib.suppress(OSError):
        os.close(result_w_fd)

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    res_chunks: list[bytes] = []

    def _drain_stream(pipe: Any, sink: list[bytes], max_bytes: int) -> None:
        total = 0
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                if total < max_bytes:
                    keep = chunk[: max_bytes - total]
                    sink.append(keep)
                    total += len(keep)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                pipe.close()

    t_out = threading.Thread(
        target=_drain_stream,
        args=(proc.stdout, out_chunks, MAX_CAPTURE_CHARS),
        daemon=True,
    )
    t_err = threading.Thread(
        target=_drain_stream,
        args=(proc.stderr, err_chunks, MAX_CAPTURE_CHARS),
        daemon=True,
    )
    t_res = threading.Thread(
        target=_drain_fd_bounded,
        args=(result_r_fd, res_chunks, MAX_WORKER_RESULT_BYTES),
        kwargs={"stop_on_newline": True},
        daemon=True,
    )
    t_out.start()
    t_err.start()
    t_res.start()

    rc = proc.wait()
    t_res.join(timeout=1.0)
    t_out.join(timeout=0.5)
    t_err.join(timeout=0.5)

    child_stdout = _normalize_newlines(
        b"".join(out_chunks).decode("utf-8", errors="replace")
    )[:MAX_CAPTURE_CHARS]
    child_stderr = _normalize_newlines(
        b"".join(err_chunks).decode("utf-8", errors="replace")
    )[:MAX_CAPTURE_CHARS]
    raw_result_bytes = b"".join(res_chunks)

    norm_code = (128 - rc) if rc < 0 else int(rc)
    if norm_code == 137:
        return {
            "status": "oom",
            "result": {
                "output": None,
                "actual_type": None,
                "error": SIGNAL_HINTS[137],
                "exit_code": 137,
                "line": None,
                "stdout": child_stdout,
                "stderr": child_stderr,
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": "",
        }

    if rc != 0 or not raw_result_bytes or b"\n" not in raw_result_bytes:
        hint = (
            SIGNAL_HINTS.get(norm_code)
            or f"进程异常提前退出 (exit_code={norm_code})，未返回函数执行结果"
        )
        return {
            "status": "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": hint,
                "exit_code": norm_code,
                "line": None,
                "stdout": child_stdout,
                "stderr": child_stderr,
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": "",
        }

    line_bytes = raw_result_bytes.split(b"\n", 1)[0]
    try:
        parsed = json.loads(line_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return {
            "status": "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": "沙箱子进程私有通道返回格式非法或超限",
                "exit_code": norm_code,
                "line": None,
                "stdout": child_stdout,
                "stderr": child_stderr,
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": "",
        }

    if not isinstance(parsed, dict) or "status" not in parsed:
        return {
            "status": "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": "沙箱子进程私有通道载荷结构非法",
                "exit_code": norm_code,
                "line": None,
                "stdout": child_stdout,
                "stderr": child_stderr,
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": "",
        }

    return parsed


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--python-worker":
        _run_python_worker_main()
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "--compile-only":
        if len(sys.argv) < 5:
            sys.__stderr__.write(
                "Usage: python3 /runner/exec_runner.py --compile-only "
                "<c|cpp> <source_file> <output_bin> [sentinel_nonce]\n"
            )
            sys.exit(2)
        language = str(sys.argv[2]).strip().lower()
        solution_path = Path(sys.argv[3]).resolve()
        output_bin_path = Path(sys.argv[4]).resolve()
        sentinel_nonce = sys.argv[5] if len(sys.argv) >= 6 else ""
        envelope = _compile_clike_source(solution_path, language, output_bin_path)
    else:
        if len(sys.argv) < 3:
            sys.__stderr__.write(
                "Usage: python3 /runner/exec_runner.py "
                "<source_file> <case_json> [sentinel_nonce]\n"
            )
            sys.exit(2)

        solution_path = Path(sys.argv[1]).resolve()
        case_path = Path(sys.argv[2]).resolve()
        sentinel_nonce = sys.argv[3] if len(sys.argv) >= 4 else ""
        case_timeout = 4.0
        if len(sys.argv) >= 5:
            with contextlib.suppress(ValueError):
                case_timeout = max(0.5, min(30.0, float(sys.argv[4])))

        payload = json.loads(case_path.read_text(encoding="utf-8"))
        language = str(payload.get("language", "python")).lower()
        case_input = payload.get("input")

        if language in ("c", "cpp"):
            envelope = _run_clike_single_case(
                solution_path,
                language,
                case_input,
                timeout_sec=case_timeout,
            )
        else:
            envelope = _run_python_in_subprocess(solution_path, case_path)

    if os.getpid() != _RUNNER_PID:
        os._exit(1)

    sentinel_start, sentinel_end = _build_sentinel_pair(sentinel_nonce)
    serialized = json.dumps(envelope, ensure_ascii=False, allow_nan=False)
    if len(serialized.encode("utf-8")) > MAX_ENVELOPE_BYTES:
        oversized_envelope = {
            "status": "runtime_error",
            "result": {
                "output": None,
                "actual_type": None,
                "error": "程序返回值或输出体积超过安全上限（256 KB）",
                "line": None,
                "stdout": "",
                "stderr": "",
            },
            "load_error": None,
            "load_error_line": None,
            "student_stdout": "",
            "student_stderr": "",
        }
        serialized = json.dumps(oversized_envelope, ensure_ascii=False, allow_nan=False)
    out_stream = _REAL_STDOUT or sys.__stdout__
    out_stream.write(f"\n{sentinel_start}\n{serialized}\n{sentinel_end}\n")
    out_stream.flush()


if __name__ == "__main__":
    main()
