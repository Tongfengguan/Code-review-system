"""Step 1 前置静态/编译取证模块（static_analyzer.py）全量离线与容器隔离测试。

覆盖范围：
1. Python 正常代码：顶层函数签名提取、圈复杂度、最大循环嵌套深度；
2. Python 语法与防 Parser DoS：精确行号 SyntaxError、超深括号嵌套 RecursionError/MemoryError 拦截、
   空白源码与 >64KB 超限拦截、路径穿越文件名拦截；
3. Python 入口签名门控：函数名不符、必填参数过多、总参数不足与默认参数/*args 兼容；
4. Python Ruff 静态扫描：未定义变量 ruff:F821 精准检出且保持 syntax_valid=True（不误触发短路）；
5. Python 高危调用检测：eval() / os.system() / subprocess.run() 及别名导入检出；
6. C / C++ 容器化 -fsyntax-only：合法 C11/C++17 main() 通过、编译报错精确行号且 syntax_valid=False、
   编译告警保留 syntax_valid=True、#include "/etc/passwd" 在容器内安全隔离且 0 容器残留。
"""

from __future__ import annotations

from unittest.mock import patch

import docker
import pytest

from review_engine.schemas import (
    MAX_SOURCE_BYTES,
    EntrySignatureSpec,
    PathTraversalError,
)
from review_engine.static_analyzer import analyze_static

pytestmark = pytest.mark.asyncio


def _count_leftover_sandbox_containers() -> int:
    client = docker.from_env()
    containers = client.containers.list(all=True, filters={"label": ["educode.sandbox=true"]})
    return len(containers)


# ==============================================================================
# 1. Python 正常函数提取、语法错误、Parser DoS 防护与体积限制
# ==============================================================================


async def test_python_valid_signatures_complexity_and_loop_depth() -> None:
    """提取 Python 顶层函数签名、圈复杂度与三层循环最大嵌套深度。"""
    code = (
        "def helper_fn(x: int, scale: int = 2) -> int:\n"
        "    return x * scale\n\n"
        "def matrix_scan(grid: list[list[int]], threshold: int, strict: bool = False) -> int:\n"
        "    total = 0\n"
        "    for row in grid:\n"
        "        for val in row:\n"
        "            k = val\n"
        "            while k > 0:\n"
        "                if (strict and k > threshold) or (not strict and k >= threshold):\n"
        "                    total += 1\n"
        "                k //= 2\n"
        "    return helper_fn(total)\n"
    )
    spec = EntrySignatureSpec(name="matrix_scan", required_args=2, total_args=2)
    res = await analyze_static(code, language="python", entry_signature=spec)

    assert res.syntax_valid is True
    assert res.signature_mismatch is False
    assert res.signature_error is None
    assert res.total_lines == len(code.split("\n"))
    assert res.max_loop_depth == 3
    assert res.cyclomatic_complexity >= 7

    sig_map = {s.name: s for s in res.signatures}
    assert set(sig_map.keys()) == {"helper_fn", "matrix_scan"}
    assert sig_map["helper_fn"].required_args == 1
    assert sig_map["helper_fn"].total_args == 2
    assert sig_map["matrix_scan"].required_args == 2
    assert sig_map["matrix_scan"].total_args == 3
    assert sig_map["matrix_scan"].lineno == 4


async def test_python_syntax_error_exact_line_number() -> None:
    """while 语句漏写冒号（S01 原型）应在 0 执行下返回精确第 3 行 SyntaxError。"""
    code = (
        "def locate_valid_slot(\n"
        "    slots: list[int], forbidden: list[list[int]], min_start: int\n"
        ") -> int:\n"
        "    while left <= right\n"
        "        mid = (left + right) // 2\n"
        "        left = mid + 1\n"
        "    return -1\n"
    )
    res = await analyze_static(code, language="python")

    assert res.syntax_valid is False
    assert len(res.issues) == 1
    issue = res.issues[0]
    assert issue.source == "ast"
    assert issue.code == "SyntaxError"
    assert issue.severity == "error"
    assert issue.line == 4
    assert 4 in res.issue_lines


async def test_python_deep_parentheses_recursion_and_memory_dos_guard() -> None:
    """超深括号嵌套（Parser DoS）及模拟 RecursionError / MemoryError 均安全拦截不崩溃。"""
    deep_expr = "x = " + ("(" * 4000) + "1" + (")" * 4000) + "\n"
    assert len(deep_expr.encode("utf-8")) < MAX_SOURCE_BYTES

    res_deep = await analyze_static(deep_expr, language="python")
    assert res_deep.syntax_valid is False
    assert res_deep.issues[0].source == "ast"
    assert res_deep.issues[0].code in {"SyntaxError", "RecursionError", "MemoryError"}

    with patch(
        "review_engine.static_analyzer.ast.parse",
        side_effect=RecursionError("stack overflow"),
    ):
        res_rec = await analyze_static("x = 1\n", language="python")
        assert res_rec.syntax_valid is False
        assert res_rec.issues[0].code == "RecursionError"

    with patch("review_engine.static_analyzer.ast.parse", side_effect=MemoryError("oom")):
        res_mem = await analyze_static("x = 1\n", language="python")
        assert res_mem.syntax_valid is False
        assert res_mem.issues[0].code == "MemoryError"


async def test_empty_source_oversized_64kb_and_path_traversal() -> None:
    """空白源码、超过 64KB 源码体积拦截及非法路径穿越文件名防护。"""
    empty_res = await analyze_static("   \r\n\t  ", language="python")
    assert empty_res.syntax_valid is False
    assert empty_res.issues[0].code == "ERR_EMPTY_SOURCE"

    huge_py = "# " + ("a" * (MAX_SOURCE_BYTES + 128)) + "\n"
    oversize_py = await analyze_static(huge_py, language="python")
    assert oversize_py.syntax_valid is False
    assert oversize_py.file_size_bytes > MAX_SOURCE_BYTES
    assert oversize_py.issues[0].code == "ERR_SOURCE_SIZE"

    huge_cpp = "// " + ("b" * (MAX_SOURCE_BYTES + 128)) + "\n"
    oversize_cpp = await analyze_static(huge_cpp, language="cpp", filename="main.cpp")
    assert oversize_cpp.syntax_valid is False
    assert oversize_cpp.issues[0].source == "g++"
    assert oversize_cpp.issues[0].code == "ERR_SOURCE_SIZE"

    with pytest.raises(PathTraversalError, match="ERR_PATH_TRAVERSAL"):
        await analyze_static("x = 1\n", language="python", filename="../escape.py")


# ==============================================================================
# 2. Python 入口签名门控、Ruff F821 未定义变量与高危调用检测
# ==============================================================================


async def test_python_entry_signature_mismatch_and_varargs_compatibility() -> None:
    """验证入口函数名不符、必填参数过多、总参数不足拦截，以及 *args 可变参数放行。"""
    spec_3 = EntrySignatureSpec(name="locate_valid_slot", required_args=3, total_args=3)

    # 1) 函数名拼写错误
    wrong_name_code = (
        "def find_slot(slots: list[int], forbidden: list[list[int]], min_start: int) -> int:\n"
        "    return -1\n"
    )
    res_name = await analyze_static(wrong_name_code, language="python", entry_signature=spec_3)
    assert res_name.syntax_valid is True
    assert res_name.signature_mismatch is True
    assert res_name.signature_error is not None
    assert any(i.source == "ast" and i.code == "signature_mismatch" for i in res_name.issues)

    # 2) 必填参数过多（题目仅传 1 个，学生要求 2 个必填参数）
    spec_1 = EntrySignatureSpec(name="merge_intervals", required_args=1, total_args=1)
    too_many_req_code = (
        "\ndef merge_intervals(intervals: list[list[int]], flag: bool) -> list[list[int]]:\n"
        "    return intervals if flag else []\n"
    )
    res_many = await analyze_static(too_many_req_code, language="python", entry_signature=spec_1)
    assert res_many.syntax_valid is True
    assert res_many.signature_mismatch is True
    sig_issue = next(i for i in res_many.issues if i.code == "signature_mismatch")
    assert sig_issue.line == 2

    # 3) 可接受总参数不足（题目传 3 个，学生最多接 2 个）
    too_few_total_code = (
        "def locate_valid_slot(slots: list[int], min_start: int) -> int:\n"
        "    return min_start if slots else -1\n"
    )
    res_few = await analyze_static(too_few_total_code, language="python", entry_signature=spec_3)
    assert res_few.signature_mismatch is True

    # 4) *args 可变参数兼容放行
    vararg_code = (
        "def locate_valid_slot(slots: list[int], *extra: object) -> int:\n"
        "    return len(slots) + len(extra)\n"
    )
    res_vararg = await analyze_static(vararg_code, language="python", entry_signature=spec_3)
    assert res_vararg.syntax_valid is True
    assert res_vararg.signature_mismatch is False


async def test_python_ruff_f821_detected_without_syntax_short_circuit() -> None:
    """Ruff 检出未定义变量 F821 并记录精确行号，且 syntax_valid 保持 True 以进入沙箱取证。"""
    code = (
        "def compute_score(x: int) -> int:\n"
        "    if x > 0:\n"
        "        return x + missing_bonus_offset\n"
        "    return 0\n"
    )
    spec = EntrySignatureSpec(name="compute_score", required_args=1, total_args=1)
    res = await analyze_static(code, language="python", entry_signature=spec)

    assert res.syntax_valid is True
    assert res.signature_mismatch is False
    f821_issues = [i for i in res.issues if i.source == "ruff" and i.code == "F821"]
    assert len(f821_issues) == 1
    assert f821_issues[0].line == 3
    assert 3 in res.issue_lines


async def test_python_risky_calls_detection() -> None:
    """检测 eval()、os.system()、subprocess.run() 及别名导入高危调用。"""
    code = (
        "import os\n"
        "import subprocess as sp\n\n"
        "def solve(expr: str) -> int:\n"
        "    os.system('echo hi')\n"
        "    sp.run(['ls'])\n"
        "    return int(eval(expr))\n"
    )
    res = await analyze_static(code, language="python")

    assert res.syntax_valid is True
    assert "os.system" in res.risky_calls
    assert "subprocess.run" in res.risky_calls
    assert "eval" in res.risky_calls

    sec_issues = [i for i in res.issues if i.source == "security" and i.code == "RISKY_CALL"]
    assert {i.line for i in sec_issues} == {5, 6, 7}
    assert {5, 6, 7}.issubset(set(res.issue_lines))


# ==============================================================================
# 3. C / C++ 容器化 -fsyntax-only 编译检查与宿主机隔离安全验证
# ==============================================================================


async def test_clike_valid_c11_and_cpp17_in_hardened_container() -> None:
    """合法 C11 与 C++17 main() 程序在加固容器内通过 -fsyntax-only 检查，且 0 容器残留。"""
    c_code = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        "    int a = 0, b = 0;\n"
        "    if (scanf(\"%d %d\", &a, &b) == 2) {\n"
        "        for (int i = 0; i < 2; ++i) {\n"
        "            printf(\"%d\\n\", a + b + i);\n"
        "        }\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    cpp_code = (
        "#include <iostream>\n"
        "#include <vector>\n\n"
        "int main() {\n"
        "    std::vector<int> nums = {1, 2, 3};\n"
        "    int sum = 0;\n"
        "    for (int v : nums) {\n"
        "        sum += v;\n"
        "    }\n"
        "    std::cout << sum << '\\n';\n"
        "    return 0;\n"
        "}\n"
    )

    res_c = await analyze_static(c_code, language="c", filename="main.c")
    assert res_c.syntax_valid is True
    assert res_c.signature_mismatch is False
    assert res_c.max_loop_depth >= 1
    assert res_c.cyclomatic_complexity >= 2

    res_cpp = await analyze_static(cpp_code, language="cpp", filename="main.cpp")
    assert res_cpp.syntax_valid is True
    assert res_cpp.signature_mismatch is False
    assert _count_leftover_sandbox_containers() == 0


async def test_clike_compile_error_exact_line_and_warning_non_blocking() -> None:
    """C++ 编译错误返回精确行号且 syntax_valid=False；纯告警保持 syntax_valid=True。"""
    broken_cpp = (
        "#include <iostream>\n"
        "#include <string>\n\n"
        "int main() {\n"
        "    std::string line\n"
        "    std::getline(std::cin, line);\n"
        "    undeclared_stack.push_back('(');\n"
        "    return 0;\n"
        "}\n"
    )
    res_err = await analyze_static(broken_cpp, language="cpp", filename="main.cpp")
    assert res_err.syntax_valid is False
    gpp_errors = [i for i in res_err.issues if i.source == "g++" and i.severity == "error"]
    assert len(gpp_errors) >= 1
    assert any(i.line in {5, 6, 7} for i in gpp_errors)
    assert len(res_err.issue_lines) >= 1

    warn_c = (
        "#include <stdio.h>\n\n"
        "int main(void) {\n"
        "    int unused_local_counter = 42;\n"
        "    printf(\"ok\\n\");\n"
        "    return 0;\n"
        "}\n"
    )
    res_warn = await analyze_static(warn_c, language="c", filename="main.c")
    assert res_warn.syntax_valid is True
    warn_issues = [i for i in res_warn.issues if i.source == "gcc" and i.severity == "warning"]
    assert len(warn_issues) >= 1
    assert warn_issues[0].line == 4
    assert warn_issues[0].code == "-Wunused-variable"
    assert _count_leftover_sandbox_containers() == 0


async def test_clike_malicious_include_etc_passwd_isolated_in_container() -> None:
    """恶意 #include \"/etc/passwd\" 强制在无网只读非特权容器内拦截，不接触宿主机且 0 容器残留。"""
    malicious_c = (
        '#include "/etc/passwd"\n'
        "int main(void) {\n"
        "    return 0;\n"
        "}\n"
    )
    res = await analyze_static(malicious_c, language="c", filename="main.c")

    assert res.syntax_valid is False
    assert any(i.source == "gcc" and i.severity == "error" for i in res.issues)
    assert 1 in res.issue_lines
    # 确保错误摘要中不会回显容器或任何系统的 root:x:0:0 敏感行原文
    for iss in res.issues:
        assert "root:x:0:0" not in iss.message
    assert _count_leftover_sandbox_containers() == 0
