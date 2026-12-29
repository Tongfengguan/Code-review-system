"""测试样例 .zip 一键导入、截止后公开老师 std 与题解区功能测试。"""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi import HTTPException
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
from app.models import Assignment, Submission, User
from app.schemas.enums import AssignmentLanguage, SubmissionStatus, UserRole
from app.services.testcase_zip_service import (
    build_testcases_template_zip,
    parse_testcases_zip,
)

TEST_DB_NAME = "educode_test_db"


def _build_test_db_url(base_url: str, db_name: str = TEST_DB_NAME) -> str:
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


TEST_DATABASE_URL = _build_test_db_url(settings.DATABASE_URL, TEST_DB_NAME)


def _make_zip(entries: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name, raw)
    return buf.getvalue()


# ==============================================================================
# 1. 纯离线单元测试：.zip 测试样例安全解析
# ==============================================================================


def test_parse_zip_cpp_natural_sort_and_hidden_only() -> None:
    zip_bytes = _make_zip(
        {
            "10.in": "10 20\r\n",
            "10.out": "30\r\n",
            "1.in": "1 2\r\n",
            "1.out": "3\r\n",
            "2.in": "4 5\n",
            "2.ans": "9\n",
            "orphan.in": "99\n",
            "README.txt": "ignored",
            "__MACOSX/._1.in": "junk",
        }
    )

    resp = parse_testcases_zip(
        zip_bytes=zip_bytes,
        language=AssignmentLanguage.CPP,
        existing_case_ids={"hidden_1"},
    )

    assert len(resp.parsed_cases) == 3
    # 自然排序：1 -> 2 -> 10
    assert [c.name for c in resp.parsed_cases] == ["隐藏样例 1", "隐藏样例 2", "隐藏样例 10"]
    # 全部强制为隐藏用例
    assert all(c.is_public is False for c in resp.parsed_cases)
    # 避让已有 case_id
    assert resp.parsed_cases[0].case_id == "hidden_1_2"
    # CRLF 已归一化为 LF
    assert resp.parsed_cases[0].input == "1 2\n"
    assert resp.parsed_cases[0].expected == "3\n"
    assert resp.parsed_cases[1].expected == "9\n"
    assert "README.txt" in resp.skipped_files
    assert any("orphan.in" in w for w in resp.warnings)


def test_parse_zip_python_json_and_fallback() -> None:
    zip_bytes = _make_zip(
        {
            "1.in": "[[1, 2, 3]]",
            "1.out": "6",
            "2.in": "not valid json",
            "2.out": '"ok"',
        }
    )

    resp = parse_testcases_zip(zip_bytes=zip_bytes, language=AssignmentLanguage.PYTHON)
    assert len(resp.parsed_cases) == 2
    assert resp.parsed_cases[0].is_public is False
    assert resp.parsed_cases[0].input == [[1, 2, 3]]
    assert resp.parsed_cases[0].expected == 6
    assert resp.parsed_cases[1].input == "not valid json"
    assert resp.parsed_cases[1].expected == "ok"
    assert any("非标准 JSON" in w for w in resp.warnings)


def test_parse_zip_rejects_path_traversal_and_invalid_zip() -> None:
    bad_path_zip = _make_zip({"../escape.in": "1", "../escape.out": "2"})
    with pytest.raises(HTTPException) as exc_info:
        parse_testcases_zip(bad_path_zip, AssignmentLanguage.CPP)
    assert exc_info.value.status_code == 400
    assert "非法路径" in str(exc_info.value.detail)

    with pytest.raises(HTTPException) as bad_zip_exc:
        parse_testcases_zip(b"not-a-zip-file", AssignmentLanguage.CPP)
    assert bad_zip_exc.value.status_code == 400


# ==============================================================================
# 2. 数据库与全链路 REST API 集成测试
# ==============================================================================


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
async def api_env() -> AsyncGenerator[dict[str, Any], None]:
    await _ensure_test_db()
    await asyncio.to_thread(_run_alembic_upgrade, TEST_DATABASE_URL)

    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session:
        t1 = User(
            username="teacher_zip_1",
            display_name="张老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        t2 = User(
            username="teacher_zip_2",
            display_name="李老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        s1 = User(
            username="stu_zip_1",
            display_name="王同学",
            student_no="20230001",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        s2 = User(
            username="stu_zip_2",
            display_name="赵同学",
            student_no="20230002",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        session.add_all([t1, t2, s1, s2])
        await session.commit()
        for u in (t1, t2, s1, s2):
            await session.refresh(u)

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
            "t1": t1,
            "t2": t2,
            "s1": s1,
            "s2": s2,
            "t1_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=t1.id, role=t1.role)[0]}"
            },
            "t2_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=t2.id, role=t2.role)[0]}"
            },
            "s1_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=s1.id, role=s1.role)[0]}"
            },
            "s2_headers": {
                "Authorization": f"Bearer {create_access_token(user_id=s2.id, role=s2.role)[0]}"
            },
        }

    await engine.dispose()


@pytest.mark.asyncio
async def test_zip_upload_std_visibility_and_solution_forum_flow(api_env: dict[str, Any]) -> None:
    client: AsyncClient = api_env["client"]
    session_factory = api_env["session_factory"]
    t1_headers = api_env["t1_headers"]
    t2_headers = api_env["t2_headers"]
    s1_headers = api_env["s1_headers"]
    s2_headers = api_env["s2_headers"]
    s1: User = api_env["s1"]

    # 1. 测试 .zip 上传解析接口权限与返回（全隐藏样例）
    zip_bytes = _make_zip({"1.in": "3 4\n", "1.out": "7\n", "2.in": "10 20\n", "2.out": "30\n"})
    stu_zip_resp = await client.post(
        "/api/v1/teacher/assignments/parse-testcases-zip",
        headers=s1_headers,
        files={"file": ("cases.zip", zip_bytes, "application/zip")},
        data={"language": "cpp", "existing_case_ids": "pub_1"},
    )
    assert stu_zip_resp.status_code == 403

    t_zip_resp = await client.post(
        "/api/v1/teacher/assignments/parse-testcases-zip",
        headers=t1_headers,
        files={"file": ("cases.zip", zip_bytes, "application/zip")},
        data={"language": "cpp", "existing_case_ids": "pub_1"},
    )
    assert t_zip_resp.status_code == 200
    parsed_hidden = t_zip_resp.json()["parsed_cases"]
    assert len(parsed_hidden) == 2
    assert all(c["is_public"] is False for c in parsed_hidden)

    # 2. 创建带 reference_solution (std) 的未截止作业（保留公开样例 + 导入的隐藏样例）
    future_deadline = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    std_code = (
        "#include <iostream>\nusing namespace std;\n"
        "int main(){int a,b;cin>>a>>b;cout<<a+b;}\n"
    )
    create_payload = {
        "title": "A+B 标准输入输出",
        "description_md": "读入两个整数并输出和。",
        "language": "cpp",
        "starter_code": "#include <iostream>\nint main(){return 0;}\n",
        "reference_solution": std_code,
        "entry_signature": {},
        "rubric_config": [
            {"item_id": "core", "title": "正确性", "max_score": 100, "criteria": "通过全部样例"}
        ],
        "test_cases_config": [
            {
                "case_id": "pub_1",
                "name": "公开示例 1",
                "is_public": True,
                "input": "1 2\n",
                "expected": "3\n",
            },
            *parsed_hidden,
        ],
        "ai_pass_threshold": 60,
        "max_score": 100,
        "policy_level": "strict_socratic",
        "deadline": future_deadline,
        "is_published": True,
    }
    create_resp = await client.post(
        "/api/v1/teacher/assignments",
        headers=t1_headers,
        json=create_payload,
    )
    assert create_resp.status_code == 201
    asg_id = create_resp.json()["id"]
    assert create_resp.json()["reference_solution"] == std_code

    # 3. 未截止前：学生端看不到 reference_solution，但知道 has_reference_solution=True
    stu_detail_before = await client.get(f"/api/v1/assignments/{asg_id}", headers=s1_headers)
    assert stu_detail_before.status_code == 200
    body_before = stu_detail_before.json()
    assert body_before["is_deadline_passed"] is False
    assert body_before["has_reference_solution"] is True
    assert body_before["reference_solution"] is None
    assert len(body_before["public_test_cases"]) == 1
    assert body_before["hidden_case_count"] == 2

    # 4. 题解区防抄袭门控：未截止且未通过的学生不能查看也不能发布
    sol_locked = await client.get(f"/api/v1/assignments/{asg_id}/solutions", headers=s1_headers)
    assert sol_locked.status_code == 200
    assert sol_locked.json()["can_access"] is False
    assert sol_locked.json()["items"] == []

    sol_post_denied = await client.post(
        f"/api/v1/assignments/{asg_id}/solutions",
        headers=s1_headers,
        json={"title": "偷跑题解", "content_md": "思路", "code": "int main(){}"},
    )
    assert sol_post_denied.status_code == 403

    # 非归属教师无权访问
    t2_sol = await client.get(f"/api/v1/assignments/{asg_id}/solutions", headers=t2_headers)
    assert t2_sol.status_code == 403

    # 归属教师可发布官方题解
    t1_post = await client.post(
        f"/api/v1/assignments/{asg_id}/solutions",
        headers=t1_headers,
        json={"title": "教师官方解析", "content_md": "直接读入相加即可。", "code": std_code},
    )
    assert t1_post.status_code == 201

    # 5. 模拟学生 s1 已通过该题（status='correct'），立即解锁题解区
    async with session_factory() as db:
        db.add(
            Submission(
                assignment_id=UUID(asg_id),
                student_id=s1.id,
                version_no=1,
                source_code=std_code,
                code_sha256="a" * 64,
                status=SubmissionStatus.CORRECT.value,
            )
        )
        await db.commit()

    s1_sol_list = await client.get(f"/api/v1/assignments/{asg_id}/solutions", headers=s1_headers)
    assert s1_sol_list.status_code == 200
    assert s1_sol_list.json()["can_access"] is True
    assert s1_sol_list.json()["total"] == 1

    # s1 已终审通过 (correct)，未过截止时间同样应同步解锁参考答案 (std)
    s1_detail_passed = await client.get(f"/api/v1/assignments/{asg_id}", headers=s1_headers)
    assert s1_detail_passed.status_code == 200
    assert s1_detail_passed.json()["is_locked_correct"] is True
    assert s1_detail_passed.json()["reference_solution"] == std_code

    # s2 未通过且未过截止时间，仍无法看到参考答案 (std)
    s2_detail_before = await client.get(f"/api/v1/assignments/{asg_id}", headers=s2_headers)
    assert s2_detail_before.status_code == 200
    assert s2_detail_before.json()["reference_solution"] is None

    # s1 发布并编辑自己的题解
    s1_post_resp = await client.post(
        f"/api/v1/assignments/{asg_id}/solutions",
        headers=s1_headers,
        json={"title": "我的 AC 做法", "content_md": "时间复杂度 O(1)", "code": std_code},
    )
    assert s1_post_resp.status_code == 201
    s1_post_id = s1_post_resp.json()["id"]
    assert s1_post_resp.json()["can_edit"] is True
    assert s1_post_resp.json()["can_delete"] is True

    s1_edit_resp = await client.put(
        f"/api/v1/assignments/{asg_id}/solutions/{s1_post_id}",
        headers=s1_headers,
        json={"title": "我的 AC 做法（更新）", "content_md": "补充边界说明", "code": std_code},
    )
    assert s1_edit_resp.status_code == 200
    assert s1_edit_resp.json()["title"] == "我的 AC 做法（更新）"

    # s2 未通过且未截止，仍无法访问
    s2_locked = await client.get(f"/api/v1/assignments/{asg_id}/solutions", headers=s2_headers)
    assert s2_locked.json()["can_access"] is False

    # 6. 将作业截止时间改为过去 -> 学生可看到老师 std，且 s2 也解锁题解区但无权删改 s1 帖子
    past_deadline = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    async with session_factory() as db:
        asg_obj = await db.get(Assignment, UUID(asg_id))
        assert asg_obj is not None
        asg_obj.deadline = datetime.fromisoformat(past_deadline)
        await db.commit()

    stu_detail_after = await client.get(f"/api/v1/assignments/{asg_id}", headers=s2_headers)
    assert stu_detail_after.status_code == 200
    body_after = stu_detail_after.json()
    assert body_after["is_deadline_passed"] is True
    assert body_after["reference_solution"] == std_code

    s2_unlocked = await client.get(f"/api/v1/assignments/{asg_id}/solutions", headers=s2_headers)
    assert s2_unlocked.status_code == 200
    assert s2_unlocked.json()["can_access"] is True
    assert s2_unlocked.json()["total"] == 2

    # s2 不能删除 s1 的题解
    s2_del_denied = await client.delete(
        f"/api/v1/assignments/{asg_id}/solutions/{s1_post_id}",
        headers=s2_headers,
    )
    assert s2_del_denied.status_code == 403

    # 归属教师 t1 可以删除 s1 的题解
    t1_del_ok = await client.delete(
        f"/api/v1/assignments/{asg_id}/solutions/{s1_post_id}",
        headers=t1_headers,
    )
    assert t1_del_ok.status_code == 204

    # 7. 教师可下载测试样例模板 .zip，且下载包可直接通过一键导入解析（学生调用返 403）
    stu_tpl_denied = await client.get(
        "/api/v1/teacher/assignments/testcases-template-zip",
        headers=s1_headers,
    )
    assert stu_tpl_denied.status_code == 403

    for lang_val in ("cpp", "c", "python"):
        tpl_resp = await client.get(
            "/api/v1/teacher/assignments/testcases-template-zip",
            headers=t1_headers,
            params={"language": lang_val},
        )
        assert tpl_resp.status_code == 200
        assert tpl_resp.headers["content-type"].startswith("application/zip")
        parsed_tpl = parse_testcases_zip(
            zip_bytes=tpl_resp.content,
            language=AssignmentLanguage(lang_val),
        )
        assert len(parsed_tpl.parsed_cases) == 6
        assert parsed_tpl.warnings == []


def test_build_testcases_template_zip_matches_expected_pairs() -> None:
    cpp_zip = build_testcases_template_zip(AssignmentLanguage.CPP)
    with zipfile.ZipFile(io.BytesIO(cpp_zip), "r") as zf:
        assert sorted(zf.namelist()) == sorted(
            [f"{i}.in" for i in range(1, 7)] + [f"{i}.out" for i in range(1, 7)]
        )
        assert zf.read("1.in") == b"1 1\n"
        assert zf.read("1.out") == b"2\n"
        assert zf.read("6.in") == b"99 1\n"
        assert zf.read("6.out") == b"100\n"

    py_zip = build_testcases_template_zip(AssignmentLanguage.PYTHON)
    py_parsed = parse_testcases_zip(py_zip, AssignmentLanguage.PYTHON)
    assert len(py_parsed.parsed_cases) == 6
    assert py_parsed.warnings == []
    assert py_parsed.parsed_cases[0].input == [1, 1]
    assert py_parsed.parsed_cases[0].expected == 2
    assert py_parsed.parsed_cases[5].input == [99, 1]
    assert py_parsed.parsed_cases[5].expected == 100


@pytest.mark.asyncio
async def test_download_testcases_template_zip_route_offline() -> None:
    from uuid import uuid4

    from app.core.security import get_short_lived_user

    app = create_app(enable_background_tasks=False)
    fake_teacher = User(
        id=uuid4(),
        username="tpl_teacher",
        display_name="模板教师",
        role=UserRole.TEACHER.value,
        password_hash="x",
    )
    fake_student = User(
        id=uuid4(),
        username="tpl_student",
        display_name="模板学生",
        role=UserRole.STUDENT.value,
        password_hash="x",
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        app.dependency_overrides[get_short_lived_user] = lambda: fake_student
        denied = await client.get("/api/v1/teacher/assignments/testcases-template-zip")
        assert denied.status_code == 403

        app.dependency_overrides[get_short_lived_user] = lambda: fake_teacher
        for lang_val in ("cpp", "c", "python"):
            resp = await client.get(
                "/api/v1/teacher/assignments/testcases-template-zip",
                params={"language": lang_val},
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("application/zip")
            assert "attachment;" in resp.headers["content-disposition"]
            parsed = parse_testcases_zip(resp.content, AssignmentLanguage(lang_val))
            assert len(parsed.parsed_cases) == 6
            assert parsed.warnings == []
