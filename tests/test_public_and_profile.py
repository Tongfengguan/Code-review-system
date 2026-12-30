"""公开题目列表（/problems/public）与个人中心（/profile/*）全链路集成测试。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import BACKEND_DIR, settings
from app.core.database import get_db_session, get_db_session_factory
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import Assignment, ReviewReport, Submission, TeacherReview, User
from app.schemas.enums import SubmissionStatus, TeacherDecision, UserRole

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
        raise RuntimeError("无法连接 PostgreSQL 16 实例")

    try:
        exists = await admin_conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            TEST_DB_NAME,
        )
        if not exists:
            await admin_conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin_conn.close()


def _run_alembic_upgrade(db_url: str) -> None:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.fixture
async def profile_api_env() -> AsyncGenerator[dict[str, Any], None]:
    await _ensure_test_db()
    await asyncio.to_thread(_run_alembic_upgrade, TEST_DATABASE_URL)

    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    now = datetime.now(UTC)
    async with session_factory() as session:
        t1 = User(
            username="prof_teacher_1",
            display_name="陈老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        t2 = User(
            username="prof_teacher_2",
            display_name="林老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        s1 = User(
            username="prof_stu_1",
            display_name="周同学",
            student_no="20231001",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        session.add_all([t1, t2, s1])
        await session.flush()

        # 3 道已发布公开题 + 1 道草稿（不应出现在公开题库与学生个人中心）
        asg_py_passed = Assignment(
            teacher_id=t1.id,
            title="1. 二分查找定位",
            description_md="实现二分查找",
            language="python",
            starter_code="def search(nums, target):\n    return -1\n",
            entry_signature={"name": "search", "required_args": 2, "total_args": 2},
            rubric_config=[
                {"item_id": "core", "title": "正确性", "max_score": 100, "criteria": "全部通过"}
            ],
            test_cases_config=[
                {
                    "case_id": "pub_1",
                    "is_public": True,
                    "input": [[1, 2, 3], 2],
                    "expected": 1,
                },
                {
                    "case_id": "hid_1",
                    "is_public": False,
                    "input": [[1, 2, 3], 9],
                    "expected": -1,
                },
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=now + timedelta(days=5),
            is_published=True,
        )
        asg_cpp_failed = Assignment(
            teacher_id=t2.id,
            title="2. 区间和查询",
            description_md="前缀和求区间和",
            language="cpp",
            starter_code="#include <iostream>\nint main(){return 0;}\n",
            entry_signature={},
            rubric_config=[
                {"item_id": "core", "title": "正确性", "max_score": 100, "criteria": "全部通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": "1 2\n", "expected": "3\n"},
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=now + timedelta(days=2),
            is_published=True,
        )
        asg_c_unsubmitted = Assignment(
            teacher_id=t1.id,
            title="3. 链表反转",
            description_md="C 语言反转链表",
            language="c",
            starter_code="#include <stdio.h>\nint main(){return 0;}\n",
            entry_signature={},
            rubric_config=[
                {"item_id": "core", "title": "正确性", "max_score": 100, "criteria": "全部通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": "1\n", "expected": "1\n"},
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=None,
            is_published=True,
        )
        asg_draft = Assignment(
            teacher_id=t1.id,
            title="草稿题（未发布）",
            description_md="draft",
            language="python",
            starter_code="def f(x):\n    return x\n",
            entry_signature={"name": "f", "required_args": 1, "total_args": 1},
            rubric_config=[
                {"item_id": "core", "title": "正确性", "max_score": 100, "criteria": "全部通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1], "expected": 1},
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            policy_level="strict_socratic",
            deadline=now + timedelta(days=10),
            is_published=False,
        )
        session.add_all([asg_py_passed, asg_cpp_failed, asg_c_unsubmitted, asg_draft])
        await session.flush()

        # s1 提交记录：题 1 通过（终审 95 分），题 2 未通过（ai_rejected 45 分）
        sub1 = Submission(
            assignment_id=asg_py_passed.id,
            student_id=s1.id,
            version_no=1,
            filename="solution.py",
            source_code="def search(nums, target):\n    return 1\n",
            code_sha256="1" * 64,
            status=SubmissionStatus.CORRECT.value,
            created_at=now - timedelta(hours=2),
        )
        sub2 = Submission(
            assignment_id=asg_cpp_failed.id,
            student_id=s1.id,
            version_no=1,
            filename="main.cpp",
            source_code="int main(){return 0;}",
            code_sha256="2" * 64,
            status=SubmissionStatus.AI_REJECTED.value,
            created_at=now - timedelta(hours=1),
        )
        session.add_all([sub1, sub2])
        await session.flush()

        rep1 = ReviewReport(
            submission_id=sub1.id,
            model_name="deepseek-chat",
            ai_score=92.0,
            passed_ai_gate=True,
            test_pass_rate=1.0,
            public_passed_count=1,
            public_total_count=1,
            hidden_passed_count=1,
            hidden_total_count=1,
            rubric_scores=[],
            annotations=[],
            summary_markdown="不错",
            tool_evidence={"static": {}, "tests": {"ok": True}},
            guardrail_audit={},
            short_circuited=False,
            signature_gated=False,
            is_degraded=False,
        )
        rep2 = ReviewReport(
            submission_id=sub2.id,
            model_name="deepseek-chat",
            ai_score=45.0,
            passed_ai_gate=False,
            test_pass_rate=0.0,
            public_passed_count=0,
            public_total_count=1,
            hidden_passed_count=0,
            hidden_total_count=0,
            rubric_scores=[],
            annotations=[],
            summary_markdown="请检查边界",
            tool_evidence={"static": {}, "tests": {"ok": False}},
            guardrail_audit={},
            short_circuited=False,
            signature_gated=False,
            is_degraded=False,
        )
        tr1 = TeacherReview(
            submission_id=sub1.id,
            teacher_id=t1.id,
            decision=TeacherDecision.CORRECT.value,
            final_score=95.0,
            teacher_comment="思路清晰",
            reviewed_at=now - timedelta(minutes=90),
        )
        session.add_all([rep1, rep2, tr1])
        await session.commit()

    app = create_app(enable_background_tasks=False)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as db:
            yield db

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield {
            "client": client,
            "session_factory": session_factory,
            "t1_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=t1.id, role=t1.role)[0]}"
            },
            "s1_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=s1.id, role=s1.role)[0]}"
            },
        }

    await engine.dispose()


@pytest.mark.asyncio
async def test_public_problems_and_student_profile_endpoints(
    profile_api_env: dict[str, Any],
) -> None:
    client: AsyncClient = profile_api_env["client"]
    t1_headers = profile_api_env["t1_headers"]
    s1_headers = profile_api_env["s1_headers"]

    # 1. 公开题目列表：学生与教师均能看到全部 3 道已发布公开题（不含草稿）
    pub_stu = await client.get("/api/v1/problems/public", headers=s1_headers)
    assert pub_stu.status_code == 200
    pub_data = pub_stu.json()
    assert pub_data["total_public"] == 3
    assert pub_data["python_count"] == 1
    assert pub_data["clike_count"] == 2
    assert pub_data["passed_count"] == 1
    assert pub_data["attempted_count"] == 1
    assert pub_data["unsubmitted_count"] == 1
    assert len(pub_data["items"]) == 3
    code_by_title = {item["title"]: item["problem_code"] for item in pub_data["items"]}
    assert set(code_by_title.values()) == {"P001", "P002", "P003"}

    # 教师也能浏览全平台（含其他教师）已发布公开题
    pub_teacher = await client.get("/api/v1/problems/public", headers=t1_headers)
    assert pub_teacher.status_code == 200
    assert pub_teacher.json()["total_public"] == 3

    # 按语言与状态筛选 + 按最新发布排序（题号 Pxxx 保持稳定不漂移）
    pub_filtered = await client.get(
        "/api/v1/problems/public",
        headers=s1_headers,
        params={"status": "passed", "language": "python", "sort_by": "newest"},
    )
    assert pub_filtered.status_code == 200
    assert pub_filtered.json()["total"] == 1
    assert pub_filtered.json()["items"][0]["title"] == "1. 二分查找定位"
    assert pub_filtered.json()["items"][0]["problem_code"] == code_by_title["1. 二分查找定位"]

    # 验证不设截止时间的日常训练题（deadline=None）在公开题库与详情接口正常返回
    pub_unsubmitted = await client.get(
        "/api/v1/problems/public",
        headers=s1_headers,
        params={"status": "unsubmitted"},
    )
    assert pub_unsubmitted.status_code == 200
    assert pub_unsubmitted.json()["items"][0]["title"] == "3. 链表反转"
    assert pub_unsubmitted.json()["items"][0]["problem_code"] == code_by_title["3. 链表反转"]
    assert pub_unsubmitted.json()["items"][0]["deadline"] is None

    # 2. 个人中心总览（教师调用应返回 403，仅学生可用）
    t_overview = await client.get("/api/v1/profile/overview", headers=t1_headers)
    assert t_overview.status_code == 403

    s_overview = await client.get("/api/v1/profile/overview", headers=s1_headers)
    assert s_overview.status_code == 200
    ov = s_overview.json()
    assert ov["user"]["display_name"] == "周同学"
    assert ov["stats"]["total_public_assignments"] == 3
    assert ov["stats"]["submitted_assignment_count"] == 2
    assert ov["stats"]["passed_assignment_count"] == 1
    assert ov["stats"]["unpassed_assignment_count"] == 1
    assert ov["stats"]["total_submission_count"] == 2
    assert ov["stats"]["avg_final_score"] == 95.0
    # 按 2 位真实授课教师聚合出 2 个课程教学班
    assert len(ov["classes"]) == 2
    assert {c["creator"] for c in ov["classes"]} == {"陈老师", "林老师"}
    # 得分走势按时间正序：先 95.0（终审分优先），后 45.0（AI分）
    assert [p["score"] for p in ov["score_trend"]] == [95.0, 45.0]
    assert len(ov["recent_submissions"]) == 2
    # 隐藏用例脱敏红线：不得返回 test_pass_rate
    assert "test_pass_rate" not in ov["recent_submissions"][0]

    # 3. 个人中心「我的题目」：submitted / passed / unpassed / all
    prob_sub = await client.get(
        "/api/v1/profile/problems",
        headers=s1_headers,
        params={"scope": "submitted"},
    )
    assert prob_sub.status_code == 200
    assert prob_sub.json()["total"] == 2
    assert prob_sub.json()["passed_count"] == 1
    assert prob_sub.json()["unpassed_count"] == 1

    prob_unpassed = await client.get(
        "/api/v1/profile/problems",
        headers=s1_headers,
        params={"scope": "unpassed"},
    )
    assert prob_unpassed.status_code == 200
    assert prob_unpassed.json()["total"] == 1
    assert prob_unpassed.json()["items"][0]["title"] == "2. 区间和查询"
    assert prob_unpassed.json()["items"][0]["my_submission_count"] == 1

    # 4. 个人中心「提交记录」跨作业筛选与分页
    subs_resp = await client.get(
        "/api/v1/profile/submissions",
        headers=s1_headers,
        params={"status": "ai_rejected", "language": "cpp", "page": 1, "page_size": 10},
    )
    assert subs_resp.status_code == 200
    subs_data = subs_resp.json()
    assert subs_data["total"] == 1
    assert subs_data["items"][0]["assignment_title"] == "2. 区间和查询"
    assert subs_data["items"][0]["ai_score"] == 45.0


@pytest.mark.asyncio
async def test_teacher_custom_run_student_submission(
    profile_api_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from review_engine.schemas import CaseExecutionResult, SandboxRunResult

    client: AsyncClient = profile_api_env["client"]
    t1_headers = profile_api_env["t1_headers"]
    s1_headers = profile_api_env["s1_headers"]

    # 获取 s1 的提交 ID（第一题归属 t1，第二题归属 t2）
    s_subs = (await client.get("/api/v1/profile/submissions", headers=s1_headers)).json()["items"]
    t1_sub = next(item for item in s_subs if item["assignment_title"] == "1. 二分查找定位")
    t2_sub = next(item for item in s_subs if item["assignment_title"] == "2. 区间和查询")

    async def _fake_run_tests_in_sandbox(**kwargs: Any) -> SandboxRunResult:
        tc = kwargs["test_cases"][0]
        return SandboxRunResult(
            ok=True,
            status="ok",
            exit_code=0,
            duration_ms=42,
            passed_count=1,
            total_count=1,
            pass_rate=1.0,
            public_passed=1,
            public_total=1,
            hidden_passed=0,
            hidden_total=0,
            stdout="",
            stderr="",
            case_results=[
                CaseExecutionResult(
                    case_id=tc.case_id,
                    is_public=True,
                    passed=True,
                    input=tc.input,
                    expected=tc.expected,
                    actual=1,
                )
            ],
        )

    monkeypatch.setattr(
        "app.services.review_service.run_tests_in_sandbox",
        _fake_run_tests_in_sandbox,
    )

    # 学生无权调用
    stu_denied = await client.post(
        f"/api/v1/teacher/reviews/{t1_sub['id']}/run",
        headers=s1_headers,
        json={"custom_input": [[1, 2, 3], 2]},
    )
    assert stu_denied.status_code == 403

    # 非归属教师 t1 无权运行 t2 作业下的学生提交
    other_teacher_denied = await client.post(
        f"/api/v1/teacher/reviews/{t2_sub['id']}/run",
        headers=t1_headers,
        json={"custom_input": "1 2\n"},
    )
    assert other_teacher_denied.status_code == 403

    # 归属教师 t1 运行成功（无期望输出模式）
    ok_free = await client.post(
        f"/api/v1/teacher/reviews/{t1_sub['id']}/run",
        headers=t1_headers,
        json={"custom_input": [[1, 2, 3], 2]},
    )
    assert ok_free.status_code == 200
    body_free = ok_free.json()
    assert body_free["status"] == "ok"
    assert body_free["actual"] == 1
    assert body_free["matched_expected"] is None
    assert body_free["duration_ms"] == 42

    # 归属教师 t1 载入预设样例并比对期望输出
    ok_expected = await client.post(
        f"/api/v1/teacher/reviews/{t1_sub['id']}/run",
        headers=t1_headers,
        json={"custom_input": [[1, 2, 3], 2], "expected_output": 1},
    )
    assert ok_expected.status_code == 200
    assert ok_expected.json()["matched_expected"] is True


@pytest.mark.asyncio
async def test_teacher_register_and_batch_import_students(
    profile_api_env: dict[str, Any],
) -> None:
    client: AsyncClient = profile_api_env["client"]
    s1_headers = profile_api_env["s1_headers"]
    session_factory = profile_api_env["session_factory"]

    # 1. 免鉴权教师自助注册已关闭（C-01 安全收口），匿名请求一律返回 403
    blocked_reg = await client.post(
        "/api/v1/auth/register/teacher",
        json={
            "teacher_no": "T2026999",
            "phone": "13800138999",
            "display_name": "刘老师",
            "password": "TeacherPass123!",
        },
    )
    assert blocked_reg.status_code == 403

    # 1.5 由系统管理员创建新教师账号（替代原开放注册）
    async with session_factory() as db:
        adm = User(
            username="admin_prof_test",
            display_name="系统管理员",
            student_no=None,
            password_hash=hash_password("admin"),
            role=UserRole.ADMIN.value,
        )
        db.add(adm)
        await db.commit()
        await db.refresh(adm)
    adm_tok, _ = create_access_token(adm.id, adm.role)
    adm_headers = {"Authorization": f"Bearer {adm_tok}"}

    create_resp = await client.post(
        "/api/v1/admin/users",
        headers=adm_headers,
        json={
            "username": "T2026999",
            "phone": "13800138999",
            "display_name": "刘老师",
            "role": "teacher",
            "password": "TeacherPass123!",
        },
    )
    assert create_resp.status_code == 201
    created_body = create_resp.json()
    assert created_body["username"] == "T2026999"
    assert created_body["phone"] == "13800138999"
    assert created_body["role"] == "teacher"

    login_teacher = await client.post(
        "/api/v1/auth/login",
        json={"username": "T2026999", "password": "TeacherPass123!"},
    )
    assert login_teacher.status_code == 200
    new_teacher_headers = {"Authorization": f"Bearer {login_teacher.json()['access_token']}"}

    # 重复教师号或手机号创建均返回 409
    dup_no = await client.post(
        "/api/v1/admin/users",
        headers=adm_headers,
        json={
            "username": "T2026999",
            "phone": "13900139999",
            "display_name": "重复号老师",
            "role": "teacher",
            "password": "TeacherPass123!",
        },
    )
    assert dup_no.status_code == 409

    dup_phone = await client.post(
        "/api/v1/admin/users",
        headers=adm_headers,
        json={
            "username": "T2026888",
            "phone": "13800138999",
            "display_name": "重复手机老师",
            "role": "teacher",
            "password": "TeacherPass123!",
        },
    )
    assert dup_phone.status_code == 409

    # 2. 学生无权调用一键导入学生接口
    stu_imp = await client.post(
        "/api/v1/teacher/students/import",
        headers=s1_headers,
        json={"students": [{"student_no": "20260001"}]},
    )
    assert stu_imp.status_code == 403

    # 3. 新注册教师一键批量导入学生账号（账号=学号，初始密码=学号）
    imp_resp = await client.post(
        "/api/v1/teacher/students/import",
        headers=new_teacher_headers,
        json={
            "students": [
                {"student_no": "20260001", "display_name": "孙同学"},
                {"student_no": "20260002"},
                {"student_no": "20260001"},  # 批内重复应跳过
                {"student_no": "prof_stu_1"},  # 数据库中已存在应跳过
                {"student_no": "x"},  # 格式非法
                {"student_no": "abc"},  # 纯字母且不足 6 位，应拦截
                {"student_no": "12345"},  # 不足 6 位，应拦截
            ]
        },
    )
    assert imp_resp.status_code == 200
    imp_data = imp_resp.json()
    assert imp_data["created_count"] == 2
    assert imp_data["skipped_count"] == 2
    assert imp_data["invalid_count"] == 3
    assert set(imp_data["created_student_nos"]) == {"20260001", "20260002"}

    # 4. 验证导入的学生可用「学号 + 学号」直接登录
    stu_login = await client.post(
        "/api/v1/auth/login",
        json={"username": "20260001", "password": "20260001"},
    )
    assert stu_login.status_code == 200
    assert stu_login.json()["user"]["student_no"] == "20260001"
    assert stu_login.json()["user"]["display_name"] == "孙同学"
    assert stu_login.json()["user"]["role"] == "student"
