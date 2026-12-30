"""C/C++ 容器化静态编译诊断与轻量词法复杂度/高危调用分析器（clike_analyzer.py）。

安全红线：严禁在宿主机直接调用 gcc/g++，必须通过加固无网只读容器执行 -fsyntax-only。
模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import re
from typing import Literal

from docker.errors import DockerException

from review_engine.sandbox_runner import (
    SANDBOX_INFRA_ERROR_MSG,
    SandboxRuntimeConfig,
    run_command_on_source_in_sandbox,
)
from review_engine.schemas import StaticAnalysisResult, StaticIssue

__all__ = [
    "analyze_clike_metrics_and_risks",
    "analyze_clike_static",
    "parse_gcc_diagnostics",
]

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


def _clamp_line(line: int | None, total_lines: int) -> int:
    if line is None or line < 1:
        return 1
    return min(total_lines, line)


def _collect_issue_lines(issues: list[StaticIssue], total_lines: int) -> list[int]:
    lines: set[int] = set()
    for iss in issues:
        start = _clamp_line(iss.line, total_lines)
        end = _clamp_line(iss.end_line if iss.end_line is not None else iss.line, total_lines)
        if end < start:
            end = start
        for ln in range(start, end + 1):
            lines.add(ln)
    return sorted(lines)


def _strip_clike_comments_preserve_lines(source: str) -> str:
    """剥离 C/C++ 注释与字符串字面量但严格保留换行符，确保行号坐标不偏移。"""

    def _repl(match: re.Match[str]) -> str:
        seg = match.group(0)
        return "".join("\n" if ch == "\n" else " " for ch in seg)

    return _CLIKE_COMMENT_OR_STR_RE.sub(_repl, source)


def analyze_clike_metrics_and_risks(
    normalized: str,
    total_lines: int,
) -> tuple[int, int, list[str], list[StaticIssue]]:
    """轻量词法估算 C/C++ 圈复杂度、最大循环嵌套深度及高危系统调用。"""
    masked = _strip_clike_comments_preserve_lines(normalized)
    complexity = 1 + sum(1 for _ in _CLIKE_DECISION_RE.finditer(masked))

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


def parse_gcc_diagnostics(
    stderr_text: str,
    compiler_source: Literal["gcc", "g++"],
    total_lines: int,
) -> tuple[list[StaticIssue], bool]:
    """解析容器内 gcc / g++ -fsyntax-only 的 stderr 输出，返回 (issues, has_error)。"""
    issues: list[StaticIssue] = []
    has_error = False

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

    if not has_error:
        for any_match in _GCC_ANY_DIAG_RE.finditer(stderr_text):
            file_path, _, _, kind, _raw_msg = any_match.groups()
            if file_path.startswith("/workspace/"):
                continue
            if kind in ("error", "fatal error"):
                has_error = True
                safe_msg = "头文件包含或预处理失败：禁止引用非标准系统文件或受限路径"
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


async def analyze_clike_static(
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
        *(["-ftemplate-backtrace-limit=5"] if language == "cpp" else []),
        f"/workspace/{safe_name}",
    ]

    complexity, max_loop_depth, risky_calls, security_issues = analyze_clike_metrics_and_risks(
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
        exec_res = None

    if exec_res is None or exec_res.infra_error:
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

    compiler_issues, has_compile_error = parse_gcc_diagnostics(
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
