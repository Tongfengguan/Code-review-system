"""Step 1 零 LLM 前置静态/编译取证与双短路门控模块（static_analyzer.py）。

核心职责：
1. 通用体积（<= 64 KB）与非空校验、换行符 LF 归一化；
2. Python 3 分支：原生 ast.parse 防 Parser DoS 语法解析、顶层函数签名提取与入口签名门控比对、
   圈复杂度与最大循环嵌套深度估算、高危调用（eval/exec/os.system/subprocess.* 等）检测、
   异步子进程调用 Ruff (--isolated --output-format=json) 采集规范与未定义变量告警；
3. C / C++ 分支：强制调用加固无网只读容器（educode-sandbox:alpine）内的 gcc / g++ -fsyntax-only
   执行零运行编译诊断（严禁在宿主机直接调用编译器以防 #include 宿主机文件探测或宏炸弹），
   解析精确行列号并采集高危系统调用与基础复杂度指标。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib
import importlib.util
import json
import re
import sys
from typing import Any, Literal

from docker.errors import DockerException

from review_engine.sandbox_runner import (
    SANDBOX_INFRA_ERROR_MSG,
    SandboxRuntimeConfig,
    get_sandbox_config,
    run_command_on_source_in_sandbox,
    validate_safe_filename,
)
from review_engine.schemas import (
    MAX_SOURCE_BYTES,
    DetectedFunctionSignature,
    EntrySignatureSpec,
    ProgrammingLanguage,
    StaticAnalysisResult,
    StaticIssue,
)

__all__ = [
    "RuffExecutionError",
    "RuffUnavailableError",
    "analyze_static",
    "ensure_ruff_available",
]


class RuffExecutionError(RuntimeError):
    """Ruff 静态分析执行失败或输出异常（严禁静默吞错并返回无问题）。"""


class RuffUnavailableError(RuffExecutionError):
    """缺少运行时静态分析依赖 Ruff 或其可执行文件不可用。"""


def ensure_ruff_available() -> None:
    """校验当前 Python 运行环境中已安装且可定位 Ruff 可执行程序，缺失时立即显式报错。"""
    if importlib.util.find_spec("ruff") is None:
        raise RuffUnavailableError(
            "缺少运行时静态分析依赖 `ruff`，请先在 backend 目录执行 `pip install -e .` 安装依赖。"
        )
    try:
        ruff_mod = importlib.import_module("ruff")
        find_bin = getattr(ruff_mod, "find_ruff_bin", None)
        if callable(find_bin):
            bin_path = find_bin()
            if not bin_path:
                raise RuffUnavailableError("已安装 `ruff` 包但无法定位可执行文件。")
    except RuffUnavailableError:
        raise
    except Exception as exc:
        raise RuffUnavailableError(f"运行时静态分析依赖 `ruff` 不可用: {exc}") from exc

_PY_BUILTIN_RISKY_FUNCS = frozenset({"eval", "exec", "compile", "__import__"})
_PY_OS_RISKY_ATTRS = frozenset(
    {
        "system",
        "popen",
        "fork",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
        "execl",
        "execle",
        "execlp",
        "execlpe",
        "execv",
        "execve",
        "execvp",
        "execvpe",
    }
)
_RUFF_SELECT_RULES = "E,F,W,B,S,C90,SIM"
_RUFF_ERROR_CODES = frozenset({"F821", "F822", "F823", "E999"})

_GCC_WORKSPACE_DIAG_RE = re.compile(
    r"^/workspace/[^:\n]+:(\d+):(?:(\d+):)?\s*(fatal error|error|warning|note):\s*(.+)$",
    re.MULTILINE,
)
_GCC_ANY_DIAG_RE = re.compile(
    r"^([^:\n]+):(\d+):(?:(\d+):)?\s*(fatal error|error|warning|note):\s*(.+)$",
    re.MULTILINE,
)
_GCC_INCLUDE_FROM_RE = re.compile(
    r"In file included from /workspace/[^:\n]+:(\d+)(?::(\d+))?:",
)
_GCC_WARN_FLAG_RE = re.compile(r"\[(-W[A-Za-z0-9_+=-]+)\]\s*$")

_CLIKE_COMMENT_OR_STR_RE = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
)
_CLIKE_RISKY_CALL_RE = re.compile(
    r"\b(system|popen|fork|vfork|execl|execle|execlp|execv|execve|execvp|asm|__asm__)\s*\("
)
_CLIKE_DECISION_RE = re.compile(r"\b(?:if|for|while|case|catch)\b|&&|\|\||\?")
_CLIKE_LOOP_TOKEN_RE = re.compile(r"\b(?:for|while)\b|\{|\}")


def _normalize_newlines(text: str) -> str:
    """将 Windows CRLF / CR 统一归一化为 LF (\n)。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _default_source_tag(
    language: ProgrammingLanguage,
) -> Literal["ast", "gcc", "g++"]:
    if language == "python":
        return "ast"
    if language == "c":
        return "gcc"
    return "g++"


def _resolve_filename(filename: str | None, language: ProgrammingLanguage) -> str:
    """校验文件名路径穿越风险并确保扩展名与目标语言编译器兼容。"""
    if filename is not None and filename.strip():
        safe = validate_safe_filename(filename)
    else:
        safe = (
            "solution.py"
            if language == "python"
            else ("main.c" if language == "c" else "main.cpp")
        )

    lower = safe.lower()
    if language == "python" and not lower.endswith(".py"):
        return "solution.py"
    if language == "c" and not lower.endswith(".c"):
        return "main.c"
    if language == "cpp" and not lower.endswith((".cpp", ".cc", ".cxx")):
        return "main.cpp"
    return safe


def _normalize_entry_signature(
    entry_signature: EntrySignatureSpec | dict[str, Any] | None,
) -> EntrySignatureSpec | None:
    if entry_signature is None:
        return None
    if isinstance(entry_signature, EntrySignatureSpec):
        return entry_signature
    if isinstance(entry_signature, dict):
        if not entry_signature or not entry_signature.get("name"):
            return None
        return EntrySignatureSpec.model_validate(entry_signature)
    return None


def _clamp_line(line: int | None, total_lines: int) -> int:
    if line is None or line < 1:
        return 1
    return min(total_lines, line)


def _collect_issue_lines(issues: list[StaticIssue], total_lines: int) -> list[int]:
    """汇总所有静态诊断涉及的合法行号区间（去重升序），供 L1 证据行号锚定使用。"""
    lines: set[int] = set()
    for iss in issues:
        start = _clamp_line(iss.line, total_lines)
        end = _clamp_line(iss.end_line if iss.end_line is not None else iss.line, total_lines)
        if end < start:
            end = start
        for ln in range(start, end + 1):
            lines.add(ln)
    return sorted(lines)


class _PythonFuncMeta:
    """内部辅助结构：保存顶层函数的参数细节以执行精确入口签名门控比对。"""

    __slots__ = (
        "signature",
        "pos_required",
        "kw_required",
        "pos_total",
        "declared_total",
        "has_vararg",
        "has_kwarg",
    )

    def __init__(
        self,
        signature: DetectedFunctionSignature,
        *,
        pos_required: int,
        kw_required: int,
        pos_total: int,
        declared_total: int,
        has_vararg: bool,
        has_kwarg: bool,
    ) -> None:
        self.signature = signature
        self.pos_required = pos_required
        self.kw_required = kw_required
        self.pos_total = pos_total
        self.declared_total = declared_total
        self.has_vararg = has_vararg
        self.has_kwarg = has_kwarg


def _extract_python_top_level_functions(
    tree: ast.Module,
    total_lines: int,
) -> list[_PythonFuncMeta]:
    """提取顶层函数定义（FunctionDef / AsyncFunctionDef）及其必选/总参数个数。"""
    metas: list[_PythonFuncMeta] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = node.args
        pos_total = len(args.posonlyargs) + len(args.args)
        pos_required = max(0, pos_total - len(args.defaults))
        kw_required = sum(1 for d in args.kw_defaults if d is None)
        required_args = pos_required + kw_required
        declared_total = pos_total + len(args.kwonlyargs)
        has_vararg = args.vararg is not None
        has_kwarg = args.kwarg is not None

        start_ln = _clamp_line(getattr(node, "lineno", 1), total_lines)
        end_ln = max(
            start_ln,
            _clamp_line(getattr(node, "end_lineno", start_ln), total_lines),
        )
        sig = DetectedFunctionSignature(
            name=node.name,
            required_args=required_args,
            total_args=declared_total,
            lineno=start_ln,
            end_lineno=end_ln,
        )
        metas.append(
            _PythonFuncMeta(
                sig,
                pos_required=pos_required,
                kw_required=kw_required,
                pos_total=pos_total,
                declared_total=declared_total,
                has_vararg=has_vararg,
                has_kwarg=has_kwarg,
            )
        )
    return metas


def _check_entry_signature(
    func_metas: list[_PythonFuncMeta],
    spec: EntrySignatureSpec,
) -> tuple[bool, str | None, int]:
    """校验学生代码是否包含与题目要求兼容的顶层入口函数签名。

    返回 (signature_mismatch, signature_error, anchor_line)。
    """
    matched: _PythonFuncMeta | None = None
    for meta in func_metas:
        if meta.signature.name == spec.name:
            matched = meta
            break

    if matched is None:
        defined_names = [m.signature.name for m in func_metas]
        defined_desc = (
            f"当前仅检测到顶层函数：{', '.join(defined_names)}"
            if defined_names
            else "当前未检测到任何顶层函数定义"
        )
        err = (
            f"未找到题目要求的入口函数 '{spec.name}'（期望接受 "
            f"{spec.required_args}~{spec.total_args} 个参数；{defined_desc}）"
        )
        return True, err[:500], 1

    stu_req = matched.signature.required_args
    # 若存在无默认值的仅关键字参数 (*, k)，标准位置调用可能无法满足；此处一并纳入 stu_req 判定
    if stu_req > spec.required_args:
        err = (
            f"入口函数 '{spec.name}' 必填参数过多：函数至少需要 {stu_req} 个必填参数，"
            f"但题目评测仅传入 {spec.required_args}~{spec.total_args} 个参数"
        )
        return True, err[:500], matched.signature.lineno

    # 若含 *args 可变位置参数则参数上界无限制；否则声明的总参数上限必须足以容纳 spec.total_args
    if not matched.has_vararg and matched.declared_total < spec.total_args:
        err = (
            f"入口函数 '{spec.name}' 可接受参数不足：函数最多接受 {matched.declared_total} 个参数，"
            f"但题目评测将传入 {spec.total_args} 个参数"
        )
        return True, err[:500], matched.signature.lineno

    return False, None, matched.signature.lineno


def _estimate_python_complexity_and_loops(tree: ast.AST) -> tuple[int, int]:
    """估算 Python AST 圈复杂度（>= 1）与最大循环嵌套深度（>= 0）。"""
    complexity = 1
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.If,
                ast.IfExp,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.comprehension,
            ),
        ):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(0, len(node.values) - 1)

    max_depth = 0

    def _visit_depth(cur: ast.AST, depth: int) -> None:
        nonlocal max_depth
        next_depth = depth
        if isinstance(cur, (ast.For, ast.AsyncFor, ast.While)):
            next_depth = depth + 1
            if next_depth > max_depth:
                max_depth = next_depth
        for child in ast.iter_child_nodes(cur):
            _visit_depth(child, next_depth)

    _visit_depth(tree, 0)
    return max(1, complexity), max_depth


def _detect_python_risky_calls(
    tree: ast.AST,
    total_lines: int,
) -> tuple[list[str], list[StaticIssue]]:
    """检测 Python AST 中的高危动态执行与系统进程调用（兼容模块与符号别名导入）。"""
    module_aliases: dict[str, str] = {}
    symbol_aliases: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if root_mod in {"os", "subprocess", "builtins"}:
                    bound_name = alias.asname or root_mod
                    module_aliases[bound_name] = root_mod
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".", 1)[0]
            for alias in node.names:
                bound_name = alias.asname or alias.name
                if mod == "os" and alias.name in _PY_OS_RISKY_ATTRS:
                    symbol_aliases[bound_name] = f"os.{alias.name}"
                elif mod == "subprocess" and alias.name != "*":
                    symbol_aliases[bound_name] = f"subprocess.{alias.name}"
                elif mod == "builtins" and alias.name in _PY_BUILTIN_RISKY_FUNCS:
                    symbol_aliases[bound_name] = alias.name

    call_nodes: list[tuple[int, int, str, ast.Call]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        canonical: str | None = None
        func = node.func
        if isinstance(func, ast.Name):
            if func.id in _PY_BUILTIN_RISKY_FUNCS:
                canonical = func.id
            elif func.id in symbol_aliases:
                canonical = symbol_aliases[func.id]
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            base_id = func.value.id
            resolved_mod = module_aliases.get(base_id, base_id)
            attr = func.attr
            if resolved_mod == "os" and attr in _PY_OS_RISKY_ATTRS:
                canonical = f"os.{attr}"
            elif resolved_mod == "subprocess":
                canonical = f"subprocess.{attr}"
            elif resolved_mod in {"builtins", "__builtins__"} and attr in _PY_BUILTIN_RISKY_FUNCS:
                canonical = attr

        if canonical is not None:
            ln = _clamp_line(getattr(node, "lineno", 1), total_lines)
            col = max(1, int(getattr(node, "col_offset", 0)) + 1)
            call_nodes.append((ln, col, canonical, node))

    call_nodes.sort(key=lambda item: (item[0], item[1], item[2]))
    risky_names: list[str] = []
    seen_names: set[str] = set()
    issues: list[StaticIssue] = []

    for ln, col, canonical, call_node in call_nodes:
        if canonical not in seen_names:
            seen_names.add(canonical)
            risky_names.append(canonical)
        raw_end_ln = getattr(call_node, "end_lineno", None)
        end_ln = (
            max(ln, _clamp_line(int(raw_end_ln), total_lines))
            if isinstance(raw_end_ln, int)
            else None
        )
        raw_end_col = getattr(call_node, "end_col_offset", None)
        end_col = max(1, int(raw_end_col) + 1) if isinstance(raw_end_col, int) else None
        issues.append(
            StaticIssue(
                source="security",
                code="RISKY_CALL",
                severity="warning",
                line=ln,
                col=col,
                end_line=end_ln,
                end_col=end_col,
                message=(
                    f"检测到高危调用 {canonical}()，课程作业沙箱环境禁止执行动态代码或系统命令"
                ),
            )
        )

    return risky_names, issues


def _map_ruff_severity(code: str) -> Literal["error", "warning", "info"]:
    if code in _RUFF_ERROR_CODES:
        return "error"
    if code.startswith("SIM"):
        return "info"
    return "warning"


async def _run_ruff_check(
    normalized_source: str,
    safe_py_name: str,
    total_lines: int,
    timeout_sec: float,
) -> list[StaticIssue]:
    """通过 sys.executable -m ruff check --isolated 异步执行静态规范与未定义变量检查。

    若 Ruff 缺失、启动失败、超时或返回非预期输出，必须显式抛出 RuffExecutionError /
    RuffUnavailableError，严禁静默返回空列表掩盖故障。
    """
    cmd = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--no-cache",
        "--output-format=json",
        "--no-fix",
        "--stdin-filename",
        safe_py_name,
        "--select",
        _RUFF_SELECT_RULES,
        "-",
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise RuffUnavailableError(f"无法启动 Ruff 静态分析进程: {exc}") from exc

    effective_timeout = max(1.0, float(timeout_sec))
    try:
        out_bytes, err_bytes = await asyncio.wait_for(
            proc.communicate(input=normalized_source.encode("utf-8")),
            timeout=effective_timeout,
        )
    except TimeoutError as exc:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise RuffExecutionError(
            f"Ruff 静态分析执行超过 {effective_timeout:.1f}s 时限"
        ) from exc

    raw_json = out_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = err_bytes.decode("utf-8", errors="replace").strip()
    returncode = proc.returncode

    if "no module named ruff" in stderr_text.lower():
        raise RuffUnavailableError(
            "当前 Python 环境未安装运行时依赖 `ruff`，请先执行 `pip install -e .`。"
        )

    if returncode not in (0, 1):
        detail = stderr_text or raw_json or "无错误输出"
        raise RuffExecutionError(f"Ruff 静态分析异常退出 (exit={returncode}): {detail[:300]}")

    if not raw_json:
        detail = stderr_text or "stdout 为空"
        raise RuffExecutionError(
            f"Ruff 静态分析未返回合法 JSON 输出 (exit={returncode}): {detail[:300]}"
        )

    try:
        items = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise RuffExecutionError(
            f"Ruff 静态分析 JSON 输出解析失败 (exit={returncode}): {exc}"
        ) from exc

    if not isinstance(items, list):
        raise RuffExecutionError("Ruff 静态分析返回了非数组结构的 JSON 响应")

    issues: list[StaticIssue] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_code = item.get("code")
        code = str(raw_code).strip() if raw_code else "E999"
        msg = str(item.get("message") or "静态规范检查告警").strip()
        loc = item.get("location") if isinstance(item.get("location"), dict) else {}
        end_loc = item.get("end_location") if isinstance(item.get("end_location"), dict) else {}

        row = _clamp_line(int(loc.get("row", 1) or 1), total_lines)
        col = max(1, int(loc.get("column", 1) or 1))
        end_row_raw = end_loc.get("row")
        end_col_raw = end_loc.get("column")
        end_line = (
            max(row, _clamp_line(int(end_row_raw), total_lines))
            if isinstance(end_row_raw, int) and end_row_raw >= 1
            else None
        )
        end_col = (
            max(1, int(end_col_raw))
            if isinstance(end_col_raw, int) and end_col_raw >= 1
            else None
        )

        issues.append(
            StaticIssue(
                source="ruff",
                code=code[:64],
                severity=_map_ruff_severity(code),
                line=row,
                col=col,
                end_line=end_line,
                end_col=end_col,
                message=f"[{code}] {msg}"[:500] if not msg.startswith(f"[{code}]") else msg[:500],
            )
        )
    return issues


async def _analyze_python_static(
    normalized: str,
    file_size_bytes: int,
    total_lines: int,
    safe_name: str,
    spec: EntrySignatureSpec | None,
    timeout_sec: float,
) -> StaticAnalysisResult:
    """执行 Python 3 静态分析：ast.parse -> 顶层签名门控 / 复杂度 / 高危调用 -> Ruff JSON。"""
    try:
        tree = ast.parse(normalized, filename=safe_name)
    except (SyntaxError, RecursionError, MemoryError, ValueError) as exc:
        raw_lineno = getattr(exc, "lineno", None)
        raw_offset = getattr(exc, "offset", None)
        raw_end_lineno = getattr(exc, "end_lineno", None)
        raw_end_offset = getattr(exc, "end_offset", None)

        line = (
            _clamp_line(int(raw_lineno), total_lines)
            if isinstance(raw_lineno, int) and raw_lineno >= 1
            else 1
        )
        col = max(1, int(raw_offset)) if isinstance(raw_offset, int) and raw_offset >= 1 else 1
        end_line = (
            max(line, _clamp_line(int(raw_end_lineno), total_lines))
            if isinstance(raw_end_lineno, int) and raw_end_lineno >= 1
            else None
        )
        end_col = (
            max(1, int(raw_end_offset))
            if isinstance(raw_end_offset, int) and raw_end_offset >= 1
            else None
        )

        err_type = type(exc).__name__
        detail = getattr(exc, "msg", None) or str(exc) or "Python 语法解析失败"
        if isinstance(exc, RecursionError):
            detail = "源码语法树嵌套层级过深触发解析器递归保护（RecursionError）"
        elif isinstance(exc, MemoryError):
            detail = "源码解析超出内存安全边界（MemoryError）"

        syntax_issue = StaticIssue(
            source="ast",
            code=err_type[:64],
            severity="error",
            line=line,
            col=col,
            end_line=end_line,
            end_col=end_col,
            message=f"{err_type}: {detail}"[:500],
        )
        issues = [syntax_issue]
        return StaticAnalysisResult(
            language="python",
            syntax_valid=False,
            signature_mismatch=False,
            signature_error=None,
            file_size_bytes=file_size_bytes,
            total_lines=total_lines,
            cyclomatic_complexity=1,
            max_loop_depth=0,
            signatures=[],
            risky_calls=[],
            issues=issues,
            issue_lines=_collect_issue_lines(issues, total_lines),
        )

    func_metas = _extract_python_top_level_functions(tree, total_lines)
    signatures = [m.signature for m in func_metas]
    complexity, max_loop_depth = _estimate_python_complexity_and_loops(tree)
    risky_calls, security_issues = _detect_python_risky_calls(tree, total_lines)

    issues: list[StaticIssue] = []
    signature_mismatch = False
    signature_error: str | None = None

    if spec is not None:
        signature_mismatch, signature_error, anchor_line = _check_entry_signature(func_metas, spec)
        if signature_mismatch and signature_error:
            issues.append(
                StaticIssue(
                    source="ast",
                    code="signature_mismatch",
                    severity="error",
                    line=_clamp_line(anchor_line, total_lines),
                    col=1,
                    message=signature_error[:500],
                )
            )

    ruff_issues = await _run_ruff_check(
        normalized_source=normalized,
        safe_py_name=safe_name,
        total_lines=total_lines,
        timeout_sec=timeout_sec,
    )
    issues.extend(security_issues)
    issues.extend(ruff_issues)

    # 注意：Python 仅在 ast.parse 失败时置 syntax_valid=False；
    # ruff:F821 等保留 syntax_valid=True 以便进入沙箱跑测取证。
    return StaticAnalysisResult(
        language="python",
        syntax_valid=True,
        signature_mismatch=signature_mismatch,
        signature_error=signature_error,
        file_size_bytes=file_size_bytes,
        total_lines=total_lines,
        cyclomatic_complexity=complexity,
        max_loop_depth=max_loop_depth,
        signatures=signatures,
        risky_calls=risky_calls,
        issues=issues,
        issue_lines=_collect_issue_lines(issues, total_lines),
    )


def _strip_clike_comments_preserve_lines(source: str) -> str:
    """剥离 C/C++ 注释与字符串字面量但严格保留换行符，确保行号坐标不偏移。"""

    def _repl(match: re.Match[str]) -> str:
        seg = match.group(0)
        return "".join("\n" if ch == "\n" else " " for ch in seg)

    return _CLIKE_COMMENT_OR_STR_RE.sub(_repl, source)


def _analyze_clike_metrics_and_risks(
    normalized: str,
    total_lines: int,
) -> tuple[int, int, list[str], list[StaticIssue]]:
    """轻量词法估算 C/C++ 圈复杂度、最大循环嵌套深度及高危系统调用。"""
    masked = _strip_clike_comments_preserve_lines(normalized)
    complexity = 1 + sum(1 for _ in _CLIKE_DECISION_RE.finditer(masked))

    # 基于花括号栈与单语句循环近似追踪 for / while 最大循环嵌套深度
    max_loop_depth = 0
    brace_depth = 0
    loop_brace_stack: list[int] = []
    pending_loop = False

    for tok_match in _CLIKE_LOOP_TOKEN_RE.finditer(masked):
        tok = tok_match.group(0)
        if tok in ("for", "while"):
            pending_loop = True
            candidate_depth = len(loop_brace_stack) + 1
            if candidate_depth > max_loop_depth:
                max_loop_depth = candidate_depth
        elif tok == "{":
            brace_depth += 1
            if pending_loop:
                loop_brace_stack.append(brace_depth)
                pending_loop = False
                if len(loop_brace_stack) > max_loop_depth:
                    max_loop_depth = len(loop_brace_stack)
        elif tok == "}":
            while loop_brace_stack and loop_brace_stack[-1] >= brace_depth:
                loop_brace_stack.pop()
            brace_depth = max(0, brace_depth - 1)
            pending_loop = False

    risky_calls: list[str] = []
    seen_risky: set[str] = set()
    security_issues: list[StaticIssue] = []

    for idx, line_text in enumerate(masked.split("\n"), start=1):
        ln = _clamp_line(idx, total_lines)
        for m in _CLIKE_RISKY_CALL_RE.finditer(line_text):
            fn_name = m.group(1)
            col = max(1, m.start(1) + 1)
            if fn_name not in seen_risky:
                seen_risky.add(fn_name)
                risky_calls.append(fn_name)
            security_issues.append(
                StaticIssue(
                    source="security",
                    code="RISKY_CALL",
                    severity="warning",
                    line=ln,
                    col=col,
                    message=(
                        f"检测到 C/C++ 高危调用 {fn_name}()，无网受限沙箱禁止创建子进程或内联汇编"
                    ),
                )
            )

    return max(1, complexity), max_loop_depth, risky_calls, security_issues


def _parse_gcc_diagnostics(
    stderr_text: str,
    compiler_source: Literal["gcc", "g++"],
    total_lines: int,
) -> tuple[list[StaticIssue], bool]:
    """解析容器内 gcc / g++ -fsyntax-only 的 stderr 输出，返回 (issues, has_error)。"""
    issues: list[StaticIssue] = []
    has_error = False

    # 提取最后一次 'In file included from /workspace/...' 行号，兜底恶意 #include 系统文件报错定位
    include_matches = list(_GCC_INCLUDE_FROM_RE.finditer(stderr_text))
    fallback_include_line = (
        _clamp_line(int(include_matches[-1].group(1)), total_lines) if include_matches else 1
    )

    for match in _GCC_WORKSPACE_DIAG_RE.finditer(stderr_text):
        raw_line, raw_col, kind, raw_msg = match.groups()
        line = _clamp_line(int(raw_line), total_lines)
        col = max(1, int(raw_col)) if raw_col else 1
        msg = raw_msg.strip()

        if kind in ("error", "fatal error"):
            has_error = True
            issues.append(
                StaticIssue(
                    source=compiler_source,
                    code="compile_error",
                    severity="error",
                    line=line,
                    col=col,
                    message=msg[:500] or "编译语法错误",
                )
            )
        elif kind == "warning":
            flag_match = _GCC_WARN_FLAG_RE.search(msg)
            warn_code = flag_match.group(1)[:64] if flag_match else "compile_warning"
            issues.append(
                StaticIssue(
                    source=compiler_source,
                    code=warn_code,
                    severity="warning",
                    line=line,
                    col=col,
                    message=msg[:500] or "编译器静态告警",
                )
            )

    # 若错误发生在非 /workspace 文件（如恶意 #include "/etc/passwd"），
    # 统一锚定回 #include 所在行并脱敏路径内容。
    if not has_error:
        for any_match in _GCC_ANY_DIAG_RE.finditer(stderr_text):
            file_path, _, _, kind, raw_msg = any_match.groups()
            if file_path.startswith("/workspace/"):
                continue
            if kind in ("error", "fatal error"):
                has_error = True
                safe_msg = f"头文件包含或预处理失败（{file_path.strip()}）：{raw_msg.strip()}"
                issues.append(
                    StaticIssue(
                        source=compiler_source,
                        code="compile_error",
                        severity="error",
                        line=fallback_include_line,
                        col=1,
                        message=safe_msg[:500],
                    )
                )
                break

    return issues, has_error


async def _analyze_clike_static(
    normalized: str,
    language: Literal["c", "cpp"],
    file_size_bytes: int,
    total_lines: int,
    safe_name: str,
    timeout_sec: float,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> StaticAnalysisResult:
    """在无网只读加固容器内执行 gcc / g++ -fsyntax-only 编译语法与告警检查。"""
    compiler: Literal["gcc", "g++"] = "gcc" if language == "c" else "g++"
    std_flag = "-std=c11" if language == "c" else "-std=c++17"
    cmd = [
        compiler,
        std_flag,
        "-fsyntax-only",
        "-Wall",
        "-Wextra",
        "-fmax-errors=5",
        f"/workspace/{safe_name}",
    ]

    complexity, max_loop_depth, risky_calls, security_issues = _analyze_clike_metrics_and_risks(
        normalized,
        total_lines,
    )

    try:
        exec_res = await run_command_on_source_in_sandbox(
            source_code=normalized,
            filename=safe_name,
            command=cmd,
            language=language,
            timeout_sec=min(5.0, max(1.0, float(timeout_sec))),
            sandbox_config=sandbox_config,
        )
    except (DockerException, OSError):
        infra_issue = StaticIssue(
            source=compiler,
            code="sandbox_infra_error",
            severity="warning",
            line=1,
            col=1,
            message=SANDBOX_INFRA_ERROR_MSG,
        )
        all_infra_issues = [infra_issue, *security_issues]
        return StaticAnalysisResult(
            language=language,
            syntax_valid=True,
            infra_error=True,
            signature_mismatch=False,
            signature_error=None,
            file_size_bytes=file_size_bytes,
            total_lines=total_lines,
            cyclomatic_complexity=complexity,
            max_loop_depth=max_loop_depth,
            signatures=[],
            risky_calls=risky_calls,
            issues=all_infra_issues,
            issue_lines=_collect_issue_lines(all_infra_issues, total_lines),
        )

    if exec_res.infra_error:
        infra_issue = StaticIssue(
            source=compiler,
            code="sandbox_infra_error",
            severity="warning",
            line=1,
            col=1,
            message=SANDBOX_INFRA_ERROR_MSG,
        )
        all_infra_issues = [infra_issue, *security_issues]
        return StaticAnalysisResult(
            language=language,
            syntax_valid=True,
            infra_error=True,
            signature_mismatch=False,
            signature_error=None,
            file_size_bytes=file_size_bytes,
            total_lines=total_lines,
            cyclomatic_complexity=complexity,
            max_loop_depth=max_loop_depth,
            signatures=[],
            risky_calls=risky_calls,
            issues=all_infra_issues,
            issue_lines=_collect_issue_lines(all_infra_issues, total_lines),
        )

    compiler_issues, has_compile_error = _parse_gcc_diagnostics(
        stderr_text=exec_res.stderr,
        compiler_source=compiler,
        total_lines=total_lines,
    )

    syntax_valid = (
        not exec_res.timed_out
        and not exec_res.oom_killed
        and not has_compile_error
        and exec_res.exit_code == 0
    )

    if not syntax_valid and not any(iss.severity == "error" for iss in compiler_issues):
        if exec_res.timed_out:
            fallback_msg = (
                f"{compiler} 静态语法检查超过 {timeout_sec:.1f}s 时限（请排查宏展开或模板递归）"
            )
            fallback_code = "compile_timeout"
        elif exec_res.oom_killed:
            fallback_msg = f"{compiler} 静态语法检查触发容器 256MB 内存硬限额（OOM）"
            fallback_code = "compile_oom"
        else:
            cleaned_err = exec_res.stderr.strip().splitlines()
            first_line = cleaned_err[0].strip() if cleaned_err else "编译语法检查未通过"
            fallback_msg = f"{compiler} 编译错误 (exit={exec_res.exit_code}): {first_line}"
            fallback_code = "compile_error"

        compiler_issues.insert(
            0,
            StaticIssue(
                source=compiler,
                code=fallback_code,
                severity="error",
                line=1,
                col=1,
                message=fallback_msg[:500],
            ),
        )

    all_issues = [*compiler_issues, *security_issues]
    return StaticAnalysisResult(
        language=language,
        syntax_valid=syntax_valid,
        signature_mismatch=False,
        signature_error=None,
        file_size_bytes=file_size_bytes,
        total_lines=total_lines,
        cyclomatic_complexity=complexity,
        max_loop_depth=max_loop_depth,
        signatures=[],
        risky_calls=risky_calls,
        issues=all_issues,
        issue_lines=_collect_issue_lines(all_issues, total_lines),
    )


async def analyze_static(
    source_code: str,
    language: ProgrammingLanguage = "python",
    entry_signature: EntrySignatureSpec | dict[str, Any] | None = None,
    *,
    filename: str | None = None,
    timeout_sec: float | None = None,
    sandbox_config: SandboxRuntimeConfig | None = None,
) -> StaticAnalysisResult:
    """统一异步静态/编译前置取证入口（Python: AST + Ruff；C/C++: 容器内 gcc/g++ -fsyntax-only）。"""
    effective_timeout = float(
        timeout_sec
        if timeout_sec is not None
        else (sandbox_config or get_sandbox_config()).timeout_sec
    )
    safe_name = _resolve_filename(filename, language)
    normalized = _normalize_newlines(source_code)
    total_lines = max(1, len(normalized.split("\n")))
    raw_bytes = len(source_code.encode("utf-8"))
    norm_bytes = len(normalized.encode("utf-8"))
    effective_size = max(raw_bytes, norm_bytes)
    default_src = _default_source_tag(language)

    if not normalized.strip():
        empty_issue = StaticIssue(
            source=default_src,
            code="ERR_EMPTY_SOURCE",
            severity="error",
            line=1,
            col=1,
            message="提交源码为空白内容，请编写有效代码后再提交",
        )
        return StaticAnalysisResult(
            language=language,
            syntax_valid=False,
            file_size_bytes=norm_bytes,
            total_lines=total_lines,
            issues=[empty_issue],
            issue_lines=[1],
        )

    if effective_size > MAX_SOURCE_BYTES:
        size_issue = StaticIssue(
            source=default_src,
            code="ERR_SOURCE_SIZE",
            severity="error",
            line=1,
            col=1,
            message=(
                f"源码体积 ({effective_size} 字节) 超过单文件安全上限 "
                f"{MAX_SOURCE_BYTES} 字节 (64 KB)"
            ),
        )
        return StaticAnalysisResult(
            language=language,
            syntax_valid=False,
            file_size_bytes=effective_size,
            total_lines=total_lines,
            issues=[size_issue],
            issue_lines=[1],
        )

    if language == "python":
        spec = _normalize_entry_signature(entry_signature)
        return await _analyze_python_static(
            normalized=normalized,
            file_size_bytes=norm_bytes,
            total_lines=total_lines,
            safe_name=safe_name,
            spec=spec,
            timeout_sec=effective_timeout,
        )

    if language in ("c", "cpp"):
        return await _analyze_clike_static(
            normalized=normalized,
            language=language,
            file_size_bytes=norm_bytes,
            total_lines=total_lines,
            safe_name=safe_name,
            timeout_sec=effective_timeout,
            sandbox_config=sandbox_config,
        )

    raise ValueError(f"不支持的编程语言类型: {language!r}")
