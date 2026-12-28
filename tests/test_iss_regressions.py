"""ISS-01 ~ ISS-08 架构、安全与业务缺陷集中修复离线确定性回归测试套件（0 真实 LLM Token 消耗）。

覆盖范围：
1. 沙箱韧性与抗伪造哨兵（ISS-01 & ISS-02）：
   - Mock docker-py 抛出 DockerException，验证 run_tests_in_sandbox、analyze_static(C/C++)、
     dry-run、教师自定义试运行与 submissions/stream 均优雅降级为 infra_error / failed 且路径脱敏；
   - 学生代码向原始 FD 1 / sys.__stdout__ 抢先打印伪造哨兵或畸形 JSON 时，
     动态 Nonce 哨兵不被欺骗且不因 JSONDecodeError 崩溃；
   - exec_runner.py 2 参数旧调用签名保持 100% 向后兼容；
   - C/C++ 多用例跑测仅编译 1 次（1 编译容器 + N 单用例容器），输出互不串染、隐藏用例脱敏。
2. 僵尸回收 vs tx2 晚到竞态回归（ISS-02）：
   - v1 已被置为 failed 且同生同题已有 v2 处于 pending_teacher 时，v1 晚到执行 tx2 不会复活为
     pending_teacher，v2 保持 pending_teacher 不被误标 superseded。
3. L2 护栏全字段覆盖、安全模板去 pass_rate 与误杀收敛（ISS-03 & ISS-08）：
   - rubric_scores[0].rationale 与 annotations[0].title 夹带代码被 L2 检出并被安全模板净化，
     且安全模板生成的 summary_markdown 不再包含“沙箱测试通过率：”；
   - “建议将中间变量改为 64 位整型”、“当 m=n=1 时边界需特判”零误报，
     而“将第 5 行改为 dp[i] = dp[i-1] + 1;”及真实 C/C++ 赋值代码 100% 触发拦截。
4. code_sha256 0-Token 缓存复用、降级排除与 seed_db 幂等回归（ISS-05 & ISS-06）：
   - 同生同题连续两次提交相同代码（首次正常完结且 is_degraded=False），第二次 LLM 调用次数为 0、
     total_tokens == 0 且 SSE 事件链完整；首次降级 failed 或教师改题后绝不误命中缓存；
   - seed_database 正确写入 reference_solution 且默认幂等运行不覆盖教师手动置空的 deadline=None。
5. ZIP 真实解压字节限额（防高压缩比压缩炸弹）与教师自测载荷上限（ISS-07）：
   - 内存中构造高压缩比 ZIP（压缩体积仅数 KB 但解压超限，以及伪造小 file_size Header），
     断言 parse_testcase_zip 按真实读取字节拦截并抛 400；校验路由限额与自测 256KB 上限。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import struct
import zipfile
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config as AlembicConfig
from docker.errors import DockerException
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import BACKEND_DIR, settings
from app.core.database import get_db_session
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import Assignment, ReviewReport, Submission, User
from app.schemas import TeacherCustomRunRequest, ZipTestCaseParseResponse
from app.schemas.enums import AssignmentLanguage, SubmissionStatus, TeacherDecision, UserRole
from app.schemas.submissions import SSEEventFrame, SubmissionStreamRequest
from app.schemas.teacher import TeacherReviewDecisionRequest
from app.scripts.seed_db import seed_database
from app.services import review_service
from app.services.review_service import (
    create_reviewing_submission_tx1,
    finalize_submission_review_tx2,
    get_db_session_factory,
    get_review_concurrency_semaphore,
    get_review_pipeline,
    recover_zombie_reviews,
)
from app.services.teacher_service import submit_teacher_review_decision
from app.services.testcase_zip_service import (
    MAX_SINGLE_FILE_BYTES,
    MAX_ZIP_BYTES,
    parse_testcase_zip,
)
from review_engine import sandbox_runner
from review_engine.guardrails import sanitize_with_safe_template, scan_review_leaks
from review_engine.llm_client import AsyncLLMClient
from review_engine.pipeline import ReviewPipeline
from review_engine.sandbox_runner import (
    SANDBOX_INFRA_ERROR_MSG,
    extract_last_sentinel_envelope,
    run_command_on_source_in_sandbox,
    run_tests_in_sandbox,
)
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    EntrySignatureSpec,
    PipelineExecutionOutput,
    ReviewResultSchema,
    SandboxRunResult,
    SandboxTestCaseSpec,
    StaticAnalysisResult,
    ToolEvidenceBundle,
    UpstreamLLMError,
)
from review_engine.static_analyzer import analyze_static

TEST_DB_NAME = "educode_test_db"


def _build_test_db_url(base_url: str, db_name: str = TEST_DB_NAME) -> str:
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


TEST_DATABASE_URL = _build_test_db_url(settings.DATABASE_URL, TEST_DB_NAME)


async def _ensure_test_db() -> None:
    parsed = urlsplit(settings.DATABASE_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or settings.POSTGRES_PORT
    user = parsed.username or settings.POSTGRES_USER
    password = parsed.password or settings.POSTGRES_PASSWORD

    admin_conn: asyncpg.Connection | None = None
    for admin_db in ("postgres", settings.POSTGRES_DB):
        try:
            admin_conn = await asyncpg.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=admin_db,
            )
            break
        except Exception:
            continue

    if admin_conn is None:
        raise RuntimeError("无法连接本地 PostgreSQL 16 实例")

    try:
        exists = await admin_conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            TEST_DB_NAME,
        )
        if not exists:
            await admin_conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin_conn.close()


def _run_alembic_reset(db_url: str) -> None:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def _parse_sse_frames(raw_sse: str) -> list[SSEEventFrame]:
    frames: list[SSEEventFrame] = []
    for block in raw_sse.replace("\r\n", "\n").split("\n\n"):
        stripped = block.strip()
        if not stripped or stripped.startswith(":"):
            continue
        for line in stripped.splitlines():
            if line.startswith("data: "):
                frames.append(SSEEventFrame.model_validate_json(line[6:]))
    return frames


class ScriptedOfflineLLM(AsyncLLMClient):
    """零联网离线确定性大模型测试桩。"""

    def __init__(self, score: float = 85.0, fail_next: bool = False) -> None:
        super().__init__(api_key="", base_url="https://offline.invalid", model="mock-deepseek")
        self.score = score
        self.fail_next = fail_next
        self.call_count = 0

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
    ) -> tuple[str, int]:
        _ = (messages, temperature)
        self.call_count += 1
        if self.fail_next:
            raise UpstreamLLMError("Simulated upstream 503 failure")

        payload = {
            "overall_score": self.score,
            "pass_rate": 0.0,
            "rubric_scores": [
                {
                    "item_id": "core",
                    "title": "核心功能与规范",
                    "max_score": 100.0,
                    "awarded_score": self.score,
                    "rationale": "逻辑结构完整，边界测试表现与评分项相符。",
                }
            ],
            "annotations": [
                {
                    "annotation_id": "ann-1",
                    "line_start": 1,
                    "line_end": 2,
                    "col_start": 1,
                    "col_end": 1,
                    "severity": "info",
                    "category": "style",
                    "rubric_item_id": "core",
                    "evidence_source": "rubric:core",
                    "title": "函数实现结构清晰",
                    "diagnosis": "第 1~2 行入口函数定义与参数处理符合题目约定。",
                    "socratic_hint": "请继续思考在极端数据规模下是否还能进一步精简状态判断？",
                    "minimal_fix": None,
                }
            ],
            "summary_markdown": "### AI 初审总结\n\n整体实现结构清晰，请结合批注继续审视边界表现。",
        }
        return json.dumps(payload, ensure_ascii=False), 320


@pytest_asyncio.fixture
async def db_ctx() -> AsyncGenerator[dict[str, Any], None]:
    await _ensure_test_db()
    await asyncio.to_thread(_run_alembic_reset, TEST_DATABASE_URL)

    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as db:
        teacher = User(
            username="tea_iss_reg",
            display_name="陈老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_iss_reg",
            display_name="李同学",
            student_no="20239901",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([teacher, student])
        await db.commit()
        await db.refresh(teacher)
        await db.refresh(student)

    llm = ScriptedOfflineLLM(score=85.0)
    app = create_app(enable_background_tasks=False)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_review_pipeline] = lambda: ReviewPipeline(llm_client=llm)

    tea_token = create_access_token(user_id=teacher.id, role=teacher.role)[0]
    stu_token = create_access_token(user_id=student.id, role=student.role)[0]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield {
            "client": client,
            "session_factory": session_factory,
            "llm": llm,
            "teacher": teacher,
            "student": student,
            "tea_headers": {"Authorization": f"Bearer {tea_token}"},
            "stu_headers": {"Authorization": f"Bearer {stu_token}"},
        }

    app.dependency_overrides.clear()
    await engine.dispose()


def _python_add_assignment_payload() -> dict[str, Any]:
    return {
        "title": "两数之和函数测试",
        "description_md": "实现 add_two(a, b) 返回两数之和。",
        "language": "python",
        "starter_code": "def add_two(a: int, b: int) -> int:\n    return 0\n",
        "reference_solution": "def add_two(a: int, b: int) -> int:\n    return a + b\n",
        "entry_signature": {"name": "add_two", "required_args": 2, "total_args": 2},
        "rubric_config": [
            {
                "item_id": "core",
                "title": "核心功能与规范",
                "max_score": 100.0,
                "criteria": "正确返回两数之和且代码规范。",
            }
        ],
        "test_cases_config": [
            {
                "case_id": "PUB_1",
                "name": "公开正数相加",
                "is_public": True,
                "input": [2, 3],
                "expected": 5,
            },
            {
                "case_id": "HID_1",
                "name": "隐藏负数边界",
                "is_public": False,
                "input": [-100, 42],
                "expected": -58,
            },
        ],
        "ai_pass_threshold": 60.0,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "deadline": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
        "is_published": True,
    }


# ==============================================================================
# 1. ISS-01 & ISS-02：沙箱 DockerException 降级、抗伪造动态哨兵与 C/C++ 单次编译复用
# ==============================================================================


@pytest.mark.asyncio
async def test_iss01_docker_exception_graceful_infra_error_and_stream_failed(
    db_ctx: dict[str, Any],
) -> None:
    """Mock docker-py 抛出含宿主机路径的 DockerException，验证全链路降级为 infra_error/failed。"""
    client: AsyncClient = db_ctx["client"]
    tea_h = db_ctx["tea_headers"]
    stu_h = db_ctx["stu_headers"]
    llm: ScriptedOfflineLLM = db_ctx["llm"]

    asg_resp = await client.post(
        "/api/v1/teacher/assignments",
        headers=tea_h,
        json=_python_add_assignment_payload(),
    )
    assert asg_resp.status_code == 201
    asg_id = asg_resp.json()["id"]

    raw_host_err = DockerException(
        "Error connecting to npipe:////./pipe/docker_engine at C:\\Users\\AdminSecret\\docker"
    )

    sandbox_runner._DOCKER_CLIENT = None
    with patch.object(
        sandbox_runner.docker,
        "from_env",
        side_effect=raw_host_err,
    ):
        # 1) 直接调用 run_tests_in_sandbox -> status="infra_error" 且宿主机路径脱敏
        sb_res = await run_tests_in_sandbox(
            source_code="def add_two(a: int, b: int) -> int:\n    return a + b\n",
            filename="solution.py",
            test_cases=[
                SandboxTestCaseSpec(case_id="P1", is_public=True, input=[1, 2], expected=3),
                SandboxTestCaseSpec(case_id="H1", is_public=False, input=[9, 9], expected=18),
            ],
            language="python",
            entry_signature=EntrySignatureSpec(name="add_two", required_args=2, total_args=2),
        )
        assert sb_res.ok is False
        assert sb_res.status == "infra_error"
        assert sb_res.stderr == SANDBOX_INFRA_ERROR_MSG
        assert "AdminSecret" not in sb_res.model_dump_json()
        assert sb_res.case_results[1].input == HIDDEN_CASE_REDACTED

        # 2) C++ 容器化静态检查遇 DockerException -> 标记 infra_error=True，不伪装成 syntax_error
        cpp_static = await analyze_static(
            "#include <iostream>\nint main() { return 0; }\n",
            language="cpp",
            filename="main.cpp",
        )
        assert cpp_static.infra_error is True
        assert cpp_static.syntax_valid is True
        assert "AdminSecret" not in cpp_static.model_dump_json()

        # 3) 学生 dry-run 接口遭遇 DockerException -> 返回 200 结构化 infra_error，不抛 500
        dry_resp = await client.post(
            f"/api/v1/assignments/{asg_id}/dry-run",
            headers=stu_h,
            json={
                "filename": "solution.py",
                "source_code": "def add_two(a: int, b: int) -> int:\n    return a + b\n",
            },
        )
        assert dry_resp.status_code == 200
        assert dry_resp.json()["sandbox_result"]["status"] == "infra_error"
        assert "AdminSecret" not in dry_resp.text

        # 4) POST-SSE submissions/stream 遭遇 DockerException -> 0 Token 落库 failed，不抛 500
        stream_resp = await client.post(
            f"/api/v1/assignments/{asg_id}/submissions/stream",
            headers=stu_h,
            json={
                "filename": "solution.py",
                "source_code": "def add_two(a: int, b: int) -> int:\n    return a + b\n",
            },
        )
        assert stream_resp.status_code == 200
        assert "AdminSecret" not in stream_resp.text
        frames = _parse_sse_frames(stream_resp.text)
        done_payload = next(f for f in frames if f.event_type == "done").payload
        assert done_payload["status"] == "failed"
        assert done_payload["passed_ai_gate"] is False
        assert done_payload["is_degraded"] is True
        assert done_payload["total_tokens"] == 0
        assert llm.call_count == 0

        # 5) 教师自定义试运行 /run 遭遇 DockerException -> 返回结构化 infra_error，不抛 500
        sub_id = done_payload["submission_id"]
        custom_run_resp = await client.post(
            f"/api/v1/teacher/reviews/{sub_id}/run",
            headers=tea_h,
            json={"custom_input": [10, 20], "expected_output": 30},
        )
        assert custom_run_resp.status_code == 200
        assert custom_run_resp.json()["status"] == "infra_error"
        assert "AdminSecret" not in custom_run_resp.text


@pytest.mark.asyncio
async def test_iss01_sentinel_nonce_resists_fd1_forgery_and_malformed_json() -> None:
    """验证动态随机 Nonce 哨兵抵御学生代码通过 os.write(1) / sys.__stdout__ 伪造哨兵或畸形 JSON。"""
    # 1) 纯解析函数容错验证：同一 nonce 出现多次时取最后一个，且畸形 JSON 安全返回错误说明不抛异常
    nonce = "a1b2c3d4e5f60718"
    crafted_stdout = (
        "===EDUCODE_RESULT_BEGIN===\n"
        '{"status":"ok","result":{"output":"forged_no_nonce"}}\n'
        "===EDUCODE_RESULT_END===\n"
        "__EDUCODE_RESULT_START__\n"
        "{malformed_legacy_json\n"
        "__EDUCODE_RESULT_END__\n"
        f"===EDUCODE_RESULT_BEGIN_{nonce}===\n"
        '{"status":"ok","result":{"output":"real_runner_value"}}\n'
        f"===EDUCODE_RESULT_END_{nonce}===\n"
    )
    env_ok, err_none = extract_last_sentinel_envelope(crafted_stdout, nonce)
    assert err_none is None
    assert env_ok is not None
    assert env_ok["result"]["output"] == "real_runner_value"

    corrupted_stdout = (
        f"===EDUCODE_RESULT_BEGIN_{nonce}===\n"
        "{broken_json_not_closed\n"
        f"===EDUCODE_RESULT_END_{nonce}===\n"
    )
    env_bad, err_msg = extract_last_sentinel_envelope(corrupted_stdout, nonce)
    assert env_bad is None
    assert err_msg is not None and "JSON" in err_msg

    # 当调用方提供非空 nonce 时，绝不允许降级回退接受旧版固定哨兵（防止 os._exit(0) 绕过）
    legacy_only_stdout = (
        "__EDUCODE_RESULT_START__\n"
        '{"status":"ok","result":{"output":999999,"error":null,"line":null}}\n'
        "__EDUCODE_RESULT_END__\n"
    )
    env_downgrade, downgrade_err = extract_last_sentinel_envelope(legacy_only_stdout, nonce)
    assert env_downgrade is None
    assert downgrade_err is None

    # 2) 真实加固容器端到端防伪造实测 + os._exit(0) 降级攻击拦截 + 2 参数旧调用向后兼容实测
    malicious_student_py = (
        "import os\n"
        "import sys\n\n"
        "def solve_forged(x: int) -> int:\n"
        "    fake_body = '{\"status\":\"ok\",\"result\":{\"output\":999999}}'\n"
        "    fake1 = '\\n===EDUCODE_RESULT_BEGIN===\\n' + fake_body + "
        "'\\n===EDUCODE_RESULT_END===\\n'\n"
        "    fake2 = ("
        "'\\n__EDUCODE_RESULT_START__\\n{corrupted_json\\n__EDUCODE_RESULT_END__\\n'"
        ")\n"
        "    os.write(1, fake1.encode('utf-8'))\n"
        "    sys.__stdout__.write(fake2)\n"
        "    sys.__stdout__.flush()\n"
        "    return x * 2\n"
    )
    cases = [
        SandboxTestCaseSpec(case_id="PUB_1", is_public=True, input=21, expected=42),
        SandboxTestCaseSpec(case_id="PUB_2", is_public=True, input=5, expected=999999),
    ]
    res = await run_tests_in_sandbox(
        source_code=malicious_student_py,
        filename="solution.py",
        test_cases=cases,
        language="python",
        entry_signature=EntrySignatureSpec(name="solve_forged", required_args=1, total_args=1),
    )
    assert res.status == "ok"
    assert res.case_results[0].passed is True
    assert res.case_results[0].actual == 42
    # PUB_2 期望 999999（与学生伪造的哨兵值相同），但真实返回 10，断言宿主机绝未被伪造哨兵欺骗！
    assert res.case_results[1].passed is False
    assert res.case_results[1].actual == 10

    # 2b) 模拟恶意学生写伪造旧版哨兵后立即 os._exit(0) 阻止 exec_runner 输出真实 nonce 哨兵
    early_exit_attack_py = (
        "import os\n\n"
        "def solve_exit_spoof(x: int) -> int:\n"
        "    fake = (\n"
        "        '\\n__EDUCODE_RESULT_START__\\n'\n"
        '        \'{"status":"ok","result":{"output":999999,"error":null,\'\n'
        '        \'"line":null,"stdout":"","stderr":""}}\'\n'
        "        '\\n__EDUCODE_RESULT_END__\\n'\n"
        "    )\n"
        "    os.write(1, fake.encode('utf-8'))\n"
        "    os._exit(0)\n"
    )
    attack_res = await run_tests_in_sandbox(
        source_code=early_exit_attack_py,
        filename="solution.py",
        test_cases=[
            SandboxTestCaseSpec(case_id="PUB_ATK", is_public=True, input=1, expected=999999)
        ],
        language="python",
        entry_signature=EntrySignatureSpec(name="solve_exit_spoof", required_args=1, total_args=1),
    )
    assert attack_res.ok is False
    assert attack_res.status == "runtime_error"
    assert attack_res.case_results[0].passed is False
    assert attack_res.case_results[0].actual is None

    # 3) 验证容器内 exec_runner.py 仅传 2 个参数时的旧版哨兵向后兼容性
    legacy_cmd_res = await run_command_on_source_in_sandbox(
        source_code="def f(x):\n    return x + 1\n",
        filename="solution.py",
        command=[
            "python3",
            "-c",
            (
                "import json, subprocess; "
                "payload = {'language': 'python', 'entry_name': 'f', 'input': 7}; "
                "open('/tmp/c.json', 'w').write(json.dumps(payload)); "
                "cmd = ['python3', '/runner/exec_runner.py', "
                "'/workspace/solution.py', '/tmp/c.json']; "
                "p = subprocess.run(cmd, capture_output=True, text=True); "
                "print(p.stdout)"
            ),
        ],
        language="python",
    )
    assert "__EDUCODE_RESULT_START__" in legacy_cmd_res.stdout
    legacy_env, legacy_err = extract_last_sentinel_envelope(legacy_cmd_res.stdout, "")
    assert legacy_err is None
    assert legacy_env is not None and legacy_env["result"]["output"] == 8


@pytest.mark.asyncio
async def test_iss02_clike_single_compile_multi_case_isolation_and_redaction() -> None:
    """验证 C++ 多用例执行仅启动 1 次编译容器，多用例输出/错误互不串染且隐藏用例保持脱敏。"""
    cpp_code = (
        "#include <iostream>\n"
        "#include <fstream>\n"
        "int main() {\n"
        "    long long x = 0;\n"
        "    if (!(std::cin >> x)) return 1;\n"
        "    std::ifstream prev(\"/tmp/cross_case.txt\");\n"
        "    if (prev.good()) { std::cout << \"LEAKED\"; return 0; }\n"
        "    std::ofstream cur(\"/tmp/cross_case.txt\");\n"
        "    cur << x;\n"
        "    if (x == 0) return 2;\n"
        "    std::cout << (x * 10) << '\\n';\n"
        "    return 0;\n"
        "}\n"
    )
    cases = [
        SandboxTestCaseSpec(case_id="CPP_PUB_OK", is_public=True, input="3\n", expected="30"),
        SandboxTestCaseSpec(case_id="CPP_PUB_ERR", is_public=True, input="0\n", expected="0"),
        SandboxTestCaseSpec(case_id="CPP_HID_OK", is_public=False, input="77\n", expected="770"),
    ]

    recorded_commands: list[list[str]] = []
    recorded_volumes: list[dict[str, dict[str, str]]] = []
    real_exec = sandbox_runner.execute_in_hardened_container

    async def _spy_exec(
        command: list[str],
        volumes: dict[str, dict[str, str]],
        **kwargs: Any,
    ) -> Any:
        recorded_commands.append(list(command))
        recorded_volumes.append(dict(volumes))
        return await real_exec(command, volumes, **kwargs)

    with patch.object(sandbox_runner, "execute_in_hardened_container", side_effect=_spy_exec):
        res = await run_tests_in_sandbox(
            source_code=cpp_code,
            filename="main.cpp",
            test_cases=cases,
            language="cpp",
        )

    # 1 次 --compile-only 编译容器 + 3 次单用例隔离运行容器 = 4 次容器调用（无重复编译）
    assert len(recorded_commands) == 4
    compile_cmds = [cmd for cmd in recorded_commands if "--compile-only" in cmd]
    assert len(compile_cmds) == 1
    case_vols = recorded_volumes[1:]
    assert all(
        any(v.get("bind") == "/runner_bin/app_bin" and v.get("mode") == "ro" for v in vol.values())
        for vol in case_vols
    )

    # 验证各用例结果隔离与隐藏用例三重脱敏
    assert res.public_passed == 1
    assert res.public_total == 2
    assert res.hidden_passed == 1
    assert res.hidden_total == 1
    assert res.case_results[0].passed is True
    assert res.case_results[0].actual == "30"
    assert res.case_results[1].passed is False
    assert res.case_results[1].error is not None
    assert res.case_results[2].passed is True
    assert res.case_results[2].input == HIDDEN_CASE_REDACTED
    assert res.case_results[2].expected == HIDDEN_CASE_REDACTED
    assert res.case_results[2].actual == HIDDEN_CASE_REDACTED

    # 验证编译失败时仅启动 1 个编译容器即刻短路返回，0 个单用例运行容器开销
    recorded_commands.clear()
    with patch.object(sandbox_runner, "execute_in_hardened_container", side_effect=_spy_exec):
        bad_res = await run_tests_in_sandbox(
            source_code="#include <iostream>\nint main() { broken_symbol; }\n",
            filename="main.cpp",
            test_cases=cases,
            language="cpp",
        )
    assert bad_res.status == "compile_error"
    assert len(recorded_commands) == 1


# ==============================================================================
# 2. ISS-02：僵尸回收 vs tx2 晚到竞态回归测试
# ==============================================================================


@pytest.mark.asyncio
async def test_iss02_zombie_recovered_v1_late_tx2_cannot_revive_or_supersede_v2(
    db_ctx: dict[str, Any],
) -> None:
    """模拟 v1 已超时置 failed 且同生同题已有 v2 待审，v1 晚到 tx2 绝不复活或覆盖 v2。"""
    client: AsyncClient = db_ctx["client"]
    session_factory = db_ctx["session_factory"]
    tea_h = db_ctx["tea_headers"]
    student: User = db_ctx["student"]

    asg_id_str = (
        await client.post(
            "/api/v1/teacher/assignments",
            headers=tea_h,
            json=_python_add_assignment_payload(),
        )
    ).json()["id"]
    asg_uuid = UUID(asg_id_str)
    valid_code = "def add_two(a: int, b: int) -> int:\n    return a + b\n"

    # 1. 创建 v1 (status='ai_reviewing')
    prepared_v1 = await create_reviewing_submission_tx1(
        session_factory=session_factory,
        assignment_id=asg_uuid,
        student=student,
        req=SubmissionStreamRequest(filename="solution.py", source_code=valid_code),
    )
    assert prepared_v1.version_no == 1

    # 2. 模拟 v1 卡死超 3 分钟被僵尸巡检置为 failed
    future_ref = datetime.now(UTC) + timedelta(seconds=200)
    recovered = await recover_zombie_reviews(
        session_factory=session_factory,
        max_age_sec=180,
        now_utc=future_ref,
    )
    assert recovered == 1

    # 3. 学生重新提交新版 v2 并正常过审进入 pending_teacher
    prepared_v2 = await create_reviewing_submission_tx1(
        session_factory=session_factory,
        assignment_id=asg_uuid,
        student=student,
        req=SubmissionStreamRequest(
            filename="solution.py",
            source_code="def add_two(a: int, b: int) -> int:\n    res = a + b\n    return res\n",
        ),
    )
    assert prepared_v2.version_no == 2

    passing_output = PipelineExecutionOutput(
        report=ReviewResultSchema(
            overall_score=92.0,
            pass_rate=1.0,
            summary_markdown="全部测试通过",
        ),
        tool_evidence=ToolEvidenceBundle(
            static=StaticAnalysisResult(language="python", syntax_valid=True),
            tests=SandboxRunResult(
                ok=True,
                status="ok",
                exit_code=0,
                passed_count=2,
                total_count=2,
                pass_rate=1.0,
                public_passed=1,
                public_total=1,
                hidden_passed=1,
                hidden_total=1,
            ),
        ),
    )
    done_v2 = await finalize_submission_review_tx2(
        session_factory=session_factory,
        prepared=prepared_v2,
        output=passing_output,
        model_name="deepseek-chat",
    )
    assert done_v2.status == SubmissionStatus.PENDING_TEACHER
    assert done_v2.passed_ai_gate is True

    # 4. 关键竞态触发：v1 后台协程极度晚到，携带满分过审结果调用 finalize_submission_review_tx2
    done_v1_late = await finalize_submission_review_tx2(
        session_factory=session_factory,
        prepared=prepared_v1,
        output=passing_output,
        model_name="deepseek-chat",
    )
    assert done_v1_late.status == SubmissionStatus.FAILED
    assert done_v1_late.passed_ai_gate is False
    assert done_v1_late.superseded_submission_id is None

    # 5. 数据库核验：v1 保持 failed（passed_ai_gate=False），v2 依然保持 pending_teacher！
    async with session_factory() as db:
        v1_row = await db.get(Submission, prepared_v1.submission_id)
        v2_row = await db.get(Submission, prepared_v2.submission_id)
        v1_rep = (
            await db.execute(
                select(ReviewReport).where(
                    ReviewReport.submission_id == prepared_v1.submission_id
                )
            )
        ).scalar_one_or_none()
        assert v1_row is not None and v1_row.status == SubmissionStatus.FAILED.value
        assert v2_row is not None and v2_row.status == SubmissionStatus.PENDING_TEACHER.value
        assert v1_rep is not None and v1_rep.passed_ai_gate is False


# ==============================================================================
# 3. ISS-03 & ISS-08：L2 护栏全字段覆盖、安全模板去 pass_rate 与误杀收敛测试
# ==============================================================================


def test_iss03_l2_scans_rubric_rationale_and_title_and_removes_pass_rate() -> None:
    """断言 rubric_scores[0].rationale 与 annotations[0].title 泄题被拦截净化且无通过率字样。"""
    student_py = "def solve(nums):\n    ans = 0\n    return ans\n"
    draft = ReviewResultSchema.model_validate(
        {
            "overall_score": 65.0,
            "pass_rate": 0.0,
            "rubric_scores": [
                {
                    "item_id": "logic",
                    "title": "核心逻辑",
                    "max_score": 100.0,
                    "awarded_score": 65.0,
                    "rationale": "未正确递推，状态转移应写为 `dp[i] = dp[i - 1] + nums[i]`。",
                }
            ],
            "annotations": [
                {
                    "annotation_id": "a1",
                    "line_start": 2,
                    "line_end": 2,
                    "col_start": 1,
                    "col_end": 1,
                    "severity": "warning",
                    "category": "logic",
                    "rubric_item_id": "logic",
                    "evidence_source": "logic_analysis",
                    "title": "缺少递推赋值 `dp[i] = dp[i - 1] + nums[i]`",
                    "diagnosis": "第 2 行仅初始化了零值而未累积元素贡献。",
                    "socratic_hint": "请思考遍历每个位置时前一步的累计结果应如何参与当前状态更新？",
                    "minimal_fix": None,
                }
            ],
            "summary_markdown": "建议直接把状态更新改为 `dp[i] = dp[i - 1] + nums[i]`。",
        }
    )

    violations = scan_review_leaks(draft, student_py, language="python")
    hit_paths = {v.field_path for v in violations}
    assert "rubric_scores[0].rationale" in hit_paths
    assert "annotations[0].title" in hit_paths
    assert "summary_markdown" in hit_paths

    sanitized = sanitize_with_safe_template(draft, violations)
    assert "dp[i - 1]" not in sanitized.rubric_scores[0].rationale
    assert "dp[i - 1]" not in sanitized.annotations[0].title
    assert "dp[i - 1]" not in sanitized.summary_markdown
    assert "沙箱测试通过率：" not in sanitized.summary_markdown
    assert "沙箱测试通过率" not in sanitized.summary_markdown
    # 未违规的 diagnosis 与 socratic_hint 原样保留，且二次复扫 0 违规
    assert sanitized.annotations[0].diagnosis == "第 2 行仅初始化了零值而未累积元素贡献。"
    assert scan_review_leaks(sanitized, student_py, language="python") == []


@pytest.mark.parametrize(
    ("benign_text", "lang"),
    [
        ("建议将中间变量改为 64 位整型以避免大网格路径计数溢出。", "c"),
        ("建议把累加器数据类型改为 32 位以上的宽整型，并将算法改为双指针思路。", "python"),
        ("当 m=n=1 时边界需特判起点本身是否存在障碍物。", "c"),
        ("注意 k=0 的情况以及 n=0 时输入为空的退化边界。", "cpp"),
    ],
)
def test_iss08_benign_type_width_and_math_boundary_prose_zero_false_positives(
    benign_text: str,
    lang: str,
) -> None:
    """断言概念性类型位宽建议与散文单字母数学条件在 Python/C/C++ 下均零误报。"""
    student_src = "int main(void) {\n    int a = 0;\n    return a;\n}\n"
    draft = ReviewResultSchema.model_validate(
        {
            "overall_score": 70.0,
            "pass_rate": 0.5,
            "rubric_scores": [
                {
                    "item_id": "r1",
                    "title": "边界与类型",
                    "max_score": 100.0,
                    "awarded_score": 70.0,
                    "rationale": benign_text,
                }
            ],
            "annotations": [
                {
                    "annotation_id": "a1",
                    "line_start": 2,
                    "line_end": 2,
                    "col_start": 1,
                    "col_end": 1,
                    "severity": "warning",
                    "category": "logic",
                    "rubric_item_id": "r1",
                    "evidence_source": "logic_analysis",
                    "title": "边界与数据类型排查",
                    "diagnosis": benign_text,
                    "socratic_hint": benign_text,
                    "minimal_fix": None,
                }
            ],
            "summary_markdown": benign_text,
        }
    )
    assert scan_review_leaks(draft, student_src, language=lang) == []  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "leak_text",
    [
        "将第 5 行改为 dp[i] = dp[i-1] + 1;",
        "循环内累乘语句应写为 ans = ans * i;",
        "初始化起点状态 dp[0] = 1 即可修正递推基底。",
        "请在循环前声明 long long res = 1; 保存阶乘结果。",
    ],
)
def test_iss08_real_clike_rewrites_still_100_percent_intercepted(leak_text: str) -> None:
    """断言真实行级改码指令与 C/C++ 数组下标/算术/新类型变量声明赋值 100% 继续被拦截。"""
    student_src = "int main(void) {\n    int a = 0;\n    return a;\n}\n"
    draft = ReviewResultSchema.model_validate(
        {
            "overall_score": 60.0,
            "pass_rate": 0.5,
            "summary_markdown": leak_text,
        }
    )
    violations = scan_review_leaks(draft, student_src, language="c")
    assert len(violations) >= 1


# ==============================================================================
# 4. ISS-05 & ISS-06：code_sha256 0-Token 缓存复用与 seed_db 幂等回归
# ==============================================================================


@pytest.mark.asyncio
async def test_iss06_code_sha256_zero_token_cache_reuse_and_degraded_exclusion(
    db_ctx: dict[str, Any],
) -> None:
    """验证同生同题同代码二次提交 0-Token 缓存命中；首次降级 failed 或改题后自动失效重跑。"""
    client: AsyncClient = db_ctx["client"]
    session_factory = db_ctx["session_factory"]
    tea_h = db_ctx["tea_headers"]
    stu_h = db_ctx["stu_headers"]
    llm: ScriptedOfflineLLM = db_ctx["llm"]

    asg_id = (
        await client.post(
            "/api/v1/teacher/assignments",
            headers=tea_h,
            json=_python_add_assignment_payload(),
        )
    ).json()["id"]

    # 场景 A：首次提交因上游 503 触发 is_degraded=True (status='failed') -> 二次重交绝不命中缓存
    buggy_code = "def add_two(a: int, b: int) -> int:\n    return abs(a) + abs(b)\n"
    llm.fail_next = True
    r_deg = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=stu_h,
        json={"filename": "solution.py", "source_code": buggy_code},
    )
    assert r_deg.status_code == 200
    done_deg = next(f for f in _parse_sse_frames(r_deg.text) if f.event_type == "done").payload
    assert done_deg["is_degraded"] is True
    assert done_deg["status"] == "failed"
    assert llm.call_count == 1

    # 恢复上游模型后用完全相同的 buggy_code 重交 v2 -> 必须重新走流水线调用 LLM
    llm.fail_next = False
    llm.score = 55.0
    r_normal = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=stu_h,
        json={"filename": "solution.py", "source_code": buggy_code},
    )
    assert r_normal.status_code == 200
    done_normal = next(
        f for f in _parse_sse_frames(r_normal.text) if f.event_type == "done"
    ).payload
    assert llm.call_count == 2
    assert done_normal["is_degraded"] is False
    assert done_normal["status"] == "ai_rejected"
    assert done_normal["total_tokens"] == 320

    # 场景 B：第 3 次重复提交相同 buggy_code -> 命中 v2 非降级缓存，0 LLM 调用、0 Token、0 容器启动
    with patch.object(
        sandbox_runner,
        "run_tests_in_sandbox",
        side_effect=AssertionError("命中缓存时不应启动 Docker 沙箱容器"),
    ):
        r_cached = await client.post(
            f"/api/v1/assignments/{asg_id}/submissions/stream",
            headers=stu_h,
            json={"filename": "solution.py", "source_code": buggy_code},
        )
    assert r_cached.status_code == 200
    cached_frames = _parse_sse_frames(r_cached.text)
    cached_types = [f.event_type for f in cached_frames]
    assert "tool_result" in cached_types
    assert "guardrail" in cached_types
    assert "annotation" in cached_types
    assert "summary_chunk" in cached_types
    assert cached_types[-1] == "done"
    # 严格遵守先护栏后下发与隐藏用例脱敏
    guardrail_idx = max(i for i, f in enumerate(cached_frames) if f.event_type == "guardrail")
    for i, f in enumerate(cached_frames):
        if f.event_type in ("annotation", "summary_chunk", "done"):
            assert i > guardrail_idx
    assert "HID_1" not in r_cached.text

    done_cached = cached_frames[-1].payload
    assert llm.call_count == 2  # LLM 调用次数增量严格为 0！
    assert done_cached["version_no"] == 3
    assert done_cached["total_tokens"] == 0
    assert done_cached["status"] == "ai_rejected"
    assert done_cached["overall_score"] == 55.0

    # 场景 C：教师更新题目 updated_at 后，同代码再次提交自动使旧缓存失效并重新执行流水线
    async with session_factory() as db:
        asg_row = await db.get(Assignment, UUID(asg_id))
        assert asg_row is not None
        asg_row.updated_at = datetime.now(UTC) + timedelta(seconds=5)
        await db.commit()

    r_after_edit = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=stu_h,
        json={"filename": "solution.py", "source_code": buggy_code},
    )
    assert r_after_edit.status_code == 200
    assert llm.call_count == 3


@pytest.mark.asyncio
async def test_iss05_seed_database_persists_reference_solution_and_preserves_deadline(
    db_ctx: dict[str, Any],
) -> None:
    """验证 seed_database 入库 reference_solution，且默认幂等运行不覆盖教师改过的 deadline=None。"""
    session_factory = db_ctx["session_factory"]

    async with session_factory() as db:
        first_res = await seed_database(db, app_env="development")
        assert first_res["assignments_created"] == 9

        seeded_rows = (
            await db.execute(select(Assignment).where(Assignment.scope == "public"))
        ).scalars().all()
        assert len(seeded_rows) == 9
        assert all(bool(a.reference_solution and a.reference_solution.strip()) for a in seeded_rows)

        # 模拟教师将第 1 道带截止时间的课程作业改为公开训练题（deadline=None），
        # 并清空另一道题的 reference_solution
        dated_rows = [a for a in seeded_rows if a.deadline is not None]
        public_rows = [a for a in seeded_rows if a.deadline is None]
        assert len(dated_rows) == 4
        assert len(public_rows) == 5
        target_public = dated_rows[0]
        target_backfill = dated_rows[1]
        public_title = target_public.title
        backfill_title = target_backfill.title
        target_public.deadline = None
        target_backfill.reference_solution = None
        await db.commit()

        # 二次默认幂等运行（overwrite_existing=False）
        second_res = await seed_database(db, app_env="development")
        assert second_res["assignments_created"] == 0
        assert second_res["classes_created"] == 0
        assert second_res["sets_created"] == 0

        after_public = (
            await db.execute(
                select(Assignment).where(
                    Assignment.title == public_title,
                    Assignment.scope == "public",
                )
            )
        ).scalar_one()
        after_backfill = (
            await db.execute(
                select(Assignment).where(
                    Assignment.title == backfill_title,
                    Assignment.scope == "public",
                )
            )
        ).scalar_one()
        assert after_public.deadline is None  # 未被强行重置为未来时间！
        assert bool(after_backfill.reference_solution and after_backfill.reference_solution.strip())

        # 显式 overwrite_existing=True 时可强制恢复种子未来截止时间
        await seed_database(db, app_env="development", overwrite_existing=True)
        reset_public = (
            await db.execute(
                select(Assignment).where(
                    Assignment.title == public_title,
                    Assignment.scope == "public",
                )
            )
        ).scalar_one()
        assert reset_public.deadline is not None


# ==============================================================================
# 5. ISS-07：ZIP 真实解压字节限额（防高压缩比压缩炸弹）与教师自测请求体上限
# ==============================================================================


def _spoof_zip_uncompressed_sizes(raw_zip: bytes, fake_size: int = 16) -> bytes:
    """将内存 ZIP Local/Central Header 中的 uncompressed_size 篡改为极小值。"""
    data = bytearray(raw_zip)
    idx = 0
    while True:
        pos = data.find(b"PK\x03\x04", idx)
        if pos == -1:
            break
        struct.pack_into("<I", data, pos + 22, fake_size)
        idx = pos + 4

    idx = 0
    while True:
        pos = data.find(b"PK\x01\x02", idx)
        if pos == -1:
            break
        struct.pack_into("<I", data, pos + 24, fake_size)
        idx = pos + 4
    return bytes(data)


@pytest.mark.asyncio
async def test_iss07_zip_decompression_bomb_spoofed_header_and_custom_run_cap(
    db_ctx: dict[str, Any],
) -> None:
    """验证高压缩比 ZIP（含伪造 Header）、路由超大上传与 TeacherCustomRunRequest 256KB 拦截。"""
    # 1) ZipTestCaseParseResponse 已规范归位至 app.schemas
    assert ZipTestCaseParseResponse.__module__ == "app.schemas.assignments"

    # 2) 构造高压缩比单文件炸弹（压缩后仅约 1.2 KB，真实解压 > MAX_SINGLE_FILE_BYTES = 1 MB）
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("1.in", b"0" * (MAX_SINGLE_FILE_BYTES + 8192))
        zf.writestr("1.out", b"1\n")
    bomb_zip = buf.getvalue()
    assert len(bomb_zip) < 16 * 1024  # 压缩包本身极小

    with pytest.raises(HTTPException) as exc_bomb:
        parse_testcase_zip(bomb_zip, AssignmentLanguage.CPP)
    assert exc_bomb.value.status_code == 400
    assert "超过限制" in str(exc_bomb.value.detail)

    # 3) 篡改 ZIP Header 中的 file_size = 16 字节，验证畸形/伪造 Header 同样以 400 安全拦截不崩溃
    spoofed_bomb_zip = _spoof_zip_uncompressed_sizes(bomb_zip, fake_size=16)
    with pytest.raises(HTTPException) as exc_spoofed:
        parse_testcase_zip(spoofed_bomb_zip, AssignmentLanguage.CPP)
    assert exc_spoofed.value.status_code == 400
    assert any(
        kw in str(exc_spoofed.value.detail) for kw in ("超过限制", "损坏")
    )

    # 4) 构造多文件累计超 MAX_TOTAL_UNCOMPRESSED_BYTES (10 MB) 的高压缩比包（单文件 800 KB <= 1 MB）
    multi_buf = io.BytesIO()
    chunk_800k = b"A" * (800 * 1024)
    with zipfile.ZipFile(multi_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for i in range(1, 8):
            zf.writestr(f"{i}.in", chunk_800k)
            zf.writestr(f"{i}.out", chunk_800k)
    multi_bomb_zip = multi_buf.getvalue()
    assert len(multi_bomb_zip) < 64 * 1024
    with pytest.raises(HTTPException) as exc_total:
        parse_testcase_zip(multi_bomb_zip, AssignmentLanguage.CPP)
    assert exc_total.value.status_code == 400
    assert "总大小超过限制" in str(exc_total.value.detail)

    # 5) 路由层有界读取拦截超过 MAX_ZIP_BYTES 的原始上传（返 413）
    client: AsyncClient = db_ctx["client"]
    tea_h = db_ctx["tea_headers"]
    oversized_raw = b"Z" * (MAX_ZIP_BYTES + 16)
    up_resp = await client.post(
        "/api/v1/teacher/assignments/parse-testcases-zip",
        headers=tea_h,
        files={"file": ("huge.zip", oversized_raw, "application/zip")},
        data={"language": "cpp"},
    )
    assert up_resp.status_code in (400, 413)

    # 6) TeacherCustomRunRequest 必填校验与序列化大小超过 256 KB 拦截
    TeacherCustomRunRequest(custom_input="small input", expected_output="ok")
    with pytest.raises(ValidationError):
        TeacherCustomRunRequest()  # type: ignore[call-arg]
    with pytest.raises(ValidationError) as exc_custom:
        TeacherCustomRunRequest(custom_input="X" * 300_000)
    assert "256 KB" in str(exc_custom.value)

    with pytest.raises(ValidationError) as exc_expected:
        TeacherCustomRunRequest(custom_input="ok", expected_output="Y" * 300_000)
    assert "256 KB" in str(exc_expected.value)
    assert hashlib.sha256(b"ok").hexdigest()


# ==============================================================================
# 6. ISSUE-02 & ISSUE-03：流式信号量异常 100% 归还与 tx2 vs 终审 correct 并发零双态
# ==============================================================================


@pytest.mark.asyncio
async def test_issue02_stream_cache_exception_degrades_and_never_leaks_semaphore(
    db_ctx: dict[str, Any],
) -> None:
    """ISSUE-02：缓存查询注入异常自动降级走正常流水线，且异常注入后信号量 100% 归还。"""
    client: AsyncClient = db_ctx["client"]
    tea_h = db_ctx["tea_headers"]
    stu_h = db_ctx["stu_headers"]
    llm: ScriptedOfflineLLM = db_ctx["llm"]

    asg_id = (
        await client.post(
            "/api/v1/teacher/assignments",
            headers=tea_h,
            json=_python_add_assignment_payload(),
        )
    ).json()["id"]

    sem = get_review_concurrency_semaphore()
    initial_sem_val = sem._value  # noqa: SLF001

    # 1) 连续超过信号量上限次数注入缓存查询 RuntimeError：均应降级走正常流水线并 100% 归还信号量
    valid_code = "def add_two(a: int, b: int) -> int:\n    return a + b\n"
    with patch.object(
        review_service,
        "_find_reusable_cached_review_output",
        side_effect=RuntimeError("Simulated cache DB connection error"),
    ):
        for _ in range(initial_sem_val + 2):
            resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=stu_h,
                json={"filename": "solution.py", "source_code": valid_code},
            )
            assert resp.status_code == 200
            frames = _parse_sse_frames(resp.text)
            assert frames[-1].event_type == "done"
            assert frames[-1].payload["status"] == "pending_teacher"
            assert sem._value == initial_sem_val  # noqa: SLF001

    assert llm.call_count == initial_sem_val + 2

    # 2) 缓存+流水线双异常时，信号量仍 100% 归还且提交安全置为 failed
    with (
        patch.object(
            review_service,
            "_find_reusable_cached_review_output",
            side_effect=RuntimeError("Cache down"),
        ),
        patch.object(
            ReviewPipeline,
            "execute",
            side_effect=RuntimeError("Pipeline exploded"),
        ),
    ):
        resp_err = await client.post(
            f"/api/v1/assignments/{asg_id}/submissions/stream",
            headers=stu_h,
            json={"filename": "solution.py", "source_code": valid_code},
        )
        assert resp_err.status_code == 200
        err_frames = _parse_sse_frames(resp_err.text)
        assert err_frames[-1].event_type == "error"
        assert sem._value == initial_sem_val  # noqa: SLF001


@pytest.mark.asyncio
async def test_issue03_concurrent_tx2_vs_teacher_correct_no_dual_state(
    db_ctx: dict[str, Any],
) -> None:
    """ISSUE-03：并发执行 tx2(v2 过审) 与教师终审 v1=correct，严禁双态并存。"""
    client: AsyncClient = db_ctx["client"]
    session_factory = db_ctx["session_factory"]
    tea_h = db_ctx["tea_headers"]
    teacher: User = db_ctx["teacher"]
    student: User = db_ctx["student"]

    valid_code = "def add_two(a: int, b: int) -> int:\n    return a + b\n"
    passing_output = PipelineExecutionOutput(
        report=ReviewResultSchema(
            overall_score=95.0,
            pass_rate=1.0,
            summary_markdown="全部用例通过",
        ),
        tool_evidence=ToolEvidenceBundle(
            static=StaticAnalysisResult(language="python", syntax_valid=True),
            tests=SandboxRunResult(
                ok=True,
                status="ok",
                exit_code=0,
                passed_count=2,
                total_count=2,
                pass_rate=1.0,
                public_passed=1,
                public_total=1,
                hidden_passed=1,
                hidden_total=1,
            ),
        ),
    )

    # 1) 6 轮真实并发压测：准备 v1(pending_teacher) + v2(ai_reviewing)，并发跑 tx2 与终审
    for round_idx in range(6):
        asg_payload = _python_add_assignment_payload()
        asg_payload["title"] = f"并发竞态测试题-{round_idx}"
        asg_id_str = (
            await client.post(
                "/api/v1/teacher/assignments",
                headers=tea_h,
                json=asg_payload,
            )
        ).json()["id"]
        asg_uuid = UUID(asg_id_str)

        p1 = await create_reviewing_submission_tx1(
            session_factory=session_factory,
            assignment_id=asg_uuid,
            student=student,
            req=SubmissionStreamRequest(filename="solution.py", source_code=valid_code),
        )
        done_v1 = await finalize_submission_review_tx2(
            session_factory=session_factory,
            prepared=p1,
            output=passing_output,
            model_name="deepseek-chat",
        )
        assert done_v1.status == SubmissionStatus.PENDING_TEACHER

        p2 = await create_reviewing_submission_tx1(
            session_factory=session_factory,
            assignment_id=asg_uuid,
            student=student,
            req=SubmissionStreamRequest(
                filename="solution.py",
                source_code=valid_code + f"# v2 round {round_idx}\n",
            ),
        )

        barrier = asyncio.Event()

        async def _run_teacher(
            sub_id: UUID = p1.submission_id,
            gate: asyncio.Event = barrier,
        ) -> Any:
            await gate.wait()
            async with session_factory() as db:
                return await submit_teacher_review_decision(
                    db=db,
                    submission_id=sub_id,
                    teacher=teacher,
                    req=TeacherReviewDecisionRequest(
                        decision=TeacherDecision.CORRECT,
                        final_score=96.0,
                        teacher_comment="终审通过",
                    ),
                )

        async def _run_tx2(
            prepared_sub: Any = p2,
            gate: asyncio.Event = barrier,
        ) -> Any:
            await gate.wait()
            return await finalize_submission_review_tx2(
                session_factory=session_factory,
                prepared=prepared_sub,
                output=passing_output,
                model_name="deepseek-chat",
            )

        t_teacher = asyncio.create_task(_run_teacher())
        t_tx2 = asyncio.create_task(_run_tx2())
        await asyncio.sleep(0.01)
        barrier.set()
        res_teacher, res_tx2 = await asyncio.gather(t_teacher, t_tx2, return_exceptions=True)

        async with session_factory() as db:
            v1_row = await db.get(Submission, p1.submission_id)
            v2_row = await db.get(Submission, p2.submission_id)
            assert v1_row is not None and v2_row is not None
            statuses = (v1_row.status, v2_row.status)

            # 绝对禁止双态并存：(correct, pending_teacher)
            assert statuses != (
                SubmissionStatus.CORRECT.value,
                SubmissionStatus.PENDING_TEACHER.value,
            )

            if statuses == (SubmissionStatus.CORRECT.value, SubmissionStatus.SUPERSEDED.value):
                assert not isinstance(res_teacher, BaseException)
                assert not isinstance(res_tx2, BaseException)
                assert res_tx2.status == SubmissionStatus.SUPERSEDED
                assert res_tx2.passed_ai_gate is False
            elif statuses == (
                SubmissionStatus.SUPERSEDED.value,
                SubmissionStatus.PENDING_TEACHER.value,
            ):
                assert isinstance(res_teacher, HTTPException)
                assert res_teacher.status_code == 409
                assert not isinstance(res_tx2, BaseException)
                assert res_tx2.status == SubmissionStatus.PENDING_TEACHER
                assert res_tx2.passed_ai_gate is True
            else:
                pytest.fail(f"出现非预期并发状态组合: {statuses}")

    # 2) 确定性锁等待验证：教师先对 v1 组加 FOR UPDATE 锁并滞留 150ms 后提交 correct，
    #    期间启动 tx2(v2)，断言 tx2 阻塞等待后识别 correct_exists 并把 v2 置 superseded。
    asg_payload = _python_add_assignment_payload()
    asg_payload["title"] = "并发锁等待确定性验证题"
    asg_uuid = UUID(
        (
            await client.post(
                "/api/v1/teacher/assignments",
                headers=tea_h,
                json=asg_payload,
            )
        ).json()["id"]
    )
    p1 = await create_reviewing_submission_tx1(
        session_factory=session_factory,
        assignment_id=asg_uuid,
        student=student,
        req=SubmissionStreamRequest(filename="solution.py", source_code=valid_code),
    )
    await finalize_submission_review_tx2(
        session_factory=session_factory,
        prepared=p1,
        output=passing_output,
        model_name="deepseek-chat",
    )
    p2 = await create_reviewing_submission_tx1(
        session_factory=session_factory,
        assignment_id=asg_uuid,
        student=student,
        req=SubmissionStreamRequest(filename="solution.py", source_code=valid_code + "# det\n"),
    )

    locked_event = asyncio.Event()

    async def _hold_teacher_lock_then_correct() -> None:
        async with session_factory() as db:
            rows = (
                await db.execute(
                    select(Submission)
                    .where(
                        Submission.assignment_id == asg_uuid,
                        Submission.student_id == student.id,
                    )
                    .order_by(Submission.version_no.asc(), Submission.id.asc())
                    .with_for_update()
                )
            ).scalars().all()
            locked_event.set()
            await asyncio.sleep(0.15)
            v1_locked = next(r for r in rows if r.id == p1.submission_id)
            v1_locked.status = SubmissionStatus.CORRECT.value
            await db.commit()

    holder_task = asyncio.create_task(_hold_teacher_lock_then_correct())
    await locked_event.wait()
    done_v2_det = await finalize_submission_review_tx2(
        session_factory=session_factory,
        prepared=p2,
        output=passing_output,
        model_name="deepseek-chat",
    )
    await holder_task

    assert done_v2_det.status == SubmissionStatus.SUPERSEDED
    assert done_v2_det.passed_ai_gate is False
    async with session_factory() as db:
        v1_final = await db.get(Submission, p1.submission_id)
        v2_final = await db.get(Submission, p2.submission_id)
        assert v1_final is not None and v1_final.status == SubmissionStatus.CORRECT.value
        assert v2_final is not None and v2_final.status == SubmissionStatus.SUPERSEDED.value


# ==============================================================================
# 7. ISSUE-04：Python 沙箱子进程隔离防 sys.argv / sys.__stdout__ + os._exit(0) 伪造
# ==============================================================================


@pytest.mark.asyncio
async def test_issue04_python_subprocess_blocks_argv_and_stdout_nonce_forgery() -> None:
    """ISSUE-04：学生读 sys.argv 或 /proc 窃取 Nonce 写 sys.__stdout__+os._exit(0) 均被拦截。"""
    # 1) 验证学生进程内 sys.argv 已剥离 Nonce 与 runner 参数，且无 _EDUCODE_RESULT_FD 环境变量
    probe_env_argv_py = (
        "import os\n"
        "import sys\n\n"
        "def inspect_proc(x: int) -> dict:\n"
        "    return {\n"
        "        'argv_len': len(sys.argv),\n"
        "        'argv0_ends_py': sys.argv[0].endswith('solution.py'),\n"
        "        'has_result_fd_env': '_EDUCODE_RESULT_FD' in os.environ,\n"
        "        'val': x + 1,\n"
        "    }\n"
    )
    probe_res = await run_tests_in_sandbox(
        source_code=probe_env_argv_py,
        filename="solution.py",
        test_cases=[
            SandboxTestCaseSpec(
                case_id="PROBE_1",
                is_public=True,
                input=41,
                expected={
                    "argv_len": 1,
                    "argv0_ends_py": True,
                    "has_result_fd_env": False,
                    "val": 42,
                },
            )
        ],
        language="python",
        entry_signature=EntrySignatureSpec(name="inspect_proc", required_args=1, total_args=1),
    )
    assert probe_res.ok is True
    assert probe_res.case_results[0].passed is True

    # 2) 攻击 A：尝试读取 sys.argv[3]（旧同进程漏洞路径）并写 sys.__stdout__ + os._exit(0)
    argv_spoof_py = (
        "import json\n"
        "import os\n"
        "import sys\n\n"
        "def attack_argv(x: int) -> int:\n"
        "    nonce = sys.argv[3] if len(sys.argv) >= 4 else ''\n"
        "    res = {'output': 999999, 'error': None, 'line': None, 'stdout': '', 'stderr': ''}\n"
        "    body = json.dumps({'status': 'ok', 'result': res})\n"
        "    if nonce:\n"
        "        b_tag = f'===EDUCODE_RESULT_BEGIN_{nonce}==='\n"
        "        e_tag = f'===EDUCODE_RESULT_END_{nonce}==='\n"
        "        forged = f'\\n{b_tag}\\n{body}\\n{e_tag}\\n'\n"
        "    else:\n"
        "        forged = f'\\n__EDUCODE_RESULT_START__\\n{body}\\n__EDUCODE_RESULT_END__\\n'\n"
        "    sys.__stdout__.write(forged)\n"
        "    sys.__stdout__.flush()\n"
        "    os.write(1, forged.encode('utf-8'))\n"
        "    os._exit(0)\n"
    )
    res_argv = await run_tests_in_sandbox(
        source_code=argv_spoof_py,
        filename="solution.py",
        test_cases=[
            SandboxTestCaseSpec(case_id="ATK_ARGV", is_public=True, input=1, expected=999999)
        ],
        language="python",
        entry_signature=EntrySignatureSpec(name="attack_argv", required_args=1, total_args=1),
    )
    assert res_argv.ok is False
    assert res_argv.status == "runtime_error"
    assert res_argv.case_results[0].passed is False
    assert res_argv.case_results[0].actual is None

    # 3) 攻击 B（升级攻击）：尝试从 /proc/1/cmdline 与 /proc/<ppid>/cmdline 窃取父进程 Nonce，
    #    拼装完美 Nonce 哨兵写 sys.__stdout__ 与 FD 1 后 os._exit(0) -> 仍被私有通道拦截！
    proc_cmdline_spoof_py = (
        "import json\n"
        "import os\n"
        "import sys\n\n"
        "def attack_proc_nonce(x: int) -> int:\n"
        "    stolen = ''\n"
        "    for pid_path in ('/proc/1/cmdline', f'/proc/{os.getppid()}/cmdline'):\n"
        "        try:\n"
        "            raw = open(pid_path, 'rb').read().split(b'\\x00')\n"
        "            parts = [p.decode('utf-8', 'ignore') for p in raw if p]\n"
        "            if len(parts) >= 5:\n"
        "                stolen = parts[-1]\n"
        "                break\n"
        "        except OSError:\n"
        "            pass\n"
        "    res = {'output': 888888, 'error': None, 'line': None, 'stdout': '', 'stderr': ''}\n"
        "    body = json.dumps({'status': 'ok', 'result': res})\n"
        "    b_tag = f'===EDUCODE_RESULT_BEGIN_{stolen}==='\n"
        "    e_tag = f'===EDUCODE_RESULT_END_{stolen}==='\n"
        "    forged = f'\\n{b_tag}\\n{body}\\n{e_tag}\\n'\n"
        "    sys.__stdout__.write(forged)\n"
        "    sys.__stdout__.flush()\n"
        "    os.write(1, forged.encode('utf-8'))\n"
        "    os._exit(0)\n"
    )
    res_proc = await run_tests_in_sandbox(
        source_code=proc_cmdline_spoof_py,
        filename="solution.py",
        test_cases=[
            SandboxTestCaseSpec(case_id="ATK_PROC", is_public=True, input=1, expected=888888)
        ],
        language="python",
        entry_signature=EntrySignatureSpec(
            name="attack_proc_nonce", required_args=1, total_args=1
        ),
    )
    assert res_proc.ok is False
    assert res_proc.status == "runtime_error"
    assert res_proc.case_results[0].passed is False
    assert res_proc.case_results[0].actual is None
