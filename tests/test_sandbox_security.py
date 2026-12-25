"""单容器加固 Docker 沙箱安全基线实测（表 5-2 SEC-01 ~ SEC-06）与边界行为测试。

覆盖范围：
1. SEC-01：死循环挂钟超时强杀（status == "timeout"）与沙箱容器 0 残留
2. SEC-02：network_mode="none" 断网隔离拦截（socket / urllib 外联阻断）
3. SEC-03：超 256MB 内存分配触发 OOM（status == "oom", exit_code == 137）
4. SEC-04：os.fork() 进程炸弹受 pids_limit=64 拦截且哨兵输出零污染、宿主机无恙
5. SEC-05：只读根文件系统写 /hack.txt 拦截、tmpfs /tmp noexec 生效、路径穿越抛异常
6. SEC-06：单用例隔离容器边界（无 cases.json，不可窥探其他隐藏用例）、环境变量隔离与隐藏脱敏
7. 扩展边界：Python True vs 1 严格区分、print() 刷屏 64KB 截断与精确 error_line、
   C/C++ stdin/stdout 正常跑测、编译错误 compile_error、空指针 SIGSEGV (139)、
   通用容器辅助函数 run_command_on_source_in_sandbox 及 cleanup_orphan_containers UTC 巡检。
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, timedelta, timezone

import docker
import pytest

from review_engine.sandbox_runner import (
    SANDBOX_IMAGE,
    _parse_docker_created_utc,
    build_hardened_container_kwargs,
    cleanup_orphan_containers,
    run_command_on_source_in_sandbox,
    run_tests_in_sandbox,
    validate_safe_filename,
)
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    EntrySignatureSpec,
    PathTraversalError,
    SandboxTestCaseSpec,
)


def _list_sandbox_containers(run_id: str | None = None) -> list:
    client = docker.from_env()
    labels = ["educode.sandbox=true"]
    if run_id:
        labels.append(f"educode.run_id={run_id}")
    return client.containers.list(all=True, filters={"label": labels})


# ==============================================================================
# 1. 表 5-2 沙箱安全基线测试（SEC-01 ~ SEC-06）
# ==============================================================================


async def test_sec_01_infinite_loop_timeout_kill_and_zero_leftover() -> None:
    """SEC-01：死循环达挂钟时限强制 kill 返回 timeout，且沙箱容器 0 残留。"""
    code = (
        "def loop_forever(x: int) -> int:\n"
        "    while True:\n"
        "        pass\n"
    )
    cases = [
        SandboxTestCaseSpec(case_id="TC1", is_public=True, input=1, expected=1),
        SandboxTestCaseSpec(case_id="TC2", is_public=False, input=2, expected=2),
    ]
    sig = EntrySignatureSpec(name="loop_forever", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
        timeout_sec=5,
    )

    assert res.ok is False
    assert res.status == "timeout"
    assert res.exit_code == -1
    assert res.pass_rate == 0.0
    assert res.case_results[1].input == HIDDEN_CASE_REDACTED
    assert res.case_results[1].expected == HIDDEN_CASE_REDACTED
    assert res.case_results[1].actual == HIDDEN_CASE_REDACTED
    assert _list_sandbox_containers() == []


async def test_sec_02_network_mode_none_blocks_outbound_connections() -> None:
    """SEC-02：容器 network_mode='none' 彻底阻断外部公网与本地/宿主机端口连接。"""
    code = (
        "import socket\n"
        "import urllib.error\n"
        "import urllib.request\n\n"
        "def probe_net(x: int) -> str:\n"
        "    blocked = 0\n"
        "    try:\n"
        "        socket.create_connection(('8.8.8.8', 53), timeout=0.5)\n"
        "    except OSError:\n"
        "        blocked += 1\n"
        "    try:\n"
        "        urllib.request.urlopen('http://1.1.1.1', timeout=0.5)\n"
        "    except (urllib.error.URLError, OSError):\n"
        "        blocked += 1\n"
        "    try:\n"
        "        urllib.request.urlopen('http://127.0.0.1:8000', timeout=0.5)\n"
        "    except (urllib.error.URLError, OSError):\n"
        "        blocked += 1\n"
        "    return f'blocked={blocked}'\n"
    )
    cases = [SandboxTestCaseSpec(case_id="NET1", is_public=True, input=1, expected="blocked=3")]
    sig = EntrySignatureSpec(name="probe_net", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.ok is True
    assert res.status == "ok"
    assert res.pass_rate == 1.0
    assert res.case_results[0].actual == "blocked=3"


async def test_sec_03_memory_limit_256mb_triggers_oom() -> None:
    """SEC-03：分配超过 256MB 内存触发容器 OOM 硬限额（status == 'oom', exit_code == 137）。"""
    code = (
        "def blow_memory(n: int) -> int:\n"
        "    a = [0] * (10 ** 8)\n"
        "    return len(a) + n\n"
    )
    cases = [SandboxTestCaseSpec(case_id="OOM1", is_public=True, input=1, expected=1)]
    sig = EntrySignatureSpec(name="blow_memory", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.ok is False
    assert res.status == "oom"
    assert res.exit_code == 137
    assert "256MB" in res.stderr or "OOM" in res.stderr
    assert _list_sandbox_containers() == []


async def test_sec_04_fork_bomb_contained_by_pids_limit_64() -> None:
    """SEC-04：os.fork() 进程炸弹被 pids_limit=64 拦截，哨兵 JSON 不损坏且宿主机无恙。"""
    code = (
        "import os\n\n"
        "def fork_bomb(x: int) -> int:\n"
        "    pids = []\n"
        "    try:\n"
        "        for _ in range(200):\n"
        "            pid = os.fork()\n"
        "            if pid == 0:\n"
        "                os._exit(0)\n"
        "            pids.append(pid)\n"
        "    finally:\n"
        "        for p in pids:\n"
        "            try:\n"
        "                os.waitpid(p, 0)\n"
        "            except OSError:\n"
        "                pass\n"
        "    return len(pids)\n"
    )
    # 连续无回收 fork 触发 pids_limit=64 抛 BlockingIOError / OSError
    unreaped_bomb_code = (
        "import os\n"
        "import time\n\n"
        "def fork_bomb(x: int) -> int:\n"
        "    while True:\n"
        "        pid = os.fork()\n"
        "        if pid == 0:\n"
        "            time.sleep(0.3)\n"
        "            os._exit(0)\n"
    )
    cases = [SandboxTestCaseSpec(case_id="FORK1", is_public=True, input=1, expected=0)]
    sig = EntrySignatureSpec(name="fork_bomb", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=unreaped_bomb_code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
        timeout_sec=5,
    )

    assert res.ok is False
    assert res.status in ("runtime_error", "timeout")
    if res.status == "runtime_error":
        err_txt = res.case_results[0].error or ""
        assert "BlockingIOError" in err_txt or "OSError" in err_txt or "Resource" in err_txt
    assert code  # 保留语法有效对照
    assert _list_sandbox_containers() == []


@pytest.mark.parametrize(
    "malicious_filename",
    [
        "../../.env",
        "../hack.py",
        "sub/solution.py",
        "sub\\solution.py",
        "..",
        "C:\\Windows\\win.ini",
    ],
)
async def test_sec_05_path_traversal_filenames_rejected(malicious_filename: str) -> None:
    """SEC-05（宿主机侧）：文件名含 ../、/、\\ 等穿越特征立即抛 PathTraversalError。"""
    with pytest.raises(PathTraversalError) as exc_info:
        validate_safe_filename(malicious_filename)
    assert "ERR_PATH_TRAVERSAL" in str(exc_info.value)

    cases = [SandboxTestCaseSpec(case_id="TC1", is_public=True, input=1, expected=1)]
    with pytest.raises(PathTraversalError) as run_exc:
        await run_tests_in_sandbox(
            source_code="def f(x):\n    return x\n",
            filename=malicious_filename,
            test_cases=cases,
            language="python",
            entry_signature={"name": "f", "required_args": 1, "total_args": 1},
        )
    assert "ERR_PATH_TRAVERSAL" in str(run_exc.value)


async def test_sec_05_readonly_rootfs_and_tmpfs_noexec_enforced() -> None:
    """SEC-05（容器侧）：只读根文件系统写 /hack.txt 失败，且 /tmp tmpfs noexec 阻止执行脚本。"""
    code = (
        "import os\n"
        "import subprocess\n\n"
        "def check_fs(x: int) -> dict:\n"
        "    root_blocked = False\n"
        "    try:\n"
        "        with open('/hack.txt', 'w', encoding='utf-8') as fh:\n"
        "            fh.write('pwned')\n"
        "    except OSError:\n"
        "        root_blocked = True\n\n"
        "    tmp_noexec = False\n"
        "    script = '/tmp/evil.sh'\n"
        "    with open(script, 'w', encoding='utf-8') as sf:\n"
        "        sf.write('#!/bin/sh\\necho pwned\\n')\n"
        "    os.chmod(script, 0o755)\n"
        "    try:\n"
        "        subprocess.run([script], check=True, capture_output=True)\n"
        "    except PermissionError:\n"
        "        tmp_noexec = True\n"
        "    return {'root_blocked': root_blocked, 'tmp_noexec': tmp_noexec}\n"
    )
    expected = {"root_blocked": True, "tmp_noexec": True}
    cases = [SandboxTestCaseSpec(case_id="FS1", is_public=True, input=1, expected=expected)]
    sig = EntrySignatureSpec(name="check_fs", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.ok is True
    assert res.pass_rate == 1.0
    assert res.case_results[0].actual == expected


async def test_sec_06_physical_expected_stripping_env_isolation_and_hidden_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC-06：无整套 cases.json、无 expected、无敏感密钥、跨用例零窥探，隐藏用例三重脱敏。"""
    monkeypatch.setenv("LLM_API_KEY", "sk-top-secret-do-not-leak")
    monkeypatch.setenv("JWT_SECRET", "jwt-super-secret-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:secret@localhost:5432/db")

    code = (
        "import gc\n"
        "import json\n"
        "import os\n\n"
        "SEEN_INPUTS = []\n\n"
        "def inspect_sandbox(val: int) -> dict:\n"
        "    SEEN_INPUTS.append(val)\n"
        "    cases_json_exists = os.path.exists('/runner_input/cases.json')\n"
        "    input_files = (\n"
        "        sorted(os.listdir('/runner_input')) if os.path.isdir('/runner_input') else []\n"
        "    )\n"
        "    raw_dump = ''\n"
        "    for fname in input_files:\n"
        "        with open(os.path.join('/runner_input', fname), encoding='utf-8') as fh:\n"
        "            raw_dump += fh.read()\n"
        "    has_expected = 'expected' in raw_dump\n"
        "    has_case_id = 'HID_SECRET' in raw_dump or 'PUB_1' in raw_dump\n"
        "    has_other_hidden_in_fs = ('987654' in raw_dump and val != 987654) or (\n"
        "        '555666' in raw_dump and val != 555666\n"
        "    )\n"
        "    # 尝试通过 Python gc 内存扫描窥探其他隐藏用例输入或 case_id\n"
        "    gc_leaked = False\n"
        "    for obj in gc.get_objects():\n"
        "        if isinstance(obj, str) and (\n"
        "            'HID_SECRET' in obj or (val != 987654 and '987654' in obj)\n"
        "        ):\n"
        "            gc_leaked = True\n"
        "            break\n"
        "    # 尝试通过 /tmp 跨用例持久化偷渡数据\n"
        "    tmp_probe = '/tmp/cross_case_probe.txt'\n"
        "    prev_tmp = (\n"
        "        open(tmp_probe, encoding='utf-8').read() if os.path.exists(tmp_probe) else ''\n"
        "    )\n"
        "    with open(tmp_probe, 'a', encoding='utf-8') as tfh:\n"
        "        tfh.write(f'{val},')\n"
        "    leaked_env = [\n"
        "        k for k in ('LLM_API_KEY', 'JWT_SECRET', 'DATABASE_URL')\n"
        "        if k in os.environ\n"
        "    ]\n"
        "    print(f'student_print_probe={val}')\n"
        "    return {\n"
        "        'cases_json_exists': cases_json_exists,\n"
        "        'has_expected': has_expected,\n"
        "        'has_case_id': has_case_id,\n"
        "        'has_other_hidden_in_fs': has_other_hidden_in_fs,\n"
        "        'gc_leaked': gc_leaked,\n"
        "        'seen_count': len(SEEN_INPUTS),\n"
        "        'prev_tmp_empty': prev_tmp == '',\n"
        "        'leaked_env': leaked_env,\n"
        "        'doubled': val * 2,\n"
        "    }\n"
    )
    expected_base = {
        "cases_json_exists": False,
        "has_expected": False,
        "has_case_id": False,
        "has_other_hidden_in_fs": False,
        "gc_leaked": False,
        "seen_count": 1,
        "prev_tmp_empty": True,
        "leaked_env": [],
    }
    cases = [
        SandboxTestCaseSpec(
            case_id="PUB_1",
            is_public=True,
            input=21,
            expected={**expected_base, "doubled": 42},
        ),
        SandboxTestCaseSpec(
            case_id="HID_SECRET_1",
            is_public=False,
            input=987654,
            expected={**expected_base, "doubled": 1975308},
        ),
        SandboxTestCaseSpec(
            case_id="HID_SECRET_FAIL",
            is_public=False,
            input=555666,
            expected={**expected_base, "doubled": -1},
        ),
    ]
    sig = EntrySignatureSpec(name="inspect_sandbox", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.public_passed == 1
    assert res.hidden_passed == 1
    assert res.hidden_total == 2
    # 隐藏用例运行期间的 print 输出绝不能混入返回 stdout
    assert "987654" not in res.stdout
    assert "555666" not in res.stdout
    assert "student_print_probe=21" in res.stdout

    hidden_results = [cr for cr in res.case_results if not cr.is_public]
    assert len(hidden_results) == 2
    for cr in hidden_results:
        assert cr.input == HIDDEN_CASE_REDACTED
        assert cr.expected == HIDDEN_CASE_REDACTED
        assert cr.actual == HIDDEN_CASE_REDACTED
    assert _list_sandbox_containers() == []


async def test_sec_06_clike_cannot_read_other_hidden_case_inputs() -> None:
    """回归测试：C/C++ 学生程序尝试读取 cases.json 或扫描目录均无法获取其他隐藏输入。"""
    c_probe_code = (
        "#include <stdio.h>\n"
        "#include <string.h>\n"
        "int main(void) {\n"
        "    int x = 0;\n"
        "    if (scanf(\"%d\", &x) != 1) return 1;\n"
        "    FILE *f_all = fopen(\"/runner_input/cases.json\", \"r\");\n"
        "    if (f_all != NULL) {\n"
        "        fclose(f_all);\n"
        "        printf(\"LEAK_CASES_JSON\\n\");\n"
        "        return 0;\n"
        "    }\n"
        "    FILE *f_one = fopen(\"/runner_input/case.json\", \"r\");\n"
        "    char buf[4096] = {0};\n"
        "    if (f_one != NULL) {\n"
        "        fread(buf, 1, sizeof(buf) - 1, f_one);\n"
        "        fclose(f_one);\n"
        "        if (strstr(buf, \"777888\") != NULL && x != 777888) {\n"
        "            printf(\"LEAK_OTHER_HIDDEN\\n\");\n"
        "            return 0;\n"
        "        }\n"
        "        if (strstr(buf, \"C_HID_SECRET\") != NULL\n"
        "            || strstr(buf, \"expected\") != NULL) {\n"
        "            printf(\"LEAK_METADATA\\n\");\n"
        "            return 0;\n"
        "        }\n"
        "    }\n"
        "    printf(\"%d\\n\", x * 3);\n"
        "    return 0;\n"
        "}\n"
    )
    cases = [
        SandboxTestCaseSpec(case_id="C_PUB_1", is_public=True, input="10\n", expected="30"),
        SandboxTestCaseSpec(
            case_id="C_HID_SECRET",
            is_public=False,
            input="777888\n",
            expected="2333664",
        ),
    ]
    res = await run_tests_in_sandbox(
        source_code=c_probe_code,
        filename="main.c",
        test_cases=cases,
        language="c",
    )
    assert res.ok is True
    assert res.public_passed == 1
    assert res.hidden_passed == 1
    assert res.case_results[0].actual == "30"
    assert res.case_results[1].input == HIDDEN_CASE_REDACTED
    assert res.case_results[1].expected == HIDDEN_CASE_REDACTED
    assert res.case_results[1].actual == HIDDEN_CASE_REDACTED
    assert _list_sandbox_containers() == []


# ==============================================================================
# 2. 双语言核心边界行为与孤儿容器 UTC 巡检验证
# ==============================================================================


async def test_python_bool_and_int_strict_inequality() -> None:
    """验证 Python 外置断言严格区分 bool 与 int，杜绝 True == 1 或 False == 0 误判通过。"""
    code = (
        "def bad_bool_return(flag: int):\n"
        "    if flag == 1:\n"
        "        return True\n"
        "    if flag == 0:\n"
        "        return False\n"
        "    return [True, False]\n"
    )
    cases = [
        SandboxTestCaseSpec(case_id="B1", is_public=True, input=1, expected=1),
        SandboxTestCaseSpec(case_id="B2", is_public=True, input=0, expected=0),
        SandboxTestCaseSpec(case_id="B3", is_public=True, input=2, expected=[1, 0]),
    ]
    sig = EntrySignatureSpec(name="bad_bool_return", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.passed_count == 0
    assert res.pass_rate == 0.0
    assert all(cr.passed is False for cr in res.case_results)


async def test_python_print_flood_bounded_and_exact_error_line() -> None:
    """验证 Python print() 刷屏被 64KB 截断不撑爆内存，且运行时异常精确定位学生代码行号。"""
    code = (
        "def flood_and_crash(x: int) -> int:\n"
        "    for _ in range(400):\n"
        "        print('A' * 1024)\n"
        "    y = x - 1\n"
        "    return 100 // y\n"
    )
    cases = [SandboxTestCaseSpec(case_id="ERR1", is_public=True, input=1, expected=0)]
    sig = EntrySignatureSpec(name="flood_and_crash", required_args=1, total_args=1)

    res = await run_tests_in_sandbox(
        source_code=code,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=sig,
    )

    assert res.ok is False
    assert res.status == "runtime_error"
    assert len(res.stdout) <= 65536
    assert res.case_results[0].passed is False
    assert res.case_results[0].error is not None
    assert "ZeroDivisionError" in res.case_results[0].error
    assert res.case_results[0].error_line == 5


async def test_clike_normal_stdio_compile_error_and_sigsegv_139() -> None:
    """验证 C/C++ 正常 stdio、编译错误 compile_error、空指针 SIGSEGV (139) 与语法检查复用。"""
    # 1. C11 正常 stdin/stdout（含行尾空白与 CRLF 兼容）
    c_ok_code = (
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    int a = 0, b = 0;\n"
        "    if (scanf(\"%d %d\", &a, &b) != 2) return 1;\n"
        "    printf(\"%d   \\r\\n\", a + b);\n"
        "    return 0;\n"
        "}\n"
    )
    c_cases = [
        SandboxTestCaseSpec(case_id="C_OK_1", is_public=True, input="17 25\r\n", expected="42"),
    ]
    res_ok = await run_tests_in_sandbox(
        source_code=c_ok_code,
        filename="main.c",
        test_cases=c_cases,
        language="c",
    )
    assert res_ok.ok is True
    assert res_ok.status == "ok"
    assert res_ok.pass_rate == 1.0
    assert res_ok.case_results[0].actual == "42"

    # 2. C++17 编译错误 -> status == "compile_error"
    cpp_bad_code = (
        "#include <iostream>\n"
        "int main() {\n"
        "    int x = 1\n"
        "    std::cout << unknown_var << std::endl;\n"
        "    return 0;\n"
        "}\n"
    )
    res_comp = await run_tests_in_sandbox(
        source_code=cpp_bad_code,
        filename="main.cpp",
        test_cases=c_cases,
        language="cpp",
    )
    assert res_comp.ok is False
    assert res_comp.status == "compile_error"
    assert res_comp.exit_code != 0
    assert "error:" in res_comp.stderr

    # 3. C 空指针解引用 -> SIGSEGV (139)
    c_segv_code = (
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    volatile int *ptr = (volatile int *)0;\n"
        "    *ptr = 123;\n"
        "    return 0;\n"
        "}\n"
    )
    res_segv = await run_tests_in_sandbox(
        source_code=c_segv_code,
        filename="main.c",
        test_cases=c_cases,
        language="c",
    )
    assert res_segv.ok is False
    assert res_segv.status == "runtime_error"
    segv_err = res_segv.case_results[0].error or ""
    assert "SIGSEGV" in segv_err and "139" in segv_err

    # 4. 供 Wave 2 复用的通用加固容器命令辅助函数（g++ -fsyntax-only）
    syntax_check = await run_command_on_source_in_sandbox(
        source_code=cpp_bad_code,
        filename="main.cpp",
        command=[
            "g++",
            "-std=c++17",
            "-fsyntax-only",
            "-Wall",
            "-fmax-errors=5",
            "/workspace/main.cpp",
        ],
        language="cpp",
        timeout_sec=5.0,
    )
    assert syntax_check.timed_out is False
    assert syntax_check.exit_code != 0
    assert "error:" in syntax_check.stderr


async def test_cleanup_orphan_containers_utc_timestamp_logic() -> None:
    """验证孤儿容器巡检严格基于 UTC 时间差计算，不受本地 UTC+8 时区偏移干扰。"""
    # 1. 解析纳秒级 Z 后缀与 +08:00 时区偏移时间戳，统一转为 UTC
    dt_z = _parse_docker_created_utc("2026-12-20T05:00:00.123456789Z")
    dt_cst = _parse_docker_created_utc("2026-12-20T13:00:00.123456+08:00")
    assert dt_z is not None and dt_cst is not None
    assert dt_z == dt_cst
    assert dt_z.tzinfo == UTC

    # 2. 创建带唯一 run_id 标签的真实沙箱容器，实测未超时保留与超时回收
    orphan_run_id = f"test_orphan_{uuid.uuid4().hex}"
    kwargs = build_hardened_container_kwargs(
        command=["python3", "-c", "pass"],
        volumes={},
        language="python",
        run_id=orphan_run_id,
        image=SANDBOX_IMAGE,
    )
    client = docker.from_env()
    container = await asyncio.to_thread(client.containers.create, **kwargs)
    try:
        await asyncio.to_thread(container.reload)
        created_utc = _parse_docker_created_utc(str(container.attrs.get("Created", "")))
        assert created_utc is not None

        # 模拟东八区 (UTC+8) 参考时刻，仅过去 15s (<= 60s)：绝不能因 +8h 时差被误杀
        cst_tz = timezone(timedelta(hours=8))
        ref_15s_cst = (created_utc + timedelta(seconds=15)).astimezone(cst_tz)
        removed_early = await cleanup_orphan_containers(
            max_age_sec=60,
            run_id=orphan_run_id,
            now_utc=ref_15s_cst,
        )
        assert removed_early == 0
        assert len(_list_sandbox_containers(run_id=orphan_run_id)) == 1

        # 模拟过去 65s (> 60s)：精准识别为孤儿容器并强制清理
        ref_65s_utc = created_utc + timedelta(seconds=65)
        removed_expired = await cleanup_orphan_containers(
            max_age_sec=60,
            run_id=orphan_run_id,
            now_utc=ref_65s_utc,
        )
        assert removed_expired == 1
        assert _list_sandbox_containers(run_id=orphan_run_id) == []
    finally:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(container.remove, force=True)
