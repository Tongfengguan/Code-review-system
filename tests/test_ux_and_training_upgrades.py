"""师生端 6 项体验升级 + 公开日常训练 AC/WA 免核验 + 套题最高/最低通过率全链路测试。"""

from __future__ import annotations

import asyncio
import json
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
from app.core.database import get_db_session
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import User
from app.schemas.enums import UserRole
from app.services import review_service
from app.services.review_service import get_db_session_factory, get_review_pipeline
from review_engine.schemas import (
    CaseExecutionResult,
    GuardrailAudit,
    PipelineExecutionOutput,
    ReviewContext,
    ReviewResultSchema,
    RubricItemScore,
    SandboxRunResult,
    StageEvent,
    StaticAnalysisResult,
    ToolEvidenceBundle,
)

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
        except (asyncpg.PostgresError, OSError):
            admin_conn = None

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


class _StubCoursePipeline:
    """可控打分桩：按源码 `# PASS` / `# FAIL` 控制通过状态，用于测试课程作业与套题统计。"""

    async def execute(self, ctx: ReviewContext, emit: Any = None) -> PipelineExecutionOutput:
        should_pass = "# FAIL" not in ctx.source_code
        score = 94.0 if should_pass else 42.0
        if emit is not None:
            await emit(
                StageEvent(
                    event_type="stage_progress",
                    step_name="pre_check",
                    payload={"message": "stub check"},
                    duration_ms=1,
                )
            )
        cases = [
            CaseExecutionResult(
                case_id=tc.case_id,
                is_public=tc.is_public,
                passed=should_pass if not tc.is_public else True,
                input=tc.input if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                expected=tc.expected if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                actual=(
                    tc.expected
                    if (tc.is_public and should_pass)
                    else (0 if tc.is_public else "[HIDDEN_CASE_REDACTED]")
                ),
            )
            for tc in ctx.test_cases
        ]
        pub_total = sum(1 for c in cases if c.is_public)
        pub_passed = sum(1 for c in cases if c.is_public and c.passed)
        hid_total = sum(1 for c in cases if not c.is_public)
        hid_passed = sum(1 for c in cases if not c.is_public and c.passed)
        total_cnt = len(cases)
        passed_cnt = pub_passed + hid_passed
        tests_res = SandboxRunResult(
            ok=passed_cnt == total_cnt,
            status="ok",
            exit_code=0,
            duration_ms=12,
            passed_count=passed_cnt,
            total_count=total_cnt,
            pass_rate=round(passed_cnt / total_cnt, 3) if total_cnt else 0.0,
            public_passed=pub_passed,
            public_total=pub_total,
            hidden_passed=hid_passed,
            hidden_total=hid_total,
            case_results=cases,
        )
        evidence = ToolEvidenceBundle(
            static=StaticAnalysisResult(
                language="python",
                syntax_valid=True,
                signature_mismatch=False,
            ),
            tests=tests_res,
        )
        rubric_scores = [
            RubricItemScore(
                item_id=r.item_id,
                title=r.title,
                awarded_score=round(score * (r.max_score / ctx.max_score), 2),
                max_score=r.max_score,
                rationale="stub",
            )
            for r in ctx.rubric_config
        ]
        rep = ReviewResultSchema(
            overall_score=score,
            pass_rate=tests_res.pass_rate,
            rubric_scores=rubric_scores,
            annotations=[],
            summary_markdown="stub summary",
            guardrail_audit=GuardrailAudit(),
            short_circuited=False,
            signature_gated=False,
            is_degraded=False,
            total_tokens=10,
            latency_ms=12,
        )
        return PipelineExecutionOutput(report=rep, tool_evidence=evidence)


def _parse_sse_done(body_text: str) -> dict[str, Any]:
    last_event = ""
    for line in body_text.splitlines():
        if line.startswith("event: "):
            last_event = line[len("event: ") :].strip()
        elif line.startswith("data: ") and last_event == "done":
            frame = json.loads(line[len("data: ") :])
            return dict(frame["payload"])
    raise AssertionError(f"未在 SSE 响应中找到 done 事件:\n{body_text}")


@pytest.fixture()
async def api_env(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[dict[str, Any], None]:
    await _ensure_test_db()
    await asyncio.to_thread(_run_alembic_upgrade, TEST_DATABASE_URL)

    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    # Mock 沙箱执行器避免本集成测试依赖拉起 Docker 容器（精确根据源码中的 `# WA` 模拟 AC/WA）
    async def _fake_run_tests_in_sandbox(**kwargs: Any) -> SandboxRunResult:
        src = str(kwargs.get("source_code", ""))
        test_cases = list(kwargs.get("test_cases", []))
        public_only = bool(kwargs.get("public_only", False))
        active_cases = [tc for tc in test_cases if (not public_only or tc.is_public)]
        is_wa = "# WA" in src
        results = []
        for idx, tc in enumerate(active_cases):
            # `# WA` 模拟隐藏用例失败，公开用例通过
            passed = not (is_wa and (not tc.is_public or idx == 0))
            results.append(
                CaseExecutionResult(
                    case_id=tc.case_id,
                    is_public=tc.is_public,
                    passed=passed,
                    input=tc.input if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                    expected=tc.expected if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                    actual=(
                        (tc.expected if passed else -999)
                        if tc.is_public
                        else "[HIDDEN_CASE_REDACTED]"
                    ),
                )
            )
        pub_total = sum(1 for r in results if r.is_public)
        pub_passed = sum(1 for r in results if r.is_public and r.passed)
        hid_total = sum(1 for r in results if not r.is_public)
        hid_passed = sum(1 for r in results if not r.is_public and r.passed)
        total = len(results)
        passed_cnt = pub_passed + hid_passed
        return SandboxRunResult(
            ok=passed_cnt == total,
            status="ok",
            exit_code=0,
            duration_ms=15,
            passed_count=passed_cnt,
            total_count=total,
            pass_rate=round(passed_cnt / total, 3) if total else 0.0,
            public_passed=pub_passed,
            public_total=pub_total,
            hidden_passed=hid_passed,
            hidden_total=hid_total,
            case_results=results,
        )

    monkeypatch.setattr(review_service, "run_tests_in_sandbox", _fake_run_tests_in_sandbox)

    app = create_app()
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_review_pipeline] = lambda: _StubCoursePipeline()

    async with session_factory() as db:
        teacher = User(
            username="T_UPG_01",
            display_name="张老师",
            student_no=None,
            password_hash=hash_password("123456"),
            role=UserRole.TEACHER.value,
        )
        stu1 = User(
            username="2026000001",
            display_name="学生甲",
            student_no="2026000001",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        stu2 = User(
            username="2026000002",
            display_name="学生乙",
            student_no="2026000002",
            password_hash=hash_password("123456"),
            role=UserRole.STUDENT.value,
        )
        db.add_all([teacher, stu1, stu2])
        await db.commit()
        for u in (teacher, stu1, stu2):
            await db.refresh(u)

    t_tok, _ = create_access_token(teacher.id, teacher.role)
    s1_tok, _ = create_access_token(stu1.id, stu1.role)
    s2_tok, _ = create_access_token(stu2.id, stu2.role)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        yield {
            "client": client,
            "teacher": teacher,
            "stu1": stu1,
            "stu2": stu2,
            "t_hdr": {"Authorization": f"Bearer {t_tok}"},
            "s1_hdr": {"Authorization": f"Bearer {s1_tok}"},
            "s2_hdr": {"Authorization": f"Bearer {s2_tok}"},
        }

    await engine.dispose()


def _sample_problem_payload(
    title: str,
    *,
    deadline: str | None = None,
) -> dict[str, Any]:
    return {
        "title": title,
        "description_md": f"### {title}\n\n返回 `x * 2`。",
        "language": "python",
        "starter_code": "def solve(x: int) -> int:\n    return 0\n",
        "reference_solution": "def solve(x: int) -> int:\n    return x * 2\n",
        "entry_signature": {"name": "solve", "required_args": 1, "total_args": 1},
        "rubric_config": [
            {"item_id": "r1", "title": "功能正确性", "max_score": 60, "criteria": "通过全部样例"},
            {"item_id": "r2", "title": "边界健壮性", "max_score": 40, "criteria": "处理边界值"},
        ],
        "test_cases_config": [
            {
                "case_id": "pub_1",
                "name": "公开示例1",
                "is_public": True,
                "input": [3],
                "expected": 6,
            },
            {
                "case_id": "hid_1",
                "name": "隐藏边界1",
                "is_public": False,
                "input": [0],
                "expected": 0,
            },
        ],
        "ai_pass_threshold": 60.0,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "deadline": deadline,
        "is_published": True,
    }


@pytest.mark.asyncio
async def test_public_training_ac_wa_no_teacher_review_and_custom_run(
    api_env: dict[str, Any],
) -> None:
    """验证公开日常训练（deadline=None）：仅 AC/WA、0 Token 直判、免教师核验、支持自定义自测。"""
    client: AsyncClient = api_env["client"]
    t_hdr = api_env["t_hdr"]
    s1_hdr = api_env["s1_hdr"]

    # 1. 创建不设截止时间的公开日常训练题
    r_create = await client.post(
        "/api/v1/teacher/assignments",
        headers=t_hdr,
        json=_sample_problem_payload("日常训练：两倍计算", deadline=None),
    )
    assert r_create.status_code == 201, r_create.text
    asg = r_create.json()
    assert asg["is_public_training"] is True
    asg_id = asg["id"]

    # 2. 学生端自定义输入自测（0 LLM，不写 submissions）
    r_custom = await client.post(
        f"/api/v1/assignments/{asg_id}/custom-run",
        headers=s1_hdr,
        json={
            "filename": "solution.py",
            "source_code": "def solve(x: int) -> int:\n    return x * 2\n",
            "custom_input": [7],
            "expected_output": 14,
        },
    )
    assert r_custom.status_code == 200, r_custom.text
    custom_data = r_custom.json()
    assert custom_data["total_tokens"] == 0
    assert custom_data["matched_expected"] is True

    # 3. 公开日常训练提交未全通过 -> WA (ai_rejected)，0 Token，不进教师队列
    r_wa = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=s1_hdr,
        json={
            "filename": "solution.py",
            "source_code": "def solve(x: int) -> int:\n    # WA\n    return -1\n",
        },
    )
    assert r_wa.status_code == 200
    wa_done = _parse_sse_done(r_wa.text)
    assert wa_done["status"] == "ai_rejected"
    assert wa_done["total_tokens"] == 0

    # 4. 公开日常训练提交全部用例通过 -> 直接 AC (correct)，免教师核验
    r_ac = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=s1_hdr,
        json={
            "filename": "solution.py",
            "source_code": "def solve(x: int) -> int:\n    return x * 2\n",
        },
    )
    assert r_ac.status_code == 200
    ac_done = _parse_sse_done(r_ac.text)
    assert ac_done["status"] == "correct"
    assert ac_done["passed_ai_gate"] is True
    assert ac_done["total_tokens"] == 0

    # 5. 教师核验台绝不包含公开日常训练提交
    r_q = await client.get("/api/v1/teacher/reviews/queue", headers=t_hdr)
    assert r_q.status_code == 200
    assert r_q.json()["pending_total_count"] == 0
    assert r_q.json()["items"] == []

    # 6. 排行榜无需 TeacherReview 即可自动上榜，且支持 AC 后再次提交练习
    r_lb = await client.get(f"/api/v1/assignments/{asg_id}/leaderboard", headers=s1_hdr)
    assert r_lb.status_code == 200
    lb = r_lb.json()
    assert lb["is_public_training"] is True
    assert lb["passed_count"] == 1
    assert lb["my_rank"] == 1

    r_ac2 = await client.post(
        f"/api/v1/assignments/{asg_id}/submissions/stream",
        headers=s1_hdr,
        json={
            "filename": "solution.py",
            "source_code": "def solve(x: int) -> int:\n    return x + x\n",
        },
    )
    assert r_ac2.status_code == 200
    assert _parse_sse_done(r_ac2.text)["status"] == "correct"


@pytest.mark.asyncio
async def test_passwords_verify_cases_batch_approve_and_set_pass_rates(
    api_env: dict[str, Any],
) -> None:
    """验证改密/重置密码、参考答案验题、题库复用、批量终审、单题分班学情与套题最高/最低通过率。"""
    client: AsyncClient = api_env["client"]
    t_hdr = api_env["t_hdr"]
    s1_hdr = api_env["s1_hdr"]
    s2_hdr = api_env["s2_hdr"]
    stu1: User = api_env["stu1"]
    stu2: User = api_env["stu2"]

    # 1. 建班并加入 2 名学生，验证自助改密与教师重置密码
    cls_res = await client.post(
        "/api/v1/teacher/classes",
        headers=t_hdr,
        json={"name": "软工测试班", "class_code": "SE-UPG-01"},
    )
    assert cls_res.status_code == 201
    class_id = cls_res.json()["id"]

    add_res = await client.post(
        f"/api/v1/teacher/classes/{class_id}/students/by-ids",
        headers=t_hdr,
        json={"student_ids": [str(stu1.id), str(stu2.id)]},
    )
    assert add_res.status_code == 200

    chg_res = await client.post(
        "/api/v1/auth/change-password",
        headers=s1_hdr,
        json={"old_password": "123456", "new_password": "newpass789"},
    )
    assert chg_res.status_code == 200
    login_new = await client.post(
        "/api/v1/auth/login",
        json={"username": stu1.username, "password": "newpass789"},
    )
    assert login_new.status_code == 200

    rst_res = await client.post(
        f"/api/v1/teacher/classes/{class_id}/students/{stu1.id}/reset-password",
        headers=t_hdr,
    )
    assert rst_res.status_code == 200
    assert rst_res.json()["reset_password_hint"] == stu1.student_no
    login_reset = await client.post(
        "/api/v1/auth/login",
        json={"username": stu1.username, "password": stu1.student_no},
    )
    assert login_reset.status_code == 200
    # 重置密码后旧 JWT 立即失效（M-01），后续使用重登签发的新 Token
    assert (await client.get("/api/v1/auth/me", headers=s1_hdr)).status_code == 401
    s1_hdr = {"Authorization": f"Bearer {login_reset.json()['access_token']}"}

    # 2. 教师参考答案一键验题 + 私有题库复制与发布至公开日常训练
    ver_res = await client.post(
        "/api/v1/teacher/assignments/verify-cases",
        headers=t_hdr,
        json={
            "language": "python",
            "entry_signature": {"name": "solve", "required_args": 1, "total_args": 1},
            "reference_solution": "def solve(x: int) -> int:\n    return x * 2\n",
            "test_cases_config": _sample_problem_payload("验题")["test_cases_config"],
        },
    )
    assert ver_res.status_code == 200
    assert ver_res.json()["all_passed"] is True
    assert ver_res.json()["passed_count"] == 2

    bank_p1 = (
        await client.post(
            "/api/v1/teacher/bank",
            headers=t_hdr,
            json={**_sample_problem_payload("简单题A"), "bank_status": "ready"},
        )
    ).json()
    bank_p2 = (
        await client.post(
            "/api/v1/teacher/bank",
            headers=t_hdr,
            json={**_sample_problem_payload("困难题B"), "bank_status": "ready"},
        )
    ).json()

    clone_res = await client.post(f"/api/v1/teacher/bank/{bank_p1['id']}/clone", headers=t_hdr)
    assert clone_res.status_code == 201
    assert clone_res.json()["bank_status"] == "draft"

    pub_res = await client.post(
        f"/api/v1/teacher/bank/{bank_p1['id']}/publish-public",
        headers=t_hdr,
    )
    assert pub_res.status_code == 201
    assert pub_res.json()["is_public_training"] is True

    # 3. 组卷发布给班级，让 2 名学生都过简单题A，仅 1 名学生过困难题B -> 校验最高/最低通过率题目
    future_dl = (datetime.now(UTC) + timedelta(days=7)).isoformat()
    set_res = await client.post(
        "/api/v1/teacher/sets",
        headers=t_hdr,
        json={
            "title": "第 1 周综合套题",
            "description_md": "测试通过率极值",
            "deadline": future_dl,
            "is_published": True,
            "class_ids": [class_id],
            "items": [
                {"source_problem_id": bank_p1["id"], "weight_percent": 40, "sort_order": 0},
                {"source_problem_id": bank_p2["id"], "weight_percent": 60, "sort_order": 1},
            ],
        },
    )
    assert set_res.status_code == 201, set_res.text
    set_detail = set_res.json()
    set_id = set_detail["id"]
    item_easy_id = set_detail["items"][0]["assignment_id"]
    item_hard_id = set_detail["items"][1]["assignment_id"]

    # 学生1通过 A 与 B；学生2仅通过 A，B 提交失败
    for hdr, aid, code in [
        (s1_hdr, item_easy_id, "def solve(x: int) -> int:\n    return x * 2\n"),
        (s1_hdr, item_hard_id, "def solve(x: int) -> int:\n    return x * 2\n"),
        (s2_hdr, item_easy_id, "def solve(x: int) -> int:\n    return x * 2\n"),
        (s2_hdr, item_hard_id, "def solve(x: int) -> int:\n    # FAIL\n    return 0\n"),
    ]:
        resp = await client.post(
            f"/api/v1/assignments/{aid}/submissions/stream",
            headers=hdr,
            json={"filename": "solution.py", "source_code": code},
        )
        assert resp.status_code == 200

    # 套题列表与套题学情均正确返回通过率最高(简单题A 100%)与最低(困难题B 50%)
    sets_list = (await client.get("/api/v1/teacher/sets", headers=t_hdr)).json()
    target_set_row = next(s for s in sets_list if s["id"] == set_id)
    assert target_set_row["highest_pass_rate_item"]["title"] == "简单题A"
    assert target_set_row["highest_pass_rate_item"]["pass_rate"] == 1.0
    assert target_set_row["lowest_pass_rate_item"]["title"] == "困难题B"
    assert target_set_row["lowest_pass_rate_item"]["pass_rate"] == 0.5

    set_stats = (await client.get(f"/api/v1/teacher/sets/{set_id}/stats", headers=t_hdr)).json()
    assert set_stats["highest_pass_rate_item"]["title"] == "简单题A"
    assert set_stats["lowest_pass_rate_item"]["title"] == "困难题B"
    assert len(set_stats["top_failed_cases"]) >= 1
    assert len(set_stats["rubric_weaknesses"]) >= 1
    # 作答中学生也可穿透拿到 latest_submission_id
    stu2_row = next(r for r in set_stats["students"] if r["student_id"] == str(stu2.id))
    assert stu2_row["status"] == "in_progress"
    assert stu2_row["item_scores"][1]["latest_submission_id"] is not None

    # 个人中心题目/记录带出 source_type='set'
    prof_subs = (await client.get("/api/v1/profile/submissions", headers=s1_hdr)).json()
    assert any(item["source_type"] == "set" for item in prof_subs["items"])

    # 4. 独立课程作业（有 deadline）：按班级筛选队列 + 批量审核通过 + 单题学情按班筛选
    timed_asg = (
        await client.post(
            "/api/v1/teacher/assignments",
            headers=t_hdr,
            json=_sample_problem_payload("独立限时测验", deadline=future_dl),
        )
    ).json()
    timed_id = timed_asg["id"]
    assert timed_asg["is_public_training"] is False

    sub_ids: list[str] = []
    for hdr in (s1_hdr, s2_hdr):
        rr = await client.post(
            f"/api/v1/assignments/{timed_id}/submissions/stream",
            headers=hdr,
            json={
                "filename": "solution.py",
                "source_code": "def solve(x: int) -> int:\n    return x * 2\n",
            },
        )
        done = _parse_sse_done(rr.text)
        assert done["status"] == "pending_teacher"
        sub_ids.append(done["submission_id"])

    q_cls = (
        await client.get(
            "/api/v1/teacher/reviews/queue",
            headers=t_hdr,
            params={"class_id": class_id, "assignment_id": timed_id},
        )
    ).json()
    assert q_cls["pending_total_count"] == 2

    batch_res = await client.post(
        "/api/v1/teacher/reviews/batch-approve",
        headers=t_hdr,
        json={"submission_ids": sub_ids, "teacher_comment": "批量核验通过"},
    )
    assert batch_res.status_code == 200
    assert batch_res.json()["approved_count"] == 2
    assert batch_res.json()["skipped_count"] == 0

    asg_stats_cls = (
        await client.get(
            f"/api/v1/teacher/assignments/{timed_id}/stats",
            headers=t_hdr,
            params={"class_id": class_id},
        )
    ).json()
    assert asg_stats_cls["total_students"] == 2
    assert asg_stats_cls["correct_students"] == 2
    assert asg_stats_cls["selected_class_id"] == class_id
