"""Phase 3 数据库 5 表约束、部分唯一索引与 13 个常规 REST API 集成测试。

测试隔离铁律：
- 全程连接独立测试数据库 `educode_test_db`（若不存在则自动建库并执行 Alembic 迁移），
  绝不污染开发库 `educode_db`。
- 覆盖 5 表结构、CHECK 约束、GIN 索引、submissions 3 个部分唯一索引并发拦截，
  以及除接口 9 (dry-run) / 接口 10 (submissions/stream) 外的全部 13 个冻结 REST 接口。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import BACKEND_DIR, settings
from app.core.database import AsyncSessionLocal, get_db_session, get_db_session_factory
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import Assignment, ReviewReport, Submission, TeacherReview, User
from app.schemas.enums import SubmissionStatus, TeacherDecision, UserRole
from app.scripts.seed_db import seed_database

TEST_DB_NAME = "educode_test_db"


def _build_test_db_url(base_url: str, db_name: str = TEST_DB_NAME) -> str:
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


TEST_DATABASE_URL = _build_test_db_url(settings.DATABASE_URL, TEST_DB_NAME)


async def _ensure_test_database_exists() -> None:
    """连接宿主机 PostgreSQL 16，若独立测试库 educode_test_db 不存在则自动创建。"""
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
        raise RuntimeError("无法连接 PostgreSQL 16 实例以初始化 educode_test_db")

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
    """在独立工作线程中对 educode_test_db 执行 Alembic downgrade base -> upgrade head。"""
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


_MIGRATION_INITIALIZED = False


async def _prepare_migrated_test_db() -> None:
    global _MIGRATION_INITIALIZED
    if not _MIGRATION_INITIALIZED:
        await _ensure_test_database_exists()
        await asyncio.to_thread(_run_alembic_reset_and_upgrade, TEST_DATABASE_URL)
        _MIGRATION_INITIALIZED = True


@pytest.fixture
async def db_engine() -> AsyncGenerator[AsyncEngine, None]:
    """每个测试函数独立的 NullPool AsyncEngine，彻底避免跨事件循环连接复用冲突。"""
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


@pytest.fixture
async def session_factory(
    db_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """测试库异步会话工厂（保持与生产一致的 expire_on_commit=False）。"""
    return async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest.fixture
async def api_client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    """绑定独立测试数据库会话的 FastAPI AsyncClient。"""
    test_app = create_app()

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    test_app.dependency_overrides[get_db_session] = _override_get_db
    test_app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    test_app.dependency_overrides.clear()


def _auth_headers(user: User) -> dict[str, str]:
    token, _ = create_access_token(user_id=user.id, role=user.role)
    return {"Authorization": f"Bearer {token}"}


def _sha256(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _sample_assignment_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "二分查找目标元素下标",
        "description_md": "给定升序整数数组 `nums` 与目标值 `target`，返回下标或 `-1`。",
        "language": "python",
        "starter_code": "def binary_search(nums: list[int], target: int) -> int:\n    return -1\n",
        "entry_signature": {"name": "binary_search", "required_args": 2, "total_args": 2},
        "rubric_config": [
            {
                "item_id": "correctness",
                "title": "功能正确性",
                "max_score": 60.0,
                "criteria": "常规命中与未命中返回正确",
            },
            {
                "item_id": "boundary",
                "title": "边界健壮性",
                "max_score": 40.0,
                "criteria": "空数组与首尾元素边界无越界",
            },
        ],
        "test_cases_config": [
            {
                "case_id": "TC_PUB_1",
                "name": "常规命中",
                "is_public": True,
                "input": [[1, 3, 5, 7], 5],
                "expected": 2,
                "description": "公开基础样例",
            },
            {
                "case_id": "TC_HID_1",
                "name": "空列表隐藏边界",
                "is_public": False,
                "input": [[], 99],
                "expected": -1,
                "description": "隐藏秘密边界用例",
            },
            {
                "case_id": "TC_HID_2",
                "name": "单元素重合隐藏边界",
                "is_public": False,
                "input": [[42], 42],
                "expected": 0,
                "description": "隐藏单元素用例",
            },
        ],
        "ai_pass_threshold": 60.0,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "deadline": "2027-06-30T23:59:59Z",
        "is_published": True,
    }
    payload.update(overrides)
    return payload


# ==============================================================================
# 1. 5 表结构、expire_on_commit=False、GIN 索引与 3 个部分唯一索引数据库级约束验证
# ==============================================================================


async def test_5_tables_metadata_indexes_and_session_config(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """校验全局 expire_on_commit=False、严格仅 5 张业务物理表、GIN 索引及 3 个部分唯一索引。"""
    assert AsyncSessionLocal.kw.get("expire_on_commit") is False

    async with session_factory() as session:
        tbl_res = await session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename != 'alembic_version'"
            )
        )
        business_tables = {row[0] for row in tbl_res.all()}
        assert business_tables == {
            "users",
            "assignments",
            "submissions",
            "review_reports",
            "teacher_reviews",
            "solution_posts",
            "classes",
            "class_students",
            "assignment_sets",
            "assignment_set_classes",
            "assignment_set_items",
            "set_submissions",
        }

        idx_res = await session.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        )
        index_map = {row[0]: row[1] for row in idx_res.all()}

        for partial_idx in (
            "uq_sub_one_correct_per_stu",
            "uq_sub_one_pending_per_stu",
            "uq_sub_one_reviewing_per_stu",
        ):
            assert partial_idx in index_map
            assert "UNIQUE INDEX" in index_map[partial_idx]
            assert "WHERE" in index_map[partial_idx]

        assert "idx_review_reports_annotations_gin" in index_map
        assert "using gin" in index_map["idx_review_reports_annotations_gin"].lower()


async def test_submissions_three_partial_unique_indexes_and_check_constraints(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """数据库级验证 submissions 3 个部分唯一索引拦截重复状态写入。"""
    async with session_factory() as session:
        await seed_database(session)
        teacher = (
            await session.execute(text("SELECT id FROM users WHERE username = 'T2018042'"))
        ).scalar_one()
        student = (
            await session.execute(text("SELECT id FROM users WHERE username = '2023300057'"))
        ).scalar_one()
        asg_id = (await session.execute(text("SELECT id FROM assignments LIMIT 1"))).scalar_one()
        assert teacher is not None

    code = "def f(x):\n    return x\n"
    sha = _sha256(code)

    # (1) uq_sub_one_reviewing_per_stu：同生同题不允许同时存在两条 ai_reviewing
    async with session_factory() as session:
        s1 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=1,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.AI_REVIEWING.value,
        )
        s2 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=2,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.AI_REVIEWING.value,
        )
        session.add_all([s1, s2])
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    # (2) uq_sub_one_pending_per_stu：同生同题禁两条 pending_teacher，置 superseded 后允许
    async with session_factory() as session:
        p1 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=1,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.PENDING_TEACHER.value,
        )
        session.add(p1)
        await session.commit()
        p1_id = p1.id

        p2_conflict = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=2,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.PENDING_TEACHER.value,
        )
        session.add(p2_conflict)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        # 先将旧 pending_teacher 置 superseded 并 flush，再写入新 pending_teacher 应当成功
        persisted_p1 = await session.get(Submission, p1_id)
        assert persisted_p1 is not None
        persisted_p1.status = SubmissionStatus.SUPERSEDED.value
        await session.flush()

        p2_ok = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=2,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.PENDING_TEACHER.value,
        )
        session.add(p2_ok)
        await session.commit()

    # (3) uq_sub_one_correct_per_stu：同生同题不允许同时存在两条 correct，但允许多条 ai_rejected
    async with session_factory() as session:
        c1 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=3,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.CORRECT.value,
        )
        r1 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=4,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.AI_REJECTED.value,
        )
        r2 = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=5,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.AI_REJECTED.value,
        )
        session.add_all([c1, r1, r2])
        await session.commit()
        c1_id = c1.id

        c2_conflict = Submission(
            assignment_id=asg_id,
            student_id=student,
            version_no=6,
            filename="solution.py",
            source_code=code,
            code_sha256=sha,
            status=SubmissionStatus.CORRECT.value,
        )
        session.add(c2_conflict)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    # (4) CHECK 约束：teacher_reviews 中 decision='correct' 时 final_score 不得为 NULL
    async with session_factory() as session:
        invalid_tr = TeacherReview(
            submission_id=c1_id,
            teacher_id=teacher,
            decision=TeacherDecision.CORRECT.value,
            final_score=None,
            teacher_comment="缺少分数的非法通过裁决",
        )
        session.add(invalid_tr)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


# ==============================================================================
# 2. 种子幂等、健康检查、登录鉴权 (接口 1~2) 与师生角色隔离 (接口 3, 4, 6, 7)
# ==============================================================================


async def test_health_seed_auth_and_assignment_hidden_case_isolation(
    api_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """覆盖 /health、seed_database 幂等、接口 1~4、接口 6~7、401/403 权限与隐藏用例物理剔除。"""
    health_resp = await api_client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"

    async with session_factory() as session:
        first_seed = await seed_database(session)
        assert first_seed["users_created"] == 4
        assert first_seed["assignments_created"] >= 2
        second_seed = await seed_database(session)
        assert second_seed["users_created"] == 0
        assert second_seed["assignments_created"] == 0

    # 未携带 Token 访问受保护端点 -> 401
    unauth_me = await api_client.get("/api/v1/auth/me")
    assert unauth_me.status_code == 401

    # 错误密码登录 -> 401
    bad_login = await api_client.post(
        "/api/v1/auth/login",
        json={"username": "2023300057", "password": "wrong_password"},
    )
    assert bad_login.status_code == 401

    # 接口 1：原型体验教师 T2018042 与学生 2023300057 正常登录
    tea_login = await api_client.post(
        "/api/v1/auth/login",
        json={"username": "T2018042", "password": "123456"},
    )
    assert tea_login.status_code == 200
    tea_token = tea_login.json()["access_token"]
    assert tea_login.json()["user"]["display_name"] == "戴伟敏"
    assert tea_login.json()["user"]["role"] == "teacher"
    tea_headers = {"Authorization": f"Bearer {tea_token}"}

    stu_login = await api_client.post(
        "/api/v1/auth/login",
        json={"username": "2023300057", "password": "123456"},
    )
    assert stu_login.status_code == 200
    stu_token = stu_login.json()["access_token"]
    assert stu_login.json()["user"]["display_name"] == "郑俊杰"
    assert stu_login.json()["user"]["student_no"] == "2023300057"
    assert stu_login.json()["user"]["role"] == "student"
    stu_headers = {"Authorization": f"Bearer {stu_token}"}

    # 接口 2：GET /api/v1/auth/me
    me_resp = await api_client.get("/api/v1/auth/me", headers=stu_headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "2023300057"

    # 学生越权调用教师发题接口 -> 403
    stu_create_resp = await api_client.post(
        "/api/v1/teacher/assignments",
        headers=stu_headers,
        json=_sample_assignment_payload(),
    )
    assert stu_create_resp.status_code == 403

    # 接口 6：教师新建已发布作业 + 未发布草稿作业
    create_resp = await api_client.post(
        "/api/v1/teacher/assignments",
        headers=tea_headers,
        json=_sample_assignment_payload(),
    )
    assert create_resp.status_code == 201
    created_asg = create_resp.json()
    asg_id = created_asg["id"]
    assert len(created_asg["test_cases_config"]) == 3

    draft_resp = await api_client.post(
        "/api/v1/teacher/assignments",
        headers=tea_headers,
        json=_sample_assignment_payload(title="未发布草稿题", is_published=False),
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]

    # 接口 7：教师更新作业配置 (ai_pass_threshold -> 75.0)
    update_resp = await api_client.put(
        f"/api/v1/teacher/assignments/{asg_id}",
        headers=tea_headers,
        json=_sample_assignment_payload(
            title="二分查找目标元素下标（修订版）",
            ai_pass_threshold=75.0,
        ),
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["title"] == "二分查找目标元素下标（修订版）"
    assert update_resp.json()["ai_pass_threshold"] == 75.0

    # 学生越权更新作业 -> 403
    stu_update_resp = await api_client.put(
        f"/api/v1/teacher/assignments/{asg_id}",
        headers=stu_headers,
        json=_sample_assignment_payload(),
    )
    assert stu_update_resp.status_code == 403

    # 接口 3：教师可见未发布题，学生仅见已发布题且 deadline 均在 2026-12-20 之后
    tea_list = (await api_client.get("/api/v1/assignments", headers=tea_headers)).json()
    stu_list = (await api_client.get("/api/v1/assignments", headers=stu_headers)).json()
    assert any(item["id"] == draft_id for item in tea_list)
    assert all(item["id"] != draft_id for item in stu_list)

    cutoff = datetime(2026, 12, 20, 23, 59, 59, tzinfo=UTC)
    dated_items = [item for item in stu_list if item["deadline"] is not None]
    assert len(dated_items) >= 4
    for item in dated_items:
        dt = datetime.fromisoformat(item["deadline"].replace("Z", "+00:00"))
        assert dt > cutoff

    # 学生访问未发布作业详情 -> 404
    stu_draft_detail = await api_client.get(
        f"/api/v1/assignments/{draft_id}",
        headers=stu_headers,
    )
    assert stu_draft_detail.status_code == 404

    # 接口 4：学生拉取作业详情 —— 彻底剥离隐藏用例及隐藏 expected，教师端保留全量配置
    stu_detail_resp = await api_client.get(f"/api/v1/assignments/{asg_id}", headers=stu_headers)
    assert stu_detail_resp.status_code == 200
    stu_detail = stu_detail_resp.json()
    assert "test_cases_config" not in stu_detail
    assert stu_detail["hidden_case_count"] == 2
    assert len(stu_detail["public_test_cases"]) == 1
    assert stu_detail["public_test_cases"][0]["case_id"] == "TC_PUB_1"
    raw_stu_json = stu_detail_resp.text
    assert "TC_HID_1" not in raw_stu_json
    # 仅在业务载荷字段中断言隐藏值不外泄（排除随机 UUID / 时间戳造成的子串误报）
    excluded_keys = {"id", "teacher_id", "deadline"}
    stu_payload_json = json.dumps(
        {
            k: v
            for k, v in stu_detail.items()
            if k not in excluded_keys and not k.endswith("_at")
        },
        ensure_ascii=False,
    )
    assert "99" not in stu_payload_json
    assert "42" not in stu_payload_json

    tea_detail_resp = await api_client.get(f"/api/v1/assignments/{asg_id}", headers=tea_headers)
    assert tea_detail_resp.status_code == 200
    tea_detail = tea_detail_resp.json()
    assert len(tea_detail["test_cases_config"]) == 3


# ==============================================================================
# 3. 历史提交、Diff、报告脱敏、教师待审队列、终审行锁/409、排行榜与单题学情统计
# ==============================================================================


async def test_submissions_teacher_reviews_leaderboard_and_stats_end_to_end(
    api_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """端到端覆盖接口 5、8、11、12、13、14、15 的全流程状态流转、越权拦截、排行榜脱敏与学情统计。"""
    base_time = datetime(2027, 1, 10, 10, 0, 0, tzinfo=UTC)

    async with session_factory() as session:
        teacher = User(
            username="T2018042",
            display_name="戴伟敏",
            student_no=None,
            password_hash=hash_password("123456"),
            role=UserRole.TEACHER.value,
        )
        stu_a = User(
            username="2023300057",
            display_name="郑俊杰",
            student_no="2023300057",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        stu_b = User(
            username="2023300058",
            display_name="林晓宇",
            student_no="2023300058",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        stu_c = User(
            username="2023300059",
            display_name="陈佳豪",
            student_no="2023300059",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        stu_d = User(
            username="2023300060",
            display_name="周子涵",
            student_no="2023300060",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        stu_e = User(
            username="2023300061",
            display_name="吴思远",
            student_no="2023300061",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        session.add_all([teacher, stu_a, stu_b, stu_c, stu_d, stu_e])
        await session.flush()

        asg_spec = _sample_assignment_payload()
        asg = Assignment(
            teacher_id=teacher.id,
            title=asg_spec["title"],
            description_md=asg_spec["description_md"],
            language="python",
            starter_code=asg_spec["starter_code"],
            entry_signature=asg_spec["entry_signature"],
            rubric_config=asg_spec["rubric_config"],
            test_cases_config=asg_spec["test_cases_config"],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC),
            is_published=True,
        )
        session.add(asg)
        await session.flush()

        # 构造学生 A 的 3 个版本：v1(ai_rejected) -> v2(superseded) -> v3(pending_teacher)
        code_v1 = "def binary_search(nums, target):\n    return -1\n"
        code_v2 = "def binary_search(nums, target):\n    return nums.index(target)\n"
        code_v3 = (
            "def binary_search(nums, target):\n"
            "    lo, hi = 0, len(nums) - 1\n"
            "    while lo <= hi:\n"
            "        mid = (lo + hi) // 2\n"
            "        if nums[mid] == target:\n"
            "            return mid\n"
            "        if nums[mid] < target:\n"
            "            lo = mid + 1\n"
            "        else:\n"
            "            hi = mid - 1\n"
            "    return -1\n"
        )

        sub_a_v1 = Submission(
            assignment_id=asg.id,
            student_id=stu_a.id,
            version_no=1,
            filename="solution.py",
            source_code=code_v1,
            code_sha256=_sha256(code_v1),
            status=SubmissionStatus.AI_REJECTED.value,
            created_at=base_time,
            updated_at=base_time,
        )
        sub_a_v2 = Submission(
            assignment_id=asg.id,
            student_id=stu_a.id,
            version_no=2,
            filename="solution.py",
            source_code=code_v2,
            code_sha256=_sha256(code_v2),
            status=SubmissionStatus.SUPERSEDED.value,
            created_at=base_time + timedelta(minutes=5),
            updated_at=base_time + timedelta(minutes=10),
        )
        sub_a_v3 = Submission(
            assignment_id=asg.id,
            student_id=stu_a.id,
            version_no=3,
            filename="solution.py",
            source_code=code_v3,
            code_sha256=_sha256(code_v3),
            status=SubmissionStatus.PENDING_TEACHER.value,
            created_at=base_time + timedelta(minutes=10),
            updated_at=base_time + timedelta(minutes=10),
        )

        # 学生 B：v1 处于 pending_teacher（将先测试 returned，再模拟 v2 过审标 correct）
        sub_b_v1 = Submission(
            assignment_id=asg.id,
            student_id=stu_b.id,
            version_no=1,
            filename="solution.py",
            source_code=code_v2,
            code_sha256=_sha256(code_v2),
            status=SubmissionStatus.PENDING_TEACHER.value,
            created_at=base_time + timedelta(minutes=15),
            updated_at=base_time + timedelta(minutes=15),
        )

        # 学生 C：已是 correct (98 分，version_no=2)
        sub_c_v1 = Submission(
            assignment_id=asg.id,
            student_id=stu_c.id,
            version_no=1,
            filename="solution.py",
            source_code=code_v1,
            code_sha256=_sha256(code_v1),
            status=SubmissionStatus.AI_REJECTED.value,
            created_at=base_time + timedelta(minutes=1),
            updated_at=base_time + timedelta(minutes=1),
        )
        sub_c_v2 = Submission(
            assignment_id=asg.id,
            student_id=stu_c.id,
            version_no=2,
            filename="solution.py",
            source_code=code_v3,
            code_sha256=_sha256(code_v3),
            status=SubmissionStatus.CORRECT.value,
            created_at=base_time + timedelta(minutes=2),
            updated_at=base_time + timedelta(minutes=3),
        )

        # 学生 D：最新提交为 ai_rejected（失败在 TC_HID_1 与 TC_HID_2），stu_e 完全未提交
        sub_d_v1 = Submission(
            assignment_id=asg.id,
            student_id=stu_d.id,
            version_no=1,
            filename="solution.py",
            source_code=code_v1,
            code_sha256=_sha256(code_v1),
            status=SubmissionStatus.AI_REJECTED.value,
            created_at=base_time + timedelta(minutes=20),
            updated_at=base_time + timedelta(minutes=20),
        )

        session.add_all(
            [sub_a_v1, sub_a_v2, sub_a_v3, sub_b_v1, sub_c_v1, sub_c_v2, sub_d_v1]
        )
        await session.flush()

        # 为各提交绑定 ReviewReport（刻意在 sub_a_v3 中放入未脱敏隐藏字段以验证二次纵深脱敏）
        rep_a_v3 = ReviewReport(
            submission_id=sub_a_v3.id,
            model_name="deepseek-chat",
            ai_score=92.0,
            passed_ai_gate=True,
            test_pass_rate=1.0,
            public_passed_count=1,
            public_total_count=1,
            hidden_passed_count=2,
            hidden_total_count=2,
            rubric_scores=[
                {"item_id": "correctness", "title": "功能正确性", "awarded_score": 55.0},
                {"item_id": "boundary", "title": "边界健壮性", "awarded_score": 37.0},
            ],
            annotations=[],
            tool_evidence={
                "static": {"language": "python", "syntax_valid": True},
                "tests": {
                    "ok": True,
                    "status": "ok",
                    "exit_code": 0,
                    "case_results": [
                        {
                            "case_id": "TC_PUB_1",
                            "is_public": True,
                            "passed": True,
                            "input": [[1, 3, 5, 7], 5],
                            "expected": 2,
                            "actual": 2,
                            "error": None,
                        },
                        {
                            "case_id": "TC_HID_1",
                            "is_public": False,
                            "passed": True,
                            "input": [[], 99],
                            "expected": -1,
                            "actual": -1,
                            "error": None,
                        },
                        {
                            "case_id": "TC_HID_2",
                            "is_public": False,
                            "passed": True,
                            "input": [[42], 42],
                            "expected": 0,
                            "actual": 0,
                            "error": None,
                        },
                    ],
                },
            },
            guardrail_audit={"l1_l2_triggered": False},
            summary_markdown="整体二分边界闭区间控制准确。",
        )
        rep_b_v1 = ReviewReport(
            submission_id=sub_b_v1.id,
            model_name="deepseek-chat",
            ai_score=65.0,
            passed_ai_gate=True,
            test_pass_rate=0.333,
            public_passed_count=1,
            public_total_count=1,
            hidden_passed_count=0,
            hidden_total_count=2,
            tool_evidence={
                "static": {"language": "python", "syntax_valid": True},
                "tests": {
                    "ok": True,
                    "status": "ok",
                    "exit_code": 0,
                    "case_results": [
                        {"case_id": "TC_PUB_1", "is_public": True, "passed": True},
                        {"case_id": "TC_HID_1", "is_public": False, "passed": False},
                        {"case_id": "TC_HID_2", "is_public": False, "passed": False},
                    ],
                },
            },
            summary_markdown="未采用二分查找且未处理未命中异常。",
        )
        rep_c_v2 = ReviewReport(
            submission_id=sub_c_v2.id,
            model_name="deepseek-chat",
            ai_score=96.0,
            passed_ai_gate=True,
            test_pass_rate=1.0,
            public_passed_count=1,
            public_total_count=1,
            hidden_passed_count=2,
            hidden_total_count=2,
            tool_evidence={
                "static": {"language": "python", "syntax_valid": True},
                "tests": {
                    "ok": True,
                    "status": "ok",
                    "exit_code": 0,
                    "case_results": [
                        {"case_id": "TC_PUB_1", "is_public": True, "passed": True},
                        {"case_id": "TC_HID_1", "is_public": False, "passed": True},
                        {"case_id": "TC_HID_2", "is_public": False, "passed": True},
                    ],
                },
            },
            summary_markdown="实现优秀。",
        )
        rep_d_v1 = ReviewReport(
            submission_id=sub_d_v1.id,
            model_name="deepseek-chat",
            ai_score=35.0,
            passed_ai_gate=False,
            test_pass_rate=0.0,
            public_passed_count=0,
            public_total_count=1,
            hidden_passed_count=0,
            hidden_total_count=2,
            tool_evidence={
                "static": {"language": "python", "syntax_valid": True},
                "tests": {
                    "ok": True,
                    "status": "ok",
                    "exit_code": 0,
                    "case_results": [
                        {"case_id": "TC_PUB_1", "is_public": True, "passed": False},
                        {"case_id": "TC_HID_1", "is_public": False, "passed": False},
                        {"case_id": "TC_HID_2", "is_public": False, "passed": True},
                    ],
                },
            },
            summary_markdown="尚未实现核心二分逻辑。",
        )
        tr_c_v2 = TeacherReview(
            submission_id=sub_c_v2.id,
            teacher_id=teacher.id,
            decision=TeacherDecision.CORRECT.value,
            final_score=98.0,
            teacher_comment="满分标准解法",
            reviewed_at=base_time + timedelta(minutes=3),
        )
        session.add_all([rep_a_v3, rep_b_v1, rep_c_v2, rep_d_v1, tr_c_v2])
        await session.commit()

    tea_h = _auth_headers(teacher)
    stu_a_h = _auth_headers(stu_a)
    stu_b_h = _auth_headers(stu_b)
    stu_d_h = _auth_headers(stu_d)

    # ---------- 接口 11：GET /api/v1/assignments/{id}/submissions/mine ----------
    tea_mine = await api_client.get(
        f"/api/v1/assignments/{asg.id}/submissions/mine",
        headers=tea_h,
    )
    assert tea_mine.status_code == 403

    mine_resp = await api_client.get(
        f"/api/v1/assignments/{asg.id}/submissions/mine",
        headers=stu_a_h,
    )
    assert mine_resp.status_code == 200
    mine_items = mine_resp.json()
    assert [x["version_no"] for x in mine_items] == [3, 2, 1]
    assert mine_items[0]["status"] == "pending_teacher"
    assert mine_items[1]["status"] == "superseded"

    # ---------- 接口 12：GET /api/v1/submissions/diff ----------
    diff_forbid = await api_client.get(
        "/api/v1/submissions/diff",
        params={"base_id": str(sub_a_v1.id), "target_id": str(sub_a_v3.id)},
        headers=stu_b_h,
    )
    assert diff_forbid.status_code == 403

    diff_stu_ok = await api_client.get(
        "/api/v1/submissions/diff",
        params={"base_id": str(sub_a_v1.id), "target_id": str(sub_a_v3.id)},
        headers=stu_a_h,
    )
    assert diff_stu_ok.status_code == 200
    assert "--- v1/solution.py" in diff_stu_ok.json()["unified_diff"]
    assert "+++ v3/solution.py" in diff_stu_ok.json()["unified_diff"]

    diff_tea_ok = await api_client.get(
        "/api/v1/submissions/diff",
        params={"base_id": str(sub_a_v1.id), "target_id": str(sub_a_v3.id)},
        headers=tea_h,
    )
    assert diff_tea_ok.status_code == 200

    # ---------- 接口 13：GET /submissions/{id}/report（越权 403 + 隐藏用例脱敏） ----------
    rep_forbid = await api_client.get(
        f"/api/v1/submissions/{sub_a_v3.id}/report",
        headers=stu_b_h,
    )
    assert rep_forbid.status_code == 403

    rep_stu_resp = await api_client.get(
        f"/api/v1/submissions/{sub_a_v3.id}/report",
        headers=stu_a_h,
    )
    assert rep_stu_resp.status_code == 200
    rep_stu_data = rep_stu_resp.json()
    assert rep_stu_data["viewer_role"] == "student"
    assert "test_pass_rate" not in rep_stu_data
    assert "hidden_passed_count" not in rep_stu_data
    assert "hidden_total_count" not in rep_stu_data
    assert rep_stu_data["hidden_test_status"] == "all_passed"
    assert "TC_HID_1" not in rep_stu_resp.text
    assert "TC_HID_2" not in rep_stu_resp.text
    pub_cases_stu = rep_stu_data["tool_evidence"]["tests"]["public_case_results"]
    assert len(pub_cases_stu) == 1
    assert pub_cases_stu[0]["expected"] == 2

    # 教师查询同一报告：保留完整隐藏用例明细与精确计数
    rep_tea_resp = await api_client.get(
        f"/api/v1/submissions/{sub_a_v3.id}/report",
        headers=tea_h,
    )
    assert rep_tea_resp.status_code == 200
    rep_tea_data = rep_tea_resp.json()
    assert rep_tea_data["viewer_role"] == "teacher"
    assert rep_tea_data["hidden_passed_count"] == 2
    assert rep_tea_data["hidden_total_count"] == 2
    assert rep_tea_data["test_pass_rate"] == pytest.approx(1.0)
    assert len(rep_tea_data["tool_evidence"]["tests"]["case_results"]) == 3

    # ---------- 接口 14：GET /teacher/reviews/queue（排除 superseded） ----------
    stu_queue_forbid = await api_client.get("/api/v1/teacher/reviews/queue", headers=stu_a_h)
    assert stu_queue_forbid.status_code == 403

    queue_resp = await api_client.get(
        "/api/v1/teacher/reviews/queue",
        params={"assignment_id": str(asg.id), "page": 1, "page_size": 10},
        headers=tea_h,
    )
    assert queue_resp.status_code == 200
    q_data = queue_resp.json()
    assert q_data["total"] == 2
    assert q_data["pending_total_count"] == 2
    queued_sub_ids = [item["submission_id"] for item in q_data["items"]]
    assert queued_sub_ids == [str(sub_a_v3.id), str(sub_b_v1.id)]
    assert str(sub_a_v2.id) not in queued_sub_ids
    assert q_data["items"][0]["prev_submission_id"] == str(sub_a_v2.id)

    # ---------- 接口 15：POST /api/v1/teacher/reviews/{id}（行锁终审与 409 冲突保护） ----------
    stu_review_forbid = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_a_v3.id}",
        headers=stu_a_h,
        json={"decision": "correct", "final_score": 95.0, "teacher_comment": "hack"},
    )
    assert stu_review_forbid.status_code == 403

    # 对已被 superseded 的旧版本发起终审 -> 409 Conflict
    superseded_conflict = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_a_v2.id}",
        headers=tea_h,
        json={"decision": "correct", "final_score": 90.0, "teacher_comment": "过期旧版"},
    )
    assert superseded_conflict.status_code == 409

    # 教师退回学生 B 的 v1 (returned)
    ret_resp = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_b_v1.id}",
        headers=tea_h,
        json={
            "decision": "returned",
            "teacher_comment": "请改用二分查找并妥善处理空数组与未命中情形",
        },
    )
    assert ret_resp.status_code == 200
    assert ret_resp.json()["status"] == "returned"
    assert ret_resp.json()["final_score"] is None

    # 对已 returned 的提交重复终审 -> 409 Conflict
    repeat_ret_conflict = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_b_v1.id}",
        headers=tea_h,
        json={"decision": "returned", "teacher_comment": "重复提交终审"},
    )
    assert repeat_ret_conflict.status_code == 409

    # 教师通过学生 A 的 v3 (correct, 95 分)
    approve_a_resp = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_a_v3.id}",
        headers=tea_h,
        json={
            "decision": "correct",
            "final_score": 95.0,
            "teacher_comment": "二分循环不变量清晰，准予通过",
        },
    )
    assert approve_a_resp.status_code == 200
    assert approve_a_resp.json()["status"] == "correct"
    assert approve_a_resp.json()["final_score"] == 95.0

    # 对已 correct 的提交重复终审 -> 409 Conflict
    repeat_corr_conflict = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_a_v3.id}",
        headers=tea_h,
        json={"decision": "correct", "final_score": 95.0, "teacher_comment": "重复终审"},
    )
    assert repeat_corr_conflict.status_code == 409

    # 模拟学生 B 修改后提交 v2 过审且教师更晚核定同分 95 分（用于验证同分按 reviewed_at ASC 排序）
    async with session_factory() as session:
        sub_b_v2 = Submission(
            assignment_id=asg.id,
            student_id=stu_b.id,
            version_no=2,
            filename="solution.py",
            source_code=code_v3,
            code_sha256=_sha256(code_v3),
            status=SubmissionStatus.PENDING_TEACHER.value,
            created_at=base_time + timedelta(minutes=30),
            updated_at=base_time + timedelta(minutes=30),
        )
        session.add(sub_b_v2)
        await session.flush()
        rep_b_v2 = ReviewReport(
            submission_id=sub_b_v2.id,
            model_name="deepseek-chat",
            ai_score=90.0,
            passed_ai_gate=True,
            test_pass_rate=0.667,
            public_passed_count=1,
            public_total_count=1,
            hidden_passed_count=1,
            hidden_total_count=2,
            tool_evidence={
                "static": {"language": "python", "syntax_valid": True},
                "tests": {
                    "ok": True,
                    "status": "ok",
                    "exit_code": 0,
                    "case_results": [
                        {"case_id": "TC_PUB_1", "is_public": True, "passed": True},
                        {"case_id": "TC_HID_1", "is_public": False, "passed": False},
                        {"case_id": "TC_HID_2", "is_public": False, "passed": True},
                    ],
                },
            },
            summary_markdown="主体通过，空数组仍有瑕疵。",
        )
        session.add(rep_b_v2)
        await session.commit()
        sub_b_v2_id: UUID = sub_b_v2.id

    await asyncio.sleep(0.02)
    approve_b_resp = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_b_v2_id}",
        headers=tea_h,
        json={"decision": "correct", "final_score": 95.0, "teacher_comment": "二次修改通过"},
    )
    assert approve_b_resp.status_code == 200

    # ---------- 接口 5：GET /api/v1/assignments/{id}/leaderboard ----------
    # 预期榜单：1. 陈佳豪(98) -> 2. 郑俊杰(95, 早审) -> 3. 林晓宇(95, 晚审)；周子涵不上榜
    lb_stu_a = (
        await api_client.get(f"/api/v1/assignments/{asg.id}/leaderboard", headers=stu_a_h)
    ).json()
    assert lb_stu_a["passed_count"] == 3
    assert lb_stu_a["participant_count"] == 4
    assert lb_stu_a["my_rank"] == 2
    assert lb_stu_a["my_final_score"] == 95.0
    entries = lb_stu_a["top_entries"]
    assert len(entries) == 3

    # 第 1 名（非本人 -> 脱敏为 陈** / 2023****59）
    assert entries[0]["rank_no"] == 1
    assert entries[0]["masked_display_name"] == "陈**"
    assert entries[0]["masked_student_no"] == "2023****59"
    assert entries[0]["final_score"] == 98.0
    assert entries[0]["is_me"] is False

    # 第 2 名（本人 -> 保留原名 郑俊杰 / 2023300057）
    assert entries[1]["rank_no"] == 2
    assert entries[1]["masked_display_name"] == "郑俊杰"
    assert entries[1]["masked_student_no"] == "2023300057"
    assert entries[1]["final_score"] == 95.0
    assert entries[1]["submit_attempts"] == 3
    assert entries[1]["is_me"] is True

    # 第 3 名（非本人 -> 脱敏为 林** / 2023****58）
    assert entries[2]["rank_no"] == 3
    assert entries[2]["masked_display_name"] == "林**"
    assert entries[2]["masked_student_no"] == "2023****58"
    assert entries[2]["final_score"] == 95.0
    assert entries[2]["is_me"] is False

    # 未过审学生 D 查询排行榜 -> my_rank 为 None，且本人也被脱敏展示他人为 郑** / 2023****57
    lb_stu_d = (
        await api_client.get(f"/api/v1/assignments/{asg.id}/leaderboard", headers=stu_d_h)
    ).json()
    assert lb_stu_d["my_rank"] is None
    assert lb_stu_d["my_final_score"] is None
    assert "暂未通过教师终审" in lb_stu_d["my_status_hint"]
    assert lb_stu_d["top_entries"][1]["masked_display_name"] == "郑**"
    assert lb_stu_d["top_entries"][1]["masked_student_no"] == "2023****57"

    # ---------- 接口 8：GET /api/v1/teacher/assignments/{id}/stats ----------
    stu_stats_forbid = await api_client.get(
        f"/api/v1/teacher/assignments/{asg.id}/stats",
        headers=stu_a_h,
    )
    assert stu_stats_forbid.status_code == 403

    stats_resp = await api_client.get(
        f"/api/v1/teacher/assignments/{asg.id}/stats",
        headers=tea_h,
    )
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    # 全班 5 名学生：4 人已提交(0.8)，3 人终审 correct(0.75)，3 人过 AI 门槛(0.75)
    assert stats["total_students"] == 5
    assert stats["submitted_students"] == 4
    assert stats["submission_rate"] == pytest.approx(0.8)
    assert stats["correct_students"] == 3
    assert stats["correct_rate"] == pytest.approx(0.75)
    assert stats["ai_passed_students"] == 3
    assert stats["ai_pass_rate"] == pytest.approx(0.75)
    assert stats["avg_correct_score"] == pytest.approx(96.0)
    assert stats["avg_attempts_per_participant"] == pytest.approx(2.0)  # (3+2+2+1)/4 = 2.0

    dist = stats["status_distribution"]
    assert dist["correct"] == 3
    assert dist["ai_rejected"] == 1
    assert dist["unsubmitted"] == 1

    # 高频失败用例 Top 3：最新提交中 TC_HID_1 失败 2 次，TC_PUB_1 失败 1 次
    top_failed = stats["top_failed_cases"]
    assert len(top_failed) == 2
    assert top_failed[0]["case_id"] == "TC_HID_1"
    assert top_failed[0]["fail_count"] == 2
    assert top_failed[0]["is_public"] is False
    assert top_failed[1]["case_id"] == "TC_PUB_1"
    assert top_failed[1]["fail_count"] == 1
    assert top_failed[1]["is_public"] is True

    # 测试 status 与 keyword 筛选学生明细
    filtered_unsub = (
        await api_client.get(
            f"/api/v1/teacher/assignments/{asg.id}/stats",
            params={"status": "unsubmitted"},
            headers=tea_h,
        )
    ).json()
    assert len(filtered_unsub["students"]) == 1
    assert filtered_unsub["students"][0]["student_no"] == "2023300061"
    assert filtered_unsub["total_students"] == 5  # 顶层全班 KPI 不因明细筛选失真

    filtered_kw = (
        await api_client.get(
            f"/api/v1/teacher/assignments/{asg.id}/stats",
            params={"status": "correct", "keyword": "郑俊杰"},
            headers=tea_h,
        )
    ).json()
    assert len(filtered_kw["students"]) == 1
    assert filtered_kw["students"][0]["student_no"] == "2023300057"


async def test_leaderboard_top_10_truncation_with_my_rank_beyond_top_10(
    api_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """超过 10 名学生 correct 时，榜单仅返 Top 10，第 12 名学生仍返回 my_rank=12。"""
    base_time = datetime(2027, 2, 1, 9, 0, 0, tzinfo=UTC)
    code = "def binary_search(nums, target):\n    return 0\n"
    sha = _sha256(code)

    async with session_factory() as session:
        teacher = User(
            username="T_TOP10",
            display_name="戴伟敏",
            student_no=None,
            password_hash=hash_password("123456"),
            role=UserRole.TEACHER.value,
        )
        session.add(teacher)
        await session.flush()

        asg_spec = _sample_assignment_payload()
        asg = Assignment(
            teacher_id=teacher.id,
            title="Top10截断验证题",
            description_md=asg_spec["description_md"],
            language="python",
            starter_code=asg_spec["starter_code"],
            entry_signature=asg_spec["entry_signature"],
            rubric_config=asg_spec["rubric_config"],
            test_cases_config=asg_spec["test_cases_config"],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC),
            is_published=True,
        )
        session.add(asg)
        await session.flush()

        stu_12: User | None = None
        for i in range(1, 13):
            stu = User(
                username=f"20233900{i:02d}",
                display_name=f"学生{i:02d}",
                student_no=f"20233900{i:02d}",
                password_hash=hash_password("123456"),
                role=UserRole.STUDENT.value,
            )
            session.add(stu)
            await session.flush()
            if i == 12:
                stu_12 = stu

            sub = Submission(
                assignment_id=asg.id,
                student_id=stu.id,
                version_no=1,
                filename="solution.py",
                source_code=code,
                code_sha256=sha,
                status=SubmissionStatus.CORRECT.value,
                created_at=base_time + timedelta(minutes=i),
                updated_at=base_time + timedelta(minutes=i),
            )
            session.add(sub)
            await session.flush()

            tr = TeacherReview(
                submission_id=sub.id,
                teacher_id=teacher.id,
                decision=TeacherDecision.CORRECT.value,
                final_score=float(100 - i),
                teacher_comment="ok",
                reviewed_at=base_time + timedelta(minutes=i),
            )
            session.add(tr)

        await session.commit()

    assert stu_12 is not None
    resp = await api_client.get(
        f"/api/v1/assignments/{asg.id}/leaderboard",
        headers=_auth_headers(stu_12),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["passed_count"] == 12
    assert len(body["top_entries"]) == 10
    assert body["my_rank"] == 12
    assert body["my_final_score"] == 88.0


# ==============================================================================
# 4. 双教师双作业归属隔离（越权拦截）与非开发环境演示账号保护测试
# ==============================================================================


async def test_two_teachers_two_assignments_ownership_isolation(
    api_client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """两个教师、两个作业的完整越权测试，同时保留学生/教师角色隔离断言。"""
    base_time = datetime(2027, 2, 1, 9, 0, 0, tzinfo=UTC)

    async with session_factory() as session:
        # 非 development 环境下 seed_database 必须拒绝创建演示账号
        with pytest.raises(RuntimeError, match="APP_ENV=development"):
            await seed_database(session, app_env="production")

        teacher_1 = User(
            username="T_OWNER_1",
            display_name="张老师",
            student_no=None,
            password_hash=hash_password("TeacherPass1!"),
            role=UserRole.TEACHER.value,
        )
        teacher_2 = User(
            username="T_OWNER_2",
            display_name="李老师",
            student_no=None,
            password_hash=hash_password("TeacherPass2!"),
            role=UserRole.TEACHER.value,
        )
        student = User(
            username="2023309901",
            display_name="王同学",
            student_no="2023309901",
            password_hash=hash_password("StudentPass1!"),
            role=UserRole.STUDENT.value,
        )
        session.add_all([teacher_1, teacher_2, student])
        await session.flush()

        spec_1 = _sample_assignment_payload(title="教师1的作业：数组去重")
        asg_1 = Assignment(
            teacher_id=teacher_1.id,
            title=spec_1["title"],
            description_md=spec_1["description_md"],
            language="python",
            starter_code=spec_1["starter_code"],
            entry_signature=spec_1["entry_signature"],
            rubric_config=spec_1["rubric_config"],
            test_cases_config=spec_1["test_cases_config"],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC),
            is_published=True,
        )
        spec_2 = _sample_assignment_payload(title="教师2的作业：链表反转")
        asg_2 = Assignment(
            teacher_id=teacher_2.id,
            title=spec_2["title"],
            description_md=spec_2["description_md"],
            language="python",
            starter_code=spec_2["starter_code"],
            entry_signature=spec_2["entry_signature"],
            rubric_config=spec_2["rubric_config"],
            test_cases_config=spec_2["test_cases_config"],
            ai_pass_threshold=70.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC),
            is_published=True,
        )
        session.add_all([asg_1, asg_2])
        await session.flush()

        code_a1_v1 = "def binary_search(nums, target):\n    return -1\n"
        code_a1_v2 = "def binary_search(nums, target):\n    return 0\n"
        code_a2_v1 = "def binary_search(nums, target):\n    return 2\n"

        sub_a1_v1 = Submission(
            assignment_id=asg_1.id,
            student_id=student.id,
            version_no=1,
            filename="solution.py",
            source_code=code_a1_v1,
            code_sha256=_sha256(code_a1_v1),
            status=SubmissionStatus.AI_REJECTED.value,
            created_at=base_time,
            updated_at=base_time,
        )
        sub_a1_v2 = Submission(
            assignment_id=asg_1.id,
            student_id=student.id,
            version_no=2,
            filename="solution.py",
            source_code=code_a1_v2,
            code_sha256=_sha256(code_a1_v2),
            status=SubmissionStatus.PENDING_TEACHER.value,
            created_at=base_time + timedelta(minutes=5),
            updated_at=base_time + timedelta(minutes=5),
        )
        sub_a2_v1 = Submission(
            assignment_id=asg_2.id,
            student_id=student.id,
            version_no=1,
            filename="solution.py",
            source_code=code_a2_v1,
            code_sha256=_sha256(code_a2_v1),
            status=SubmissionStatus.PENDING_TEACHER.value,
            created_at=base_time + timedelta(minutes=10),
            updated_at=base_time + timedelta(minutes=10),
        )
        session.add_all([sub_a1_v1, sub_a1_v2, sub_a2_v1])
        await session.flush()

        for sub_obj, score in ((sub_a1_v1, 45.0), (sub_a1_v2, 82.0), (sub_a2_v1, 88.0)):
            session.add(
                ReviewReport(
                    submission_id=sub_obj.id,
                    model_name="deepseek-chat",
                    ai_score=score,
                    passed_ai_gate=score >= 60.0,
                    test_pass_rate=1.0 if score >= 60.0 else 0.0,
                    public_passed_count=1 if score >= 60.0 else 0,
                    public_total_count=1,
                    hidden_passed_count=2 if score >= 60.0 else 0,
                    hidden_total_count=2,
                    rubric_scores=[],
                    annotations=[],
                    tool_evidence={"static": {}, "tests": {"case_results": []}},
                    guardrail_audit={},
                    summary_markdown="评审总结",
                    short_circuited=False,
                    signature_gated=False,
                    is_degraded=False,
                    total_tokens=100,
                    latency_ms=300,
                )
            )

        await session.commit()

    t1_headers = _auth_headers(teacher_1)
    t2_headers = _auth_headers(teacher_2)
    stu_headers = _auth_headers(student)

    # 1) 作业列表与详情归属隔离
    t1_list = (await api_client.get("/api/v1/assignments", headers=t1_headers)).json()
    t2_list = (await api_client.get("/api/v1/assignments", headers=t2_headers)).json()
    stu_list = (await api_client.get("/api/v1/assignments", headers=stu_headers)).json()
    assert [a["id"] for a in t1_list] == [str(asg_1.id)]
    assert [a["id"] for a in t2_list] == [str(asg_2.id)]
    assert {a["id"] for a in stu_list} == {str(asg_1.id), str(asg_2.id)}

    assert (
        await api_client.get(f"/api/v1/assignments/{asg_2.id}", headers=t1_headers)
    ).status_code == 403
    assert (
        await api_client.get(f"/api/v1/assignments/{asg_1.id}", headers=t2_headers)
    ).status_code == 403
    assert (
        await api_client.get(f"/api/v1/assignments/{asg_1.id}", headers=t1_headers)
    ).status_code == 200

    # 2) 更新作业归属校验（含学生角色 403 校验）
    assert (
        await api_client.put(
            f"/api/v1/teacher/assignments/{asg_2.id}",
            headers=t1_headers,
            json=_sample_assignment_payload(title="越权篡改标题"),
        )
    ).status_code == 403
    assert (
        await api_client.put(
            f"/api/v1/teacher/assignments/{asg_1.id}",
            headers=stu_headers,
            json=_sample_assignment_payload(title="学生越权篡改"),
        )
    ).status_code == 403
    ok_update = await api_client.put(
        f"/api/v1/teacher/assignments/{asg_2.id}",
        headers=t2_headers,
        json=_sample_assignment_payload(title="教师2本人修订标题", ai_pass_threshold=72.0),
    )
    assert ok_update.status_code == 200
    assert ok_update.json()["title"] == "教师2本人修订标题"

    # 3) 单题学情统计归属校验（含学生角色 403 校验）
    assert (
        await api_client.get(
            f"/api/v1/teacher/assignments/{asg_2.id}/stats",
            headers=t1_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/teacher/assignments/{asg_1.id}/stats",
            headers=t2_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/teacher/assignments/{asg_1.id}/stats",
            headers=stu_headers,
        )
    ).status_code == 403
    t1_stats = await api_client.get(
        f"/api/v1/teacher/assignments/{asg_1.id}/stats",
        headers=t1_headers,
    )
    assert t1_stats.status_code == 200
    assert t1_stats.json()["assignment_id"] == str(asg_1.id)

    # 4) 教师待审队列归属过滤与指定作业越权拦截（含学生角色 403 校验）
    assert (
        await api_client.get("/api/v1/teacher/reviews/queue", headers=stu_headers)
    ).status_code == 403

    t1_queue_resp = await api_client.get("/api/v1/teacher/reviews/queue", headers=t1_headers)
    assert t1_queue_resp.status_code == 200
    t1_queue = t1_queue_resp.json()
    assert t1_queue["total"] == 1
    assert t1_queue["pending_total_count"] == 1
    assert [item["submission_id"] for item in t1_queue["items"]] == [str(sub_a1_v2.id)]

    t2_queue_resp = await api_client.get("/api/v1/teacher/reviews/queue", headers=t2_headers)
    assert t2_queue_resp.status_code == 200
    t2_queue = t2_queue_resp.json()
    assert t2_queue["total"] == 1
    assert t2_queue["pending_total_count"] == 1
    assert [item["submission_id"] for item in t2_queue["items"]] == [str(sub_a2_v1.id)]

    # 跨教师指定 assignment_id 查询队列 -> 403
    assert (
        await api_client.get(
            f"/api/v1/teacher/reviews/queue?assignment_id={asg_2.id}",
            headers=t1_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/teacher/reviews/queue?assignment_id={asg_1.id}",
            headers=t2_headers,
        )
    ).status_code == 403

    # 5) 教师提交终审归属校验（含学生角色 403 校验）
    assert (
        await api_client.post(
            f"/api/v1/teacher/reviews/{sub_a2_v1.id}",
            headers=t1_headers,
            json={"decision": "correct", "final_score": 95.0, "teacher_comment": "越权终审"},
        )
    ).status_code == 403
    assert (
        await api_client.post(
            f"/api/v1/teacher/reviews/{sub_a1_v2.id}",
            headers=stu_headers,
            json={"decision": "correct", "final_score": 95.0, "teacher_comment": "学生越权"},
        )
    ).status_code == 403

    # 归属教师本人终审应当成功
    t2_decide = await api_client.post(
        f"/api/v1/teacher/reviews/{sub_a2_v1.id}",
        headers=t2_headers,
        json={"decision": "correct", "final_score": 92.0, "teacher_comment": "归属教师通过"},
    )
    assert t2_decide.status_code == 200
    assert t2_decide.json()["status"] == "correct"

    # 6) 评审报告与版本 Diff 跨教师越权拦截
    assert (
        await api_client.get(
            f"/api/v1/submissions/{sub_a2_v1.id}/report",
            headers=t1_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/submissions/{sub_a2_v1.id}/report",
            headers=t2_headers,
        )
    ).status_code == 200
    assert (
        await api_client.get(
            f"/api/v1/submissions/diff?base_id={sub_a1_v1.id}&target_id={sub_a1_v2.id}",
            headers=t2_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/submissions/diff?base_id={sub_a1_v1.id}&target_id={sub_a1_v2.id}",
            headers=t1_headers,
        )
    ).status_code == 200

    # 7) 排行榜跨教师归属校验（归属教师与学生可见，其他教师返回 403）
    assert (
        await api_client.get(
            f"/api/v1/assignments/{asg_2.id}/leaderboard",
            headers=t1_headers,
        )
    ).status_code == 403
    assert (
        await api_client.get(
            f"/api/v1/assignments/{asg_2.id}/leaderboard",
            headers=t2_headers,
        )
    ).status_code == 200
    assert (
        await api_client.get(
            f"/api/v1/assignments/{asg_2.id}/leaderboard",
            headers=stu_headers,
        )
    ).status_code == 200
