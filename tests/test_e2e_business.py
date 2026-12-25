"""Wave 3 师生双端全链路闭环回归与 POST-SSE 协议安全契约终验测试（FN-01 ~ FN-08 + Live DeepSeek）。

测试隔离铁律：
- 严格仅连接独立测试数据库 `educode_test_db`，绝不污染开发库 `educode_db`。
- 离线确定性套件（`-m "not live_llm"`）串联真实 PostgreSQL 16 + 真实加固沙箱容器
  `educode-sandbox:alpine` + 真实 L1/L2 护栏，完整演练“教师登录发题/改题 -> 学生鉴权与隐藏用例剥离
  (FN-01) -> 0 LLM 公开试运行 (FN-02) -> 语法/签名 0 Token 短路 (FN-03) -> 低分拦截与达标入队
  (FN-04) -> 教师未审重交覆盖 superseded (FN-05) -> 退回重交与终审 correct 锁定 409 (FN-06) ->
  去重通过人数与脱敏 Top 10 三级排序榜单 (FN-07) -> C++ 编译短路、正常跑测与单题学情统计 Top 3
  失败用例/筛选搜索 (FN-08)”全生命周期，以及前端 `sseClient.ts` 行协议跨字节分块解码与
  “先护栏后下发”红线。
- `@pytest.mark.live_llm` 套件零 Mock 直连 `.env` 真实 DeepSeek API + `educode-sandbox:alpine` +
  `educode_test_db`，验证双端真实建题、流式 AI 过审、教师核验 `correct`、排行榜与学情统计闭环。
"""

from __future__ import annotations

import asyncio
import codecs
import json
import re
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import BACKEND_DIR, settings
from app.core.database import get_db_session
from app.core.security import hash_password
from app.main import create_app
from app.models import Submission, TeacherReview, User
from app.schemas.enums import UserRole
from app.schemas.submissions import SSEEventFrame
from app.services import review_service
from app.services.review_service import get_db_session_factory, get_review_pipeline
from review_engine.llm_client import AsyncLLMClient
from review_engine.pipeline import ReviewPipeline
from review_engine.schemas import StageEventType

TEST_DB_NAME = "educode_test_db"
pytestmark = pytest.mark.asyncio

VALID_SSE_EVENT_TYPES: frozenset[StageEventType] = frozenset(
    {
        "stage_progress",
        "tool_result",
        "guardrail",
        "annotation",
        "summary_chunk",
        "done",
        "error",
    }
)


def _build_test_db_url(base_url: str, db_name: str = TEST_DB_NAME) -> str:
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


TEST_DATABASE_URL = _build_test_db_url(settings.DATABASE_URL, TEST_DB_NAME)
_MIGRATION_READY = False


async def _ensure_test_database_exists() -> None:
    """确保独立测试库 educode_test_db 存在（绝不触碰开发库 educode_db 业务数据）。"""
    assert TEST_DB_NAME != settings.POSTGRES_DB, "严禁将测试库指向开发库 educode_db"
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
        raise RuntimeError("无法连接 PostgreSQL 16 实例以初始化独立测试库 educode_test_db")

    try:
        exists = await admin_conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            TEST_DB_NAME,
        )
        if not exists:
            await admin_conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin_conn.close()


def _run_alembic_reset_and_upgrade(db_url: str) -> None:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def _prepare_migrated_test_db() -> None:
    global _MIGRATION_READY
    if not _MIGRATION_READY:
        await _ensure_test_database_exists()
        await asyncio.to_thread(_run_alembic_reset_and_upgrade, TEST_DATABASE_URL)
        _MIGRATION_READY = True


class ScriptableStubLLMClient(AsyncLLMClient):
    """离线测试可控大模型桩：支持设定目标分数，或注入自定义响应序列以触发 L1/L2 护栏分支。"""

    def __init__(
        self,
        *,
        target_score: float = 88.0,
        tokens_per_call: int = 290,
        delay_sec: float = 0.0,
        scripted_responses: list[Callable[[list[dict[str, str]]], str]] | None = None,
    ) -> None:
        self.api_key = "stub_e2e_offline_key"
        self.base_url = "https://stub.local"
        self.model = "deepseek-chat"
        self.timeout = 10.0
        self.max_retries = 1
        self._client = None
        self.target_score = float(target_score)
        self.tokens_per_call = int(tokens_per_call)
        self.delay_sec = float(delay_sec)
        self.scripted_responses = list(scripted_responses or [])
        self.call_count = 0

    def build_valid_json(
        self,
        messages: list[dict[str, str]],
        *,
        score_override: float | None = None,
        socratic_hint_override: str | None = None,
        summary_override: str | None = None,
    ) -> str:
        user_text = messages[-1]["content"] if messages else ""
        pass_rate = 1.0
        pr_match = re.search(r'"pass_rate":\s*([0-9.]+)', user_text)
        if pr_match:
            pass_rate = float(pr_match.group(1))

        rubric_items: list[dict[str, Any]] = [
            {"item_id": "correctness", "title": "核心功能正确性", "max_score": 60.0},
            {"item_id": "boundary", "title": "边界条件健壮性", "max_score": 40.0},
        ]
        rubric_match = re.search(
            r"<RUBRIC_SPEC>\s*(\[[\s\S]*?\])\s*</RUBRIC_SPEC>",
            user_text,
        )
        if rubric_match:
            parsed_specs = json.loads(rubric_match.group(1))
            if isinstance(parsed_specs, list) and parsed_specs:
                rubric_items = parsed_specs

        total_max = sum(float(r["max_score"]) for r in rubric_items) or 100.0
        desired = self.target_score if score_override is None else float(score_override)
        clamped_target = min(total_max, max(0.0, round(desired, 1)))
        ratio = clamped_target / total_max

        scored_rubrics: list[dict[str, Any]] = []
        running_sum = 0.0
        for idx, r in enumerate(rubric_items):
            item_max = float(r["max_score"])
            if idx < len(rubric_items) - 1:
                awarded = round(min(item_max, item_max * ratio), 1)
                running_sum = round(running_sum + awarded, 1)
            else:
                awarded = round(min(item_max, max(0.0, clamped_target - running_sum)), 1)
            scored_rubrics.append(
                {
                    "item_id": r["item_id"],
                    "title": r["title"],
                    "max_score": item_max,
                    "awarded_score": awarded,
                    "rationale": "结合加固沙箱公开与隐藏测试点通过率及边界表现综合核定分值。",
                }
            )

        exact_overall = round(sum(x["awarded_score"] for x in scored_rubrics), 1)
        hint_text = socratic_hint_override or (
            "请尝试推演当输入退化为空序列、单元素或区间左右游标重合时，循环终止条件是否仍符合预期？"
        )
        summary_text = summary_override or (
            "### AI 综合评审总结\n\n"
            "已完成静态语法规范分析与加固沙箱多组边界测试取证。"
            "建议重点审视极端输入规模与临界索引收敛行为。"
        )
        payload = {
            "overall_score": exact_overall,
            "pass_rate": pass_rate,
            "rubric_scores": scored_rubrics,
            "annotations": [
                {
                    "annotation_id": "ann-1",
                    "line_start": 1,
                    "line_end": 1,
                    "col_start": 1,
                    "col_end": 1,
                    "severity": "info" if exact_overall >= 80.0 else "warning",
                    "category": "logic",
                    "rubric_item_id": scored_rubrics[0]["item_id"],
                    "evidence_source": "logic_analysis",
                    "title": "极端边界收敛条件审视",
                    "diagnosis": (
                        "在临界空输入或首尾端点重合场景下"
                        "需关注循环边界与状态返回值的一致性。"
                    ),
                    "socratic_hint": hint_text,
                    "minimal_fix": None,
                }
            ],
            "summary_markdown": summary_text,
        }
        return json.dumps(payload, ensure_ascii=False)

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
    ) -> tuple[str, int]:
        _ = temperature
        self.call_count += 1
        if self.delay_sec > 0:
            await asyncio.sleep(self.delay_sec)
        if self.scripted_responses:
            builder = self.scripted_responses.pop(0)
            return builder(messages), self.tokens_per_call
        return self.build_valid_json(messages), self.tokens_per_call


def _simulate_frontend_sse_client_bytes(
    raw_bytes: bytes,
    *,
    chunk_size: int = 7,
) -> tuple[list[SSEEventFrame], int]:
    """严格按 frontend/src/api/sseClient.ts 的流式解码与行协议模拟浏览器分块消费 POST-SSE。

    - 使用增量 UTF-8 解码器（等价于 `TextDecoder("utf-8")` + `{ stream: true }`），
      以极小 `chunk_size`（默认 7 字节）故意切碎 3 字节中文字符与 `\\r\\n` 边界；
    - 复刻 `carryTrailingCR`、`\\n\\n` 帧边界提取与 `:` 开头心跳注释忽略逻辑；
    - 校验绝不出现 `\\ufffd` 乱码替换符，且每帧严格符合 `SSEEventFrame` 契约。
    """
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    frame_buffer = ""
    carry_trailing_cr = False
    heartbeat_count = 0
    events: list[SSEEventFrame] = []

    def _parse_block(block: str) -> None:
        nonlocal heartbeat_count
        lines = block.split("\n")
        frame_id: str | None = None
        event_name: str | None = None
        data_lines: list[str] = []

        for line in lines:
            if not line or line.startswith(":"):
                if "keep-alive" in line:
                    heartbeat_count += 1
                continue
            colon_idx = line.find(":")
            if colon_idx == -1:
                field = line
                raw_val = ""
            else:
                field = line[:colon_idx]
                raw_val = line[colon_idx + 1 :]
                if raw_val.startswith(" "):
                    raw_val = raw_val[1:]

            if field == "id":
                frame_id = raw_val
            elif field == "event":
                event_name = raw_val.strip()
            elif field == "data":
                data_lines.append(raw_val)

        if not data_lines:
            return

        joined_data = "\n".join(data_lines)
        assert "\ufffd" not in joined_data, "跨 Chunk UTF-8 中文解码出现乱码替换符"
        parsed_obj = json.loads(joined_data)
        frame = SSEEventFrame.model_validate(parsed_obj)
        assert frame.event_type in VALID_SSE_EVENT_TYPES
        if event_name is not None:
            assert event_name == frame.event_type
        if frame_id is not None and frame.id is not None:
            assert frame_id == frame.id
        events.append(frame)

    def _append_text(chunk_text: str, is_final: bool) -> None:
        nonlocal frame_buffer, carry_trailing_cr
        text_val = chunk_text
        if carry_trailing_cr:
            text_val = f"\r{text_val}"
            carry_trailing_cr = False
        if not is_final and text_val.endswith("\r"):
            carry_trailing_cr = True
            text_val = text_val[:-1]
        frame_buffer += text_val.replace("\r\n", "\n").replace("\r", "\n")

    def _drain_frames(flush_remainder: bool) -> None:
        nonlocal frame_buffer
        boundary = frame_buffer.find("\n\n")
        while boundary != -1:
            raw_block = frame_buffer[:boundary]
            frame_buffer = frame_buffer[boundary + 2 :]
            _parse_block(raw_block)
            boundary = frame_buffer.find("\n\n")
        if flush_remainder and frame_buffer.strip():
            raw_block = frame_buffer
            frame_buffer = ""
            _parse_block(raw_block)

    step = max(1, chunk_size)
    for offset in range(0, len(raw_bytes), step):
        piece = raw_bytes[offset : offset + step]
        decoded_piece = decoder.decode(piece, final=False)
        _append_text(decoded_piece, is_final=False)
        _drain_frames(flush_remainder=False)

    tail = decoder.decode(b"", final=True)
    _append_text(tail, is_final=True)
    _drain_frames(flush_remainder=True)
    return events, heartbeat_count


def _assert_guardrail_before_content(frames: list[SSEEventFrame]) -> None:
    """断言“先护栏后下发”红线：凡经过大模型生成（存在 guardrail 帧），所有批注与总结帧必在其后。"""
    guardrail_indices = [i for i, f in enumerate(frames) if f.event_type == "guardrail"]
    assert guardrail_indices, "非短路大模型评审流必须包含至少 1 个 guardrail 审计事件帧"
    last_guardrail_idx = max(guardrail_indices)
    content_indices = [
        i
        for i, f in enumerate(frames)
        if f.event_type in ("annotation", "summary_chunk", "done")
    ]
    assert content_indices, "评审流必须包含总结与终态 done 事件帧"
    for idx in content_indices:
        assert idx > last_guardrail_idx, (
            f"违反先护栏后下发红线：事件 {frames[idx].event_type} (idx={idx}) "
            f"早于最后一次 guardrail 事件 (idx={last_guardrail_idx})"
        )


def _python_assignment_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "1. 有序数组二分查找定位",
        "description_md": (
            "实现函数 `binary_search(nums, target)`：在升序列表 `nums` 中定位 `target` 的下标，"
            "不存在时返回 `-1`。"
        ),
        "language": "python",
        "starter_code": "def binary_search(nums: list[int], target: int) -> int:\n    return -1\n",
        "entry_signature": {"name": "binary_search", "required_args": 2, "total_args": 2},
        "rubric_config": [
            {
                "item_id": "correctness",
                "title": "核心功能正确性",
                "max_score": 60.0,
                "criteria": "常规升序数组查找命中与未命中返回准确",
            },
            {
                "item_id": "boundary",
                "title": "边界条件健壮性",
                "max_score": 40.0,
                "criteria": "空列表、单元素及首尾极值边界不抛异常且结果准确",
            },
        ],
        "test_cases_config": [
            {
                "case_id": "PY_PUB_1",
                "name": "公开常规命中样例",
                "is_public": True,
                "input": [[1, 3, 5, 9], 5],
                "expected": 2,
                "description": "公开基础样例",
            },
            {
                "case_id": "PY_HID_EMPTY",
                "name": "隐藏空列表边界",
                "is_public": False,
                "input": [[], 739182],
                "expected": -1,
                "description": "隐藏空数组测试点",
            },
            {
                "case_id": "PY_HID_FIRST",
                "name": "隐藏首元素负值命中",
                "is_public": False,
                "input": [[-864209, 4, 12], -864209],
                "expected": 0,
                "description": "隐藏首元素边界测试点",
            },
        ],
        "ai_pass_threshold": 60.0,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "deadline": "2028-12-31T23:59:59Z",
        "is_published": True,
    }
    payload.update(overrides)
    return payload


def _cpp_assignment_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "2. 64位安全区间求和 (C++17 stdin/stdout)",
        "description_md": "从标准输入读取两个整数 `a` 与 `b`，向标准输出打印 `a + b` 的结果。",
        "language": "cpp",
        "starter_code": "#include <iostream>\nint main() {\n    return 0;\n}\n",
        "entry_signature": {},
        "rubric_config": [
            {
                "item_id": "io_correctness",
                "title": "标准输入输出准确性",
                "max_score": 60.0,
                "criteria": "能够从 stdin 正确读取并向 stdout 输出精确和值",
            },
            {
                "item_id": "overflow_guard",
                "title": "大整数与负数边界安全",
                "max_score": 40.0,
                "criteria": "64位大整数、零值与超大负数相加不溢出",
            },
        ],
        "test_cases_config": [
            {
                "case_id": "CPP_PUB_BASIC",
                "name": "公开小整数求和",
                "is_public": True,
                "input": "15 27\n",
                "expected": "42",
                "description": "基础公开样例",
            },
            {
                "case_id": "CPP_HID_1_OVERFLOW",
                "name": "隐藏64位正数溢出边界",
                "is_public": False,
                "input": "2000000000 2000000000\n",
                "expected": "4000000000",
                "description": "超过32位有符号上限",
            },
            {
                "case_id": "CPP_HID_2_NEG_LARGE",
                "name": "隐藏64位负数下溢边界",
                "is_public": False,
                "input": "-3000000000 -3000000000\n",
                "expected": "-6000000000",
                "description": "超过32位有符号下限",
            },
            {
                "case_id": "CPP_HID_3_EXTREME",
                "name": "隐藏十亿级非对称求和",
                "is_public": False,
                "input": "5000000000 123456789\n",
                "expected": "5123456789",
                "description": "64位宽整型输入读取",
            },
        ],
        "ai_pass_threshold": 60.0,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "deadline": "2028-12-31T23:59:59Z",
        "is_published": True,
    }
    payload.update(overrides)
    return payload


PYTHON_CORRECT_CODE = (
    "def binary_search(nums: list[int], target: int) -> int:\n"
    "    left, right = 0, len(nums) - 1\n"
    "    while left <= right:\n"
    "        mid = (left + right) // 2\n"
    "        if nums[mid] == target:\n"
    "            return mid\n"
    "        if nums[mid] < target:\n"
    "            left = mid + 1\n"
    "        else:\n"
    "            right = mid - 1\n"
    "    return -1\n"
)

# 公开用例 [1, 3, 5, 9] 查 5 通过，但空列表直接访问 nums[0] 触发 IndexError，且跳过下标 0
PYTHON_HIDDEN_BUGGY_CODE = (
    "def binary_search(nums: list[int], target: int) -> int:\n"
    "    first_val = nums[0]\n"
    "    _ = first_val\n"
    "    for idx in range(1, len(nums)):\n"
    "        if nums[idx] == target:\n"
    "            return idx\n"
    "    return -1\n"
)


@pytest_asyncio.fixture
async def db_engine() -> AsyncGenerator[AsyncEngine, None]:
    """每个测试独立连接 educode_test_db 并清空 5 张物理表。"""
    await _prepare_migrated_test_db()
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool, future=True)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE teacher_reviews, review_reports, submissions, "
                "assignments, users RESTART IDENTITY CASCADE"
            )
        )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
def stub_llm() -> ScriptableStubLLMClient:
    return ScriptableStubLLMClient(target_score=88.0)


@pytest_asyncio.fixture
async def e2e_client(
    session_factory: async_sessionmaker[AsyncSession],
    stub_llm: ScriptableStubLLMClient,
) -> AsyncGenerator[AsyncClient, None]:
    """绑定 educode_test_db 与可控离线 LLM 桩的双端联调测试客户端。"""
    test_app = create_app(enable_background_tasks=False)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db_session] = _override_get_db
    test_app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    test_app.dependency_overrides[get_review_pipeline] = lambda: ReviewPipeline(
        llm_client=stub_llm
    )

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    test_app.dependency_overrides.clear()


async def _seed_classroom_users(
    session_factory: async_sessionmaker[AsyncSession],
    student_specs: list[tuple[str, str, str]],
) -> tuple[User, list[User]]:
    """在 educode_test_db 中写入 1 名任课教师与多名班级学生账号。"""
    async with session_factory() as db:
        teacher = User(
            username="T2018042",
            display_name="戴伟敏",
            student_no=None,
            password_hash=hash_password("123456"),
            role=UserRole.TEACHER.value,
        )
        students = [
            User(
                username=uname,
                display_name=dname,
                student_no=sno,
                password_hash=hash_password("123456"),
                role=UserRole.STUDENT.value,
            )
            for uname, dname, sno in student_specs
        ]
        db.add(teacher)
        db.add_all(students)
        await db.commit()
        return teacher, students


async def _login_and_verify_me(
    client: AsyncClient,
    username: str,
    password: str = "123456",
    *,
    expected_role: str,
) -> dict[str, str]:
    """模拟前端 LoginView + authStore.restoreSession 调用接口 1 与接口 2（login / me）。"""
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login_resp.status_code == 200
    token_body = login_resp.json()
    assert token_body["token_type"] == "bearer"
    assert token_body["user"]["role"] == expected_role

    headers = {"Authorization": f"Bearer {token_body['access_token']}"}
    me_resp = await client.get("/api/v1/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == username
    assert me_resp.json()["role"] == expected_role
    return headers


# ==============================================================================
# 1. 完整教学协同生命周期大闭环（串联全部 15 个接口与表 5-1 FN-01 ~ FN-08）
# ==============================================================================


async def test_e2e_full_teaching_lifecycle_fn01_to_fn08_closed_loop(
    e2e_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    stub_llm: ScriptableStubLLMClient,
) -> None:
    """单测离线确定性大闭环：完整串联师生双端登录、发题改题、FN-01~FN-08 全状态流转与统计榜单。"""
    _, [stu_zheng, stu_li, stu_zhao, stu_zhang, stu_wang] = await _seed_classroom_users(
        session_factory,
        [
            ("2023300057", "郑俊杰", "2023300057"),
            ("2023300002", "李四", "2023300002"),
            ("2023300004", "赵六", "2023300004"),
            ("2023300001", "张三", "2023300001"),
            ("2023300003", "王五", "2023300003"),
        ],
    )

    # 错误密码登录 -> 401
    bad_login = await e2e_client.post(
        "/api/v1/auth/login",
        json={"username": "T2018042", "password": "wrong_password"},
    )
    assert bad_login.status_code == 401

    # 师生真实登录获取 JWT 请求头（接口 1 & 接口 2）
    tea_h = await _login_and_verify_me(e2e_client, "T2018042", expected_role="teacher")
    zheng_h = await _login_and_verify_me(e2e_client, stu_zheng.username, expected_role="student")
    li_h = await _login_and_verify_me(e2e_client, stu_li.username, expected_role="student")
    zhao_h = await _login_and_verify_me(e2e_client, stu_zhao.username, expected_role="student")
    zhang_h = await _login_and_verify_me(e2e_client, stu_zhang.username, expected_role="student")
    wang_h = await _login_and_verify_me(e2e_client, stu_wang.username, expected_role="student")

    # --------------------------------------------------------------------------
    # 阶段 A：教师新建 Python 草稿并编辑发布 + 新建 C++ 作业（接口 6 & 接口 7）
    # --------------------------------------------------------------------------
    py_draft_resp = await e2e_client.post(
        "/api/v1/teacher/assignments",
        headers=tea_h,
        json=_python_assignment_payload(is_published=False),
    )
    assert py_draft_resp.status_code == 201
    py_asg_id = py_draft_resp.json()["id"]

    # 未发布草稿对学生大厅隐藏且详情返 404，教师列表可见
    assert (await e2e_client.get("/api/v1/assignments", headers=zheng_h)).json() == []
    draft_resp = await e2e_client.get(f"/api/v1/assignments/{py_asg_id}", headers=zheng_h)
    assert draft_resp.status_code == 404
    assert len((await e2e_client.get("/api/v1/assignments", headers=tea_h)).json()) == 1

    # 教师通过 PUT 编辑配置并正式发布 Python 作业，同时新建发布 C++17 作业
    py_pub_resp = await e2e_client.put(
        f"/api/v1/teacher/assignments/{py_asg_id}",
        headers=tea_h,
        json=_python_assignment_payload(is_published=True),
    )
    assert py_pub_resp.status_code == 200
    assert py_pub_resp.json()["is_published"] is True

    cpp_create_resp = await e2e_client.post(
        "/api/v1/teacher/assignments",
        headers=tea_h,
        json=_cpp_assignment_payload(is_published=True),
    )
    assert cpp_create_resp.status_code == 201
    cpp_asg_id = cpp_create_resp.json()["id"]
    assert cpp_create_resp.json()["entry_signature"] == {}

    # --------------------------------------------------------------------------
    # 阶段 B（FN-01）：双角色越权 401/403 隔离与学生端隐藏用例/expected 彻底剥离
    # --------------------------------------------------------------------------
    assert (await e2e_client.get("/api/v1/assignments")).status_code == 401
    assert (
        await e2e_client.post(
            "/api/v1/teacher/assignments",
            headers=zheng_h,
            json=_python_assignment_payload(),
        )
    ).status_code == 403
    assert (
        await e2e_client.put(
            f"/api/v1/teacher/assignments/{py_asg_id}",
            headers=zheng_h,
            json=_python_assignment_payload(),
        )
    ).status_code == 403
    assert (
        await e2e_client.get(f"/api/v1/teacher/assignments/{py_asg_id}/stats", headers=zheng_h)
    ).status_code == 403
    assert (
        await e2e_client.get("/api/v1/teacher/reviews/queue", headers=zheng_h)
    ).status_code == 403

    # 教师越权调用学生试运行、流式提交与个人历史接口 -> 403
    assert (
        await e2e_client.post(
            f"/api/v1/assignments/{py_asg_id}/dry-run",
            headers=tea_h,
            json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
        )
    ).status_code == 403
    assert (
        await e2e_client.post(
            f"/api/v1/assignments/{py_asg_id}/submissions/stream",
            headers=tea_h,
            json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
        )
    ).status_code == 403
    assert (
        await e2e_client.get(f"/api/v1/assignments/{py_asg_id}/submissions/mine", headers=tea_h)
    ).status_code == 403

    # 学生拉取列表与详情（接口 3 & 接口 4）：验证隐藏用例输入/expected 彻底物理剔除
    stu_hall = (await e2e_client.get("/api/v1/assignments", headers=zheng_h)).json()
    assert len(stu_hall) == 2

    stu_py_detail_resp = await e2e_client.get(f"/api/v1/assignments/{py_asg_id}", headers=zheng_h)
    assert stu_py_detail_resp.status_code == 200
    stu_py_detail = stu_py_detail_resp.json()
    assert "test_cases_config" not in stu_py_detail
    assert len(stu_py_detail["public_test_cases"]) == 1
    assert stu_py_detail["hidden_case_count"] == 2
    assert "739182" not in stu_py_detail_resp.text
    assert "-864209" not in stu_py_detail_resp.text

    # 教师拉取同一接口可见全量公开+隐藏用例配置
    tea_py_detail = (await e2e_client.get(f"/api/v1/assignments/{py_asg_id}", headers=tea_h)).json()
    assert len(tea_py_detail["test_cases_config"]) == 3

    # --------------------------------------------------------------------------
    # 阶段 C（FN-02）：学生 dry-run 公开用例 0 LLM、不跑隐藏用例、不落库（接口 9）
    # --------------------------------------------------------------------------
    dry_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/dry-run",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": PYTHON_HIDDEN_BUGGY_CODE},
    )
    assert dry_resp.status_code == 200
    dry_body = dry_resp.json()
    assert dry_body["total_tokens"] == 0
    assert dry_body["short_circuited"] is False
    assert dry_body["signature_gated"] is False
    assert dry_body["sandbox_result"]["public_total"] == 1
    assert dry_body["sandbox_result"]["public_passed"] == 1
    assert dry_body["sandbox_result"]["hidden_total"] == 0
    assert len(dry_body["sandbox_result"]["case_results"]) == 1
    assert stub_llm.call_count == 0

    async with session_factory() as db:
        assert (await db.execute(select(func.count(Submission.id)))).scalar_one() == 0

    # --------------------------------------------------------------------------
    # 阶段 D（FN-03）：致命语法错与入口签名不符 0 Token 短路直返 ai_rejected
    # --------------------------------------------------------------------------
    # v1: Python SyntaxError
    v1_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={
            "filename": "solution.py",
            "source_code": "def binary_search(nums, target)\n    return -1\n",
        },
    )
    assert v1_resp.status_code == 200
    v1_frames, _ = _simulate_frontend_sse_client_bytes(v1_resp.content)
    v1_done = next(f for f in v1_frames if f.event_type == "done").payload
    assert v1_done["version_no"] == 1
    assert v1_done["status"] == "ai_rejected"
    assert v1_done["short_circuited"] is True
    assert v1_done["signature_gated"] is False
    assert v1_done["total_tokens"] == 0

    # v2: Python 入口签名不符
    v2_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={
            "filename": "solution.py",
            "source_code": "def locate_target(nums):\n    return -1\n",
        },
    )
    assert v2_resp.status_code == 200
    v2_frames, _ = _simulate_frontend_sse_client_bytes(v2_resp.content)
    v2_done = next(f for f in v2_frames if f.event_type == "done").payload
    assert v2_done["version_no"] == 2
    assert v2_done["status"] == "ai_rejected"
    assert v2_done["short_circuited"] is False
    assert v2_done["signature_gated"] is True
    assert v2_done["total_tokens"] == 0
    assert stub_llm.call_count == 0

    # --------------------------------------------------------------------------
    # 阶段 E（FN-04）：含隐藏缺陷（含隐藏用例运行异常）低分拦截 ai_rejected，
    # 修复后进 pending_teacher
    # --------------------------------------------------------------------------
    stub_llm.target_score = 46.0
    v3_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": PYTHON_HIDDEN_BUGGY_CODE},
    )
    assert v3_resp.status_code == 200
    assert "739182" not in v3_resp.text
    assert "-864209" not in v3_resp.text
    v3_frames, _ = _simulate_frontend_sse_client_bytes(v3_resp.content)
    _assert_guardrail_before_content(v3_frames)
    v3_done = next(f for f in v3_frames if f.event_type == "done").payload
    v3_id = v3_done["submission_id"]
    assert v3_done["version_no"] == 3
    assert v3_done["overall_score"] == 46.0
    assert v3_done["passed_ai_gate"] is False
    assert v3_done["status"] == "ai_rejected"

    # 验证报告详情（接口 13）跨学生越权 403，
    # 本人报告严格使用学生 DTO：零隐藏 case_id/name/逐条 passed/精确隐藏计数/全量通过率；
    # 教师查询同一接口仍保留完整核验明细
    assert (
        await e2e_client.get(f"/api/v1/submissions/{v3_id}/report", headers=li_h)
    ).status_code == 403
    v3_rep_resp = await e2e_client.get(f"/api/v1/submissions/{v3_id}/report", headers=zheng_h)
    assert v3_rep_resp.status_code == 200
    assert "739182" not in v3_rep_resp.text
    assert "-864209" not in v3_rep_resp.text
    assert "PY_HID_EMPTY" not in v3_rep_resp.text
    assert "PY_HID_FIRST" not in v3_rep_resp.text
    assert "隐藏空列表边界" not in v3_rep_resp.text
    assert "隐藏首元素负值命中" not in v3_rep_resp.text
    v3_rep_json = v3_rep_resp.json()
    assert v3_rep_json["viewer_role"] == "student"
    assert "test_pass_rate" not in v3_rep_json
    assert "hidden_passed_count" not in v3_rep_json
    assert "hidden_total_count" not in v3_rep_json
    assert v3_rep_json["hidden_test_status"] == "not_all_passed"
    v3_stu_tests = v3_rep_json["tool_evidence"]["tests"]
    assert "case_results" not in v3_stu_tests
    assert "hidden_passed" not in v3_stu_tests
    assert "hidden_total" not in v3_stu_tests
    assert "pass_rate" not in v3_stu_tests
    assert "passed_count" not in v3_stu_tests
    assert "total_count" not in v3_stu_tests
    assert [c["case_id"] for c in v3_stu_tests["public_case_results"]] == ["PY_PUB_1"]
    assert v3_stu_tests["public_case_results"][0]["passed"] is True

    # 教师视角查询同一报告：保留完整隐藏用例 case_id、逐条 passed 与精确计数
    v3_tea_rep_resp = await e2e_client.get(f"/api/v1/submissions/{v3_id}/report", headers=tea_h)
    assert v3_tea_rep_resp.status_code == 200
    v3_tea_rep = v3_tea_rep_resp.json()
    assert v3_tea_rep["viewer_role"] == "teacher"
    assert v3_tea_rep["hidden_passed_count"] == 0
    assert v3_tea_rep["hidden_total_count"] == 2
    assert v3_tea_rep["test_pass_rate"] == pytest.approx(0.333, abs=1e-2)
    tea_case_map = {
        cr["case_id"]: cr for cr in v3_tea_rep["tool_evidence"]["tests"]["case_results"]
    }
    assert set(tea_case_map.keys()) == {"PY_PUB_1", "PY_HID_EMPTY", "PY_HID_FIRST"}
    assert tea_case_map["PY_PUB_1"]["passed"] is True
    assert tea_case_map["PY_HID_EMPTY"]["passed"] is False
    assert tea_case_map["PY_HID_FIRST"]["passed"] is False

    # 此时未过门槛，教师待审队列（接口 14）严格为 0
    q_before = (
        await e2e_client.get(
            "/api/v1/teacher/reviews/queue",
            params={"assignment_id": py_asg_id},
            headers=tea_h,
        )
    ).json()
    assert q_before["total"] == 0
    assert q_before["pending_total_count"] == 0

    # v4：修复空列表与左边界后达门槛 (84.0 >= 60.0) -> 自动流转至 pending_teacher
    stub_llm.target_score = 84.0
    v4_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
    )
    assert v4_resp.status_code == 200
    v4_frames, _ = _simulate_frontend_sse_client_bytes(v4_resp.content)
    _assert_guardrail_before_content(v4_frames)
    v4_done = next(f for f in v4_frames if f.event_type == "done").payload
    v4_id = v4_done["submission_id"]
    assert v4_done["version_no"] == 4
    assert v4_done["passed_ai_gate"] is True
    assert v4_done["status"] == "pending_teacher"

    # 验证历史版本 Diff 接口（接口 12）：本人与教师可查，其他学生越权返 403
    assert (
        await e2e_client.get(
            "/api/v1/submissions/diff",
            params={"base_id": v3_id, "target_id": v4_id},
            headers=li_h,
        )
    ).status_code == 403
    diff_resp = await e2e_client.get(
        "/api/v1/submissions/diff",
        params={"base_id": v3_id, "target_id": v4_id},
        headers=zheng_h,
    )
    assert diff_resp.status_code == 200
    assert "while left <= right:" in diff_resp.json()["unified_diff"]

    # --------------------------------------------------------------------------
    # 阶段 F（FN-05）：教师未审前再交新版 v5 过审，自动将旧 v4 置 superseded，队列仅 1 条
    # --------------------------------------------------------------------------
    stub_llm.target_score = 91.0
    v5_code = f"# v5 clean refinement\n{PYTHON_CORRECT_CODE}"
    v5_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": v5_code},
    )
    assert v5_resp.status_code == 200
    v5_done = next(
        f for f in _simulate_frontend_sse_client_bytes(v5_resp.content)[0] if f.event_type == "done"
    ).payload
    v5_id = v5_done["submission_id"]
    assert v5_done["version_no"] == 5
    assert v5_done["status"] == "pending_teacher"
    assert v5_done["superseded_submission_id"] == v4_id

    q_after_v5 = (
        await e2e_client.get(
            "/api/v1/teacher/reviews/queue",
            params={"assignment_id": py_asg_id},
            headers=tea_h,
        )
    ).json()
    assert q_after_v5["total"] == 1
    assert [item["submission_id"] for item in q_after_v5["items"]] == [v5_id]
    assert q_after_v5["items"][0]["prev_submission_id"] == v4_id

    # 教师并发对已被覆盖的旧单 v4 提交终审 -> 409 Conflict（前端收到 409 自动刷新队列）
    stale_rev_resp = await e2e_client.post(
        f"/api/v1/teacher/reviews/{v4_id}",
        headers=tea_h,
        json={"decision": "correct", "final_score": 90.0, "teacher_comment": "旧单并发核验"},
    )
    assert stale_rev_resp.status_code == 409

    # --------------------------------------------------------------------------
    # 阶段 G（FN-06）：教师先退回 returned 允许重交，再核定 correct 永久锁定返 409
    # --------------------------------------------------------------------------
    ret_resp = await e2e_client.post(
        f"/api/v1/teacher/reviews/{v5_id}",
        headers=tea_h,
        json={"decision": "returned", "teacher_comment": "请补充关键循环不变量说明注释后重交"},
    )
    assert ret_resp.status_code == 200
    assert ret_resp.json()["status"] == "returned"

    # 学生工作台拉取 v5 报告可见教师退回意见
    v5_rep = (
        await e2e_client.get(f"/api/v1/submissions/{v5_id}/report", headers=zheng_h)
    ).json()
    assert v5_rep["status"] == "returned"
    assert v5_rep["teacher_review"]["decision"] == "returned"
    assert "循环不变量" in v5_rep["teacher_review"]["teacher_comment"]

    # 学生按意见重交 v6 再次过审
    stub_llm.target_score = 95.0
    v6_code = f"# invariant: target in nums[left..right]\n{PYTHON_CORRECT_CODE}"
    v6_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": v6_code},
    )
    assert v6_resp.status_code == 200
    v6_done = next(
        f for f in _simulate_frontend_sse_client_bytes(v6_resp.content)[0] if f.event_type == "done"
    ).payload
    v6_id = v6_done["submission_id"]
    assert v6_done["version_no"] == 6
    assert v6_done["status"] == "pending_teacher"

    # 教师终审通过 v6 (correct, 95.0 分)
    ok_rev_resp = await e2e_client.post(
        f"/api/v1/teacher/reviews/{v6_id}",
        headers=tea_h,
        json={
            "decision": "correct",
            "final_score": 95.0,
            "teacher_comment": "二分边界与不变量注释完整，准予通过上榜",
        },
    )
    assert ok_rev_resp.status_code == 200
    assert ok_rev_resp.json()["status"] == "correct"
    assert ok_rev_resp.json()["final_score"] == 95.0

    # 对已完成终审的 v6 再次提交终审 -> 409 Conflict
    dup_teacher_rev = await e2e_client.post(
        f"/api/v1/teacher/reviews/{v6_id}",
        headers=tea_h,
        json={"decision": "correct", "final_score": 96.0, "teacher_comment": "重复终审"},
    )
    assert dup_teacher_rev.status_code == 409

    # 学生已被锁定为 correct，再次提交立即返 409 Conflict 且不产生 v7 脏行
    locked_sub_resp = await e2e_client.post(
        f"/api/v1/assignments/{py_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
    )
    assert locked_sub_resp.status_code == 409

    zheng_history = (
        await e2e_client.get(f"/api/v1/assignments/{py_asg_id}/submissions/mine", headers=zheng_h)
    ).json()
    assert [(h["version_no"], h["status"]) for h in zheng_history] == [
        (6, "correct"),
        (5, "returned"),
        (4, "superseded"),
        (3, "ai_rejected"),
        (2, "ai_rejected"),
        (1, "ai_rejected"),
    ]

    # --------------------------------------------------------------------------
    # 阶段 H（FN-07）：多名学生终审后去重通过人数、脱敏 Top 10 三级排序与未过审“暂未上榜”
    # --------------------------------------------------------------------------
    async def _submit_py_for(headers: dict[str, str], ai_score: float) -> str:
        stub_llm.target_score = ai_score
        r = await e2e_client.post(
            f"/api/v1/assignments/{py_asg_id}/submissions/stream",
            headers=headers,
            json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
        )
        assert r.status_code == 200
        d = next(
            f for f in _simulate_frontend_sse_client_bytes(r.content)[0] if f.event_type == "done"
        ).payload
        return str(d["submission_id"])

    li_v1 = await _submit_py_for(li_h, 96.0)
    zhao_v1 = await _submit_py_for(zhao_h, 90.0)
    zhang_v1 = await _submit_py_for(zhang_h, 89.0)
    await _submit_py_for(wang_h, 42.0)  # 王五未达门槛停留在 ai_rejected

    for sub_id, final_s in ((li_v1, 99.0), (zhao_v1, 95.0), (zhang_v1, 95.0)):
        rv = await e2e_client.post(
            f"/api/v1/teacher/reviews/{sub_id}",
            headers=tea_h,
            json={"decision": "correct", "final_score": final_s, "teacher_comment": "核验通过"},
        )
        assert rv.status_code == 200

    # 固定终审时间戳精确检验三级排序：final_score DESC, reviewed_at ASC, version_no ASC
    # 李四: 99分 -> Rank 1
    # 赵六: 95分, T+3m, version_no=1 -> Rank 2
    # 郑俊杰: 95分, T+3m, version_no=6 -> Rank 3 (同分同终审时间按 version_no ASC 决胜)
    # 张三: 95分, T+8m, version_no=1 -> Rank 4 (同分按 reviewed_at ASC 决胜)
    t_anchor = datetime(2027, 6, 15, 9, 0, 0, tzinfo=UTC)
    async with session_factory() as db:
        tr_rows = (await db.execute(select(TeacherReview))).scalars().all()
        tr_map = {str(tr.submission_id): tr for tr in tr_rows}
        tr_map[li_v1].reviewed_at = t_anchor + timedelta(minutes=12)
        tr_map[zhao_v1].reviewed_at = t_anchor + timedelta(minutes=3)
        tr_map[v6_id].reviewed_at = t_anchor + timedelta(minutes=3)
        tr_map[zhang_v1].reviewed_at = t_anchor + timedelta(minutes=8)
        await db.commit()

    # 作业大厅聚合通过人数 COUNT(DISTINCT student_id) == 4，参与人数 == 5
    hall_after = (await e2e_client.get("/api/v1/assignments", headers=zheng_h)).json()
    py_hall_item = next(x for x in hall_after if x["id"] == py_asg_id)
    assert py_hall_item["passed_count"] == 4
    assert py_hall_item["participant_count"] == 5
    assert py_hall_item["my_latest_status"] == "correct"
    assert py_hall_item["my_final_score"] == 95.0

    # 郑俊杰本人视角查询排行榜：本人排第 3 且姓名学号不脱敏，他人全部脱敏
    lb_zheng = (
        await e2e_client.get(f"/api/v1/assignments/{py_asg_id}/leaderboard", headers=zheng_h)
    ).json()
    assert lb_zheng["passed_count"] == 4
    assert lb_zheng["participant_count"] == 5
    assert lb_zheng["my_rank"] == 3
    assert lb_zheng["my_final_score"] == 95.0
    entries = lb_zheng["top_entries"]
    ranked = [
        (e["rank_no"], e["masked_display_name"], e["masked_student_no"], e["is_me"])
        for e in entries
    ]
    assert ranked == [
        (1, "李**", "2023****02", False),
        (2, "赵**", "2023****04", False),
        (3, "郑俊杰", "2023300057", True),
        (4, "张**", "2023****01", False),
    ]
    assert [e["submit_attempts"] for e in entries] == [1, 1, 6, 1]

    # 未过审学生王五视角查询排行榜：暂未上榜，且郑俊杰亦被脱敏
    lb_wang = (
        await e2e_client.get(f"/api/v1/assignments/{py_asg_id}/leaderboard", headers=wang_h)
    ).json()
    assert lb_wang["my_rank"] is None
    assert lb_wang["my_final_score"] is None
    assert "暂未上榜" in lb_wang["my_status_hint"]
    assert lb_wang["top_entries"][2]["masked_display_name"] == "郑**"
    assert lb_wang["top_entries"][2]["masked_student_no"] == "2023****57"

    # --------------------------------------------------------------------------
    # 阶段 I（FN-08）：C++17 编译错 0 Token 短路、正常 stdin/stdout 跑测与单题学情统计
    # --------------------------------------------------------------------------
    llm_calls_before_cpp_sc = stub_llm.call_count
    broken_cpp = "#include <iostream>\nint main() {\n    long long a = 1\n    return 0;\n}\n"
    cpp_sc_resp = await e2e_client.post(
        f"/api/v1/assignments/{cpp_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "main.cpp", "source_code": broken_cpp},
    )
    assert cpp_sc_resp.status_code == 200
    cpp_sc_done = next(
        f
        for f in _simulate_frontend_sse_client_bytes(cpp_sc_resp.content)[0]
        if f.event_type == "done"
    ).payload
    assert cpp_sc_done["status"] == "ai_rejected"
    assert cpp_sc_done["short_circuited"] is True
    assert cpp_sc_done["total_tokens"] == 0
    assert stub_llm.call_count == llm_calls_before_cpp_sc

    # 1) 郑俊杰修复为 64-bit long long 全过 -> pending_teacher -> 教师终审 correct (94.0 分)
    cpp_full_ok = (
        "#include <iostream>\n"
        "int main() {\n"
        "    long long a = 0, b = 0;\n"
        "    if (std::cin >> a >> b) {\n"
        "        std::cout << (a + b) << '\\n';\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    stub_llm.target_score = 92.0
    zheng_cpp_r = await e2e_client.post(
        f"/api/v1/assignments/{cpp_asg_id}/submissions/stream",
        headers=zheng_h,
        json={"filename": "main.cpp", "source_code": cpp_full_ok},
    )
    zheng_cpp_done = next(
        f
        for f in _simulate_frontend_sse_client_bytes(zheng_cpp_r.content)[0]
        if f.event_type == "done"
    ).payload
    assert zheng_cpp_done["status"] == "pending_teacher"
    assert "pass_rate" not in zheng_cpp_done
    assert zheng_cpp_done["public_passed"] == 1
    assert zheng_cpp_done["public_total"] == 1
    assert zheng_cpp_done["hidden_test_status"] == "all_passed"

    assert (
        await e2e_client.post(
            f"/api/v1/teacher/reviews/{zheng_cpp_done['submission_id']}",
            headers=tea_h,
            json={"decision": "correct", "final_score": 94.0, "teacher_comment": "C++ 64位通过"},
        )
    ).status_code == 200

    # 2) 李四使用 32-bit int：仅公开小整数通过，3 个隐藏大整数全部溢出失败 -> ai_rejected (40分)
    cpp_fail_3_hidden = (
        "#include <iostream>\n"
        "int main() {\n"
        "    int a = 0, b = 0;\n"
        "    if (std::cin >> a >> b) {\n"
        "        std::cout << (a + b) << '\\n';\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    stub_llm.target_score = 40.0
    li_cpp_r = await e2e_client.post(
        f"/api/v1/assignments/{cpp_asg_id}/submissions/stream",
        headers=li_h,
        json={"filename": "main.cpp", "source_code": cpp_fail_3_hidden},
    )
    li_cpp_done = next(
        f
        for f in _simulate_frontend_sse_client_bytes(li_cpp_r.content)[0]
        if f.event_type == "done"
    ).payload
    assert li_cpp_done["status"] == "ai_rejected"
    assert "pass_rate" not in li_cpp_done
    assert li_cpp_done["public_passed"] == 1
    assert li_cpp_done["public_total"] == 1
    assert li_cpp_done["hidden_test_status"] == "not_all_passed"

    # 3) 赵六：通过公开与 HID_3 (>4e9)，但 HID_1 (=4e9) 与 HID_2 (<0) 失败
    #    -> 即便 AI 建议分 65 >= 60，仍被确定性测试门槛拦截为 ai_rejected（绝不误入教师队列）
    cpp_fail_2_hidden = (
        "#include <iostream>\n"
        "int main() {\n"
        "    long long a = 0, b = 0;\n"
        "    if (std::cin >> a >> b) {\n"
        "        long long s = a + b;\n"
        "        if (s < 0 || s == 4000000000LL) {\n"
        "            std::cout << 0 << '\\n';\n"
        "        } else {\n"
        "            std::cout << s << '\\n';\n"
        "        }\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    stub_llm.target_score = 65.0
    zhao_cpp_r = await e2e_client.post(
        f"/api/v1/assignments/{cpp_asg_id}/submissions/stream",
        headers=zhao_h,
        json={"filename": "main.cpp", "source_code": cpp_fail_2_hidden},
    )
    zhao_cpp_done = next(
        f
        for f in _simulate_frontend_sse_client_bytes(zhao_cpp_r.content)[0]
        if f.event_type == "done"
    ).payload
    assert zhao_cpp_done["overall_score"] == 65.0
    assert zhao_cpp_done["passed_ai_gate"] is False
    assert zhao_cpp_done["status"] == "ai_rejected"

    # 4) 张三：仅 HID_1 (=4e9) 失败，其余 3 组通过 -> 即便 AI 建议分 78 >= 60，
    #    仍被确定性测试门槛拦截在 ai_rejected
    cpp_fail_1_hidden = (
        "#include <iostream>\n"
        "int main() {\n"
        "    long long a = 0, b = 0;\n"
        "    if (std::cin >> a >> b) {\n"
        "        long long s = a + b;\n"
        "        std::cout << (s == 4000000000LL ? s - 1 : s) << '\\n';\n"
        "    }\n"
        "    return 0;\n"
        "}\n"
    )
    stub_llm.target_score = 78.0
    zhang_cpp_r = await e2e_client.post(
        f"/api/v1/assignments/{cpp_asg_id}/submissions/stream",
        headers=zhang_h,
        json={"filename": "main.cpp", "source_code": cpp_fail_1_hidden},
    )
    zhang_cpp_done = next(
        f
        for f in _simulate_frontend_sse_client_bytes(zhang_cpp_r.content)[0]
        if f.event_type == "done"
    ).payload
    zhang_cpp_sub_id = zhang_cpp_done["submission_id"]
    assert zhang_cpp_done["overall_score"] == 78.0
    assert zhang_cpp_done["passed_ai_gate"] is False
    assert zhang_cpp_done["status"] == "ai_rejected"

    # 5) 王五保持未提交 (unsubmitted)；教师拉取单题学情统计（接口 8）
    stats_resp = await e2e_client.get(
        f"/api/v1/teacher/assignments/{cpp_asg_id}/stats",
        headers=tea_h,
    )
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert stats["language"] == "cpp"
    assert stats["total_students"] == 5
    assert stats["submitted_students"] == 4
    assert stats["submission_rate"] == pytest.approx(0.8)
    assert stats["correct_students"] == 1
    assert stats["correct_rate"] == pytest.approx(0.25)
    assert stats["ai_passed_students"] == 1
    assert stats["ai_pass_rate"] == pytest.approx(0.25)
    assert stats["avg_correct_score"] == pytest.approx(94.0)
    assert stats["status_distribution"] == {
        "unsubmitted": 1,
        "ai_reviewing": 0,
        "ai_rejected": 3,
        "pending_teacher": 0,
        "superseded": 0,
        "correct": 1,
        "returned": 0,
        "failed": 0,
    }

    # 高频失败用例 Top 3 严格按失败人数降序：HID_1 (3人) > HID_2 (2人) > HID_3 (1人)
    assert [
        (fc["case_id"], fc["fail_count"], fc["evaluated_count"], fc["is_public"])
        for fc in stats["top_failed_cases"]
    ] == [
        ("CPP_HID_1_OVERFLOW", 3, 4, False),
        ("CPP_HID_2_NEG_LARGE", 2, 4, False),
        ("CPP_HID_3_EXTREME", 1, 4, False),
    ]

    # 按状态筛选 ai_rejected + 学号/姓名搜索
    rejected_filter = (
        await e2e_client.get(
            f"/api/v1/teacher/assignments/{cpp_asg_id}/stats",
            params={"status": "ai_rejected", "keyword": "2023300001"},
            headers=tea_h,
        )
    ).json()
    assert len(rejected_filter["students"]) == 1
    assert rejected_filter["students"][0]["display_name"] == "张三"
    assert rejected_filter["students"][0]["latest_submission_id"] == zhang_cpp_sub_id

    name_search = (
        await e2e_client.get(
            f"/api/v1/teacher/assignments/{cpp_asg_id}/stats",
            params={"keyword": "王五"},
            headers=tea_h,
        )
    ).json()
    assert len(name_search["students"]) == 1
    assert name_search["students"][0]["latest_status"] == "unsubmitted"


# ==============================================================================
# 2. 前端 POST-SSE 协议与安全契约专项校验（先护栏后下发 + L2 重试兜底 + 跨字节 UTF-8 + 心跳）
# ==============================================================================


async def test_frontend_post_sse_line_protocol_guardrail_first_and_utf8_chunk_split(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """专项校验 SSE 字节流：7 字节跨 Chunk 解码、心跳过滤、先护栏后下发与隐藏用例脱敏。"""
    _, [stu] = await _seed_classroom_users(
        session_factory,
        [("2023300057", "郑俊杰", "2023300057")],
    )

    leaked_snippet = "while left <= right:\n    mid = (left + right) // 2\n    return mid"

    # 注入两轮均包含代码泄露的桩响应，强制触发 Step 4：
    # guardrail(retry_once) -> 定向重试 1 次 -> guardrail(safe_template_fallback) 安全模板替换
    leaking_stub = ScriptableStubLLMClient(
        target_score=55.0,
        delay_sec=0.14,
    )
    leaking_stub.scripted_responses = [
        lambda msgs: leaking_stub.build_valid_json(
            msgs,
            score_override=55.0,
            socratic_hint_override=f"直接把代码改为：\n```python\n{leaked_snippet}\n```",
        ),
        lambda msgs: leaking_stub.build_valid_json(
            msgs,
            score_override=55.0,
            socratic_hint_override=f"请复制以下代码替换：\n```python\n{leaked_snippet}\n```",
        ),
    ]

    # 调小 SSE 心跳阈值，确保真实字节流中同时穿插 `: keep-alive\n\n` 心跳帧
    monkeypatch.setattr(review_service, "SSE_HEARTBEAT_INTERVAL_SEC", 0.06)
    monkeypatch.setattr(review_service, "SSE_POLL_INTERVAL_SEC", 0.02)

    sse_app = create_app(enable_background_tasks=False)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    sse_app.dependency_overrides[get_db_session] = _override_get_db
    sse_app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    sse_app.dependency_overrides[get_review_pipeline] = lambda: ReviewPipeline(
        llm_client=leaking_stub
    )

    try:
        transport = ASGITransport(app=sse_app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            tea_h = await _login_and_verify_me(client, "T2018042", expected_role="teacher")
            stu_h = await _login_and_verify_me(client, stu.username, expected_role="student")

            asg_id = (
                await client.post(
                    "/api/v1/teacher/assignments",
                    headers=tea_h,
                    json=_python_assignment_payload(),
                )
            ).json()["id"]

            stream_resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=stu_h,
                json={"filename": "solution.py", "source_code": PYTHON_HIDDEN_BUGGY_CODE},
            )
            assert stream_resp.status_code == 200
            raw_bytes = stream_resp.content

            # 1. 原始字节流中绝不出现未过护栏的泄露代码片段或隐藏用例秘密输入值/ID/名称
            raw_utf8 = raw_bytes.decode("utf-8")
            assert "while left <= right:" not in raw_utf8
            assert "739182" not in raw_utf8
            assert "-864209" not in raw_utf8
            assert "PY_HID_EMPTY" not in raw_utf8
            assert "PY_HID_FIRST" not in raw_utf8
            assert "隐藏空列表边界" not in raw_utf8
            assert "隐藏首元素负值命中" not in raw_utf8
            assert ": keep-alive\n\n" in raw_utf8

            # 2. 按 sseClient.ts 行协议以 7 字节超细粒度切块流式解析，验证跨 Chunk 中文 0 乱码
            frames, hb_count = _simulate_frontend_sse_client_bytes(raw_bytes, chunk_size=7)
            assert hb_count >= 1
            assert leaking_stub.call_count == 2

            # 3. 严格校验“先护栏后下发”红线：retry_once 与 safe_template_fallback 两个护栏事件
            #    必须全部早于所有 annotation、summary_chunk 与 done 事件！
            guardrail_frames = [f for f in frames if f.event_type == "guardrail"]
            assert [g.payload["action"] for g in guardrail_frames] == [
                "retry_once",
                "safe_template_fallback",
            ]
            _assert_guardrail_before_content(frames)

            # 4. 校验 SSE 推送的沙箱测试帧为学生安全摘要（零隐藏明细/精确计数）
            test_frames = [
                f
                for f in frames
                if f.event_type == "tool_result" and f.payload.get("tests") is not None
            ]
            assert len(test_frames) == 1
            sse_tests = test_frames[0].payload["tests"]
            assert "case_results" not in sse_tests
            assert "hidden_passed" not in sse_tests
            assert "hidden_total" not in sse_tests
            assert "pass_rate" not in sse_tests
            assert "passed_count" not in sse_tests
            assert "total_count" not in sse_tests
            assert sse_tests["hidden_test_status"] == "not_all_passed"
            assert [c["case_id"] for c in sse_tests["public_case_results"]] == ["PY_PUB_1"]
            assert all(c["is_public"] is True for c in sse_tests["public_case_results"])

            # 5. 校验拼接全部 summary_chunk 与落库报告的 summary_markdown 100% 无损一致，
            #    且学生报告与历史列表中不出现 pass_rate / hidden_passed_count / 隐藏 case_id
            streamed_summary = "".join(
                str(f.payload["chunk"]) for f in frames if f.event_type == "summary_chunk"
            )
            done_payload = frames[-1].payload
            assert frames[-1].event_type == "done"
            assert "pass_rate" not in done_payload
            assert done_payload["hidden_test_status"] == "not_all_passed"
            rep = (
                await client.get(
                    f"/api/v1/submissions/{done_payload['submission_id']}/report",
                    headers=stu_h,
                )
            ).json()
            assert rep["viewer_role"] == "student"
            assert "test_pass_rate" not in rep
            assert "hidden_passed_count" not in rep
            assert "hidden_total_count" not in rep
            assert rep["hidden_test_status"] == "not_all_passed"
            assert streamed_summary == rep["summary_markdown"]
            assert rep["guardrail_audit"]["l1_l2_triggered"] is True
            assert rep["guardrail_audit"]["retried_once"] is True
            assert rep["guardrail_audit"]["fallback_applied"] is True

            mine_items = (
                await client.get(f"/api/v1/assignments/{asg_id}/submissions/mine", headers=stu_h)
            ).json()
            assert len(mine_items) == 1
            assert "test_pass_rate" not in mine_items[0]
            assert mine_items[0]["hidden_test_status"] == "not_all_passed"
    finally:
        sse_app.dependency_overrides.clear()


async def test_student_hidden_test_leakage_regression_sse_report_degraded_and_teacher_view(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """专项回归：学生端 SSE/报告/历史/降级零隐藏明细与精确计数；教师端保留完整核验。"""
    from review_engine.schemas import UpstreamLLMError

    _, [stu] = await _seed_classroom_users(
        session_factory,
        [("2023300099", "隐私校验同学", "2023300099")],
    )

    class _DegradedOrEchoLLMClient(AsyncLLMClient):
        def __init__(self) -> None:
            self.api_key = "stub"
            self.base_url = "https://stub.local"
            self.model = "deepseek-chat"
            self.timeout = 5.0
            self.max_retries = 1
            self._client = None
            self.mode = "degraded"

        async def complete_json(
            self,
            messages: list[dict[str, str]],
            temperature: float = 0.2,
        ) -> tuple[str, int]:
            _ = (messages, temperature)
            if self.mode == "degraded":
                raise UpstreamLLMError("simulated upstream 503")
            # 模拟模型恶意/意外复述隐藏用例 ID 与名称，验证后端兜底清洗
            return (
                json.dumps(
                    {
                        "overall_score": 50.0,
                        "pass_rate": 0.0,
                        "rubric_scores": [
                            {
                                "item_id": "correctness",
                                "title": "核心功能正确性",
                                "max_score": 60.0,
                                "awarded_score": 35.0,
                                "rationale": "公开通过但 PY_HID_EMPTY 失败",
                            },
                            {
                                "item_id": "boundary",
                                "title": "边界条件健壮性",
                                "max_score": 40.0,
                                "awarded_score": 15.0,
                                "rationale": "隐藏首元素负值命中 未通过",
                            },
                        ],
                        "annotations": [
                            {
                                "annotation_id": "ann-leak",
                                "line_start": 1,
                                "line_end": 1,
                                "col_start": 1,
                                "col_end": 1,
                                "severity": "warning",
                                "category": "logic",
                                "rubric_item_id": "boundary",
                                "evidence_source": "sandbox:PY_HID_EMPTY",
                                "title": "PY_HID_EMPTY 边界异常",
                                "diagnosis": "隐藏空列表边界 与 PY_HID_FIRST 均未通过。",
                                "socratic_hint": "请检查空数组边界条件是否处理完善？",
                                "minimal_fix": None,
                            }
                        ],
                        "summary_markdown": (
                            "### 总结\n\n请关注 PY_HID_EMPTY 与 隐藏首元素负值命中 边界。"
                        ),
                    },
                    ensure_ascii=False,
                ),
                120,
            )

    llm_client = _DegradedOrEchoLLMClient()
    app = create_app(enable_background_tasks=False)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_get_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_review_pipeline] = lambda: ReviewPipeline(llm_client=llm_client)

    forbidden_student_tokens = (
        "PY_HID_EMPTY",
        "PY_HID_FIRST",
        "隐藏空列表边界",
        "隐藏首元素负值命中",
        "739182",
        "-864209",
    )

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            tea_h = await _login_and_verify_me(client, "T2018042", expected_role="teacher")
            stu_h = await _login_and_verify_me(client, stu.username, expected_role="student")

            asg_id = (
                await client.post(
                    "/api/v1/teacher/assignments",
                    headers=tea_h,
                    json=_python_assignment_payload(),
                )
            ).json()["id"]

            # 场景 1：确定性降级路径（上游 503）
            llm_client.mode = "degraded"
            deg_resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=stu_h,
                json={"filename": "solution.py", "source_code": PYTHON_HIDDEN_BUGGY_CODE},
            )
            assert deg_resp.status_code == 200
            for tok in forbidden_student_tokens:
                assert tok not in deg_resp.text

            deg_frames, _ = _simulate_frontend_sse_client_bytes(deg_resp.content)
            deg_done = next(f for f in deg_frames if f.event_type == "done").payload
            assert deg_done["is_degraded"] is True
            assert deg_done["passed_ai_gate"] is False
            assert deg_done["status"] == "failed"
            assert "pass_rate" not in deg_done
            assert deg_done["hidden_test_status"] == "not_all_passed"

            deg_stu_rep = await client.get(
                f"/api/v1/submissions/{deg_done['submission_id']}/report",
                headers=stu_h,
            )
            assert deg_stu_rep.status_code == 200
            for tok in forbidden_student_tokens:
                assert tok not in deg_stu_rep.text
            deg_stu_json = deg_stu_rep.json()
            assert deg_stu_json["viewer_role"] == "student"
            assert "test_pass_rate" not in deg_stu_json
            assert "hidden_passed_count" not in deg_stu_json
            assert "hidden_total_count" not in deg_stu_json
            assert deg_stu_json["hidden_test_status"] == "not_all_passed"
            assert "case_results" not in deg_stu_json["tool_evidence"]["tests"]

            # 教师视角仍可看到完整隐藏明细与精确计数
            deg_tea_rep = (
                await client.get(
                    f"/api/v1/submissions/{deg_done['submission_id']}/report",
                    headers=tea_h,
                )
            ).json()
            assert deg_tea_rep["viewer_role"] == "teacher"
            assert deg_tea_rep["hidden_passed_count"] == 0
            assert deg_tea_rep["hidden_total_count"] == 2
            assert deg_tea_rep["test_pass_rate"] == pytest.approx(0.333, abs=1e-2)
            assert len(deg_tea_rep["tool_evidence"]["tests"]["case_results"]) == 3

            # 场景 2：模型输出复述隐藏 case_id/name，验证 SSE 与报告出口自动清洗
            llm_client.mode = "echo_hidden"
            echo_resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=stu_h,
                json={"filename": "solution.py", "source_code": PYTHON_HIDDEN_BUGGY_CODE},
            )
            assert echo_resp.status_code == 200
            for tok in forbidden_student_tokens:
                assert tok not in echo_resp.text
            echo_frames, _ = _simulate_frontend_sse_client_bytes(echo_resp.content)
            echo_done = next(f for f in echo_frames if f.event_type == "done").payload
            echo_stu_rep = await client.get(
                f"/api/v1/submissions/{echo_done['submission_id']}/report",
                headers=stu_h,
            )
            assert echo_stu_rep.status_code == 200
            for tok in forbidden_student_tokens:
                assert tok not in echo_stu_rep.text
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# 3. 真实 DeepSeek 双端闭环冒烟 (@pytest.mark.live_llm · 零 Mock 全实测)
# ==============================================================================


@pytest.mark.live_llm
async def test_live_llm_deepseek_dual_end_closed_loop_smoke(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """真实联网双端闭环：建题 -> 真实 DeepSeek 过审 -> 教师 correct -> 榜单与学情更新。"""
    assert settings.LLM_API_KEY, "运行 @pytest.mark.live_llm 必须在 .env 中配置有效 LLM_API_KEY"

    live_app = create_app(enable_background_tasks=False)

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    # 仅隔离数据库连接至 educode_test_db，严禁覆盖 get_review_pipeline（100% 走真实 DeepSeek API）
    live_app.dependency_overrides[get_db_session] = _override_get_db
    live_app.dependency_overrides[get_db_session_factory] = lambda: session_factory

    try:
        _, [stu_pass, stu_unsub] = await _seed_classroom_users(
            session_factory,
            [
                ("2023300057", "郑俊杰", "2023300057"),
                ("2023300008", "陈同学", "2023300008"),
            ],
        )

        transport = ASGITransport(app=live_app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
            timeout=95.0,
        ) as client:
            tea_h = await _login_and_verify_me(client, "T2018042", expected_role="teacher")
            stu_pass_h = await _login_and_verify_me(
                client, stu_pass.username, expected_role="student"
            )
            stu_unsub_h = await _login_and_verify_me(
                client, stu_unsub.username, expected_role="student"
            )

            # 1. 教师新建发布 Python 作业
            create_resp = await client.post(
                "/api/v1/teacher/assignments",
                headers=tea_h,
                json=_python_assignment_payload(ai_pass_threshold=60.0),
            )
            assert create_resp.status_code == 201
            asg_id = create_resp.json()["id"]

            # 2. 学生提交高质量正确实现，直连真实 DeepSeek API + educode-sandbox:alpine
            stream_resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=stu_pass_h,
                json={"filename": "solution.py", "source_code": PYTHON_CORRECT_CODE},
            )
            assert stream_resp.status_code == 200
            assert "739182" not in stream_resp.text
            assert "-864209" not in stream_resp.text

            frames, _ = _simulate_frontend_sse_client_bytes(stream_resp.content, chunk_size=13)
            _assert_guardrail_before_content(frames)

            done_frame = frames[-1]
            assert done_frame.event_type == "done"
            done_p = done_frame.payload
            assert done_p["total_tokens"] > 0
            assert done_p["is_degraded"] is False
            assert done_p["short_circuited"] is False
            assert done_p["signature_gated"] is False
            assert "pass_rate" not in done_p
            assert done_p["public_passed"] == 1
            assert done_p["public_total"] == 1
            assert done_p["hidden_test_status"] == "all_passed"
            assert done_p["passed_ai_gate"] is True
            assert done_p["status"] == "pending_teacher"
            sub_id = done_p["submission_id"]

            # 3. 教师端核验队列可见该待审提交，执行人工终审标为 correct (97.0 分)
            queue_resp = await client.get(
                "/api/v1/teacher/reviews/queue",
                params={"assignment_id": asg_id},
                headers=tea_h,
            )
            assert queue_resp.status_code == 200
            assert queue_resp.json()["total"] == 1
            assert queue_resp.json()["items"][0]["submission_id"] == sub_id

            rev_resp = await client.post(
                f"/api/v1/teacher/reviews/{sub_id}",
                headers=tea_h,
                json={
                    "decision": "correct",
                    "final_score": 97.0,
                    "teacher_comment": "真实 DeepSeek 初审与沙箱全量测试通过，人工终审准予通过",
                },
            )
            assert rev_resp.status_code == 200
            assert rev_resp.json()["status"] == "correct"

            # 4. 校验脱敏 Top 10 排行榜（本人视角 vs 未提交同学视角）与教师单题学情统计同步更新
            lb_self = (
                await client.get(f"/api/v1/assignments/{asg_id}/leaderboard", headers=stu_pass_h)
            ).json()
            assert lb_self["passed_count"] == 1
            assert lb_self["participant_count"] == 1
            assert lb_self["my_rank"] == 1
            assert lb_self["my_final_score"] == 97.0
            assert lb_self["top_entries"][0]["masked_display_name"] == "郑俊杰"
            assert lb_self["top_entries"][0]["is_me"] is True

            lb_other = (
                await client.get(f"/api/v1/assignments/{asg_id}/leaderboard", headers=stu_unsub_h)
            ).json()
            assert lb_other["my_rank"] is None
            assert "暂未上榜" in lb_other["my_status_hint"]
            assert lb_other["top_entries"][0]["masked_display_name"] == "郑**"
            assert lb_other["top_entries"][0]["masked_student_no"] == "2023****57"

            stats = (
                await client.get(
                    f"/api/v1/teacher/assignments/{asg_id}/stats",
                    headers=tea_h,
                )
            ).json()
            assert stats["total_students"] == 2
            assert stats["submitted_students"] == 1
            assert stats["submission_rate"] == pytest.approx(0.5)
            assert stats["correct_students"] == 1
            assert stats["correct_rate"] == pytest.approx(1.0)
            assert stats["ai_pass_rate"] == pytest.approx(1.0)
            assert stats["avg_correct_score"] == pytest.approx(97.0)
            assert stats["status_distribution"]["correct"] == 1
            assert stats["status_distribution"]["unsubmitted"] == 1
    finally:
        live_app.dependency_overrides.clear()
