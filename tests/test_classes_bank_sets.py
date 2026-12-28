"""班级管理、教师私有题库隔离、作业组卷加权总分与整组门控核验全链路集成测试。"""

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
from app.core.database import get_db_session
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import User
from app.schemas.enums import UserRole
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


class _StubScorePipeline:
    """可控打分桩流水线：按源码中注释 `# SCORE=XX` 返回确定性测试通过与对应 AI 分。"""

    async def execute(self, ctx: ReviewContext, emit: Any = None) -> PipelineExecutionOutput:
        score = 85.0
        for line in ctx.source_code.splitlines():
            if "# SCORE=" in line:
                score = float(line.split("# SCORE=")[1].strip())
                break
        if emit is not None:
            await emit(
                StageEvent(
                    event_type="stage_progress",
                    step_name="pre_check",
                    payload={"message": "stub pre_check"},
                    duration_ms=1,
                )
            )
        cases = [
            CaseExecutionResult(
                case_id=tc.case_id,
                is_public=tc.is_public,
                passed=True,
                input=tc.input if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                expected=tc.expected if tc.is_public else "[HIDDEN_CASE_REDACTED]",
                actual=tc.expected if tc.is_public else "[HIDDEN_CASE_REDACTED]",
            )
            for tc in ctx.test_cases
        ]
        pub_total = sum(1 for c in cases if c.is_public)
        hid_total = sum(1 for c in cases if not c.is_public)
        tests_res = SandboxRunResult(
            ok=True,
            status="ok",
            exit_code=0,
            duration_ms=10,
            passed_count=len(cases),
            total_count=len(cases),
            pass_rate=1.0,
            public_passed=pub_total,
            public_total=pub_total,
            hidden_passed=hid_total,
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
                rationale="stub ok",
            )
            for r in ctx.rubric_config
        ]
        report = ReviewResultSchema(
            overall_score=score,
            pass_rate=1.0,
            rubric_scores=rubric_scores,
            annotations=[],
            summary_markdown=f"Stub AI review score={score}",
            guardrail_audit=GuardrailAudit(),
            short_circuited=False,
            signature_gated=False,
            is_degraded=False,
            total_tokens=100,
            latency_ms=15,
        )
        return PipelineExecutionOutput(report=report, tool_evidence=evidence)


def _sample_bank_ready_payload(title: str, threshold: float = 70.0) -> dict[str, Any]:
    return {
        "title": title,
        "description_md": f"### {title}\n\n请实现函数 `solve(x)` 返回 `x * 2`。",
        "language": "python",
        "starter_code": "def solve(x: int) -> int:\n    return x * 2\n",
        "reference_solution": "def solve(x: int) -> int:\n    return x * 2\n",
        "entry_signature": {"name": "solve", "required_args": 1, "total_args": 1},
        "rubric_config": [
            {"item_id": "r1", "title": "功能正确性", "max_score": 60, "criteria": "通过全部用例"},
            {"item_id": "r2", "title": "代码规范", "max_score": 40, "criteria": "结构清晰"},
        ],
        "test_cases_config": [
            {"case_id": "TC1", "name": "公开示例", "is_public": True, "input": [2], "expected": 4},
            {"case_id": "TC2", "name": "隐藏边界", "is_public": False, "input": [0], "expected": 0},
        ],
        "ai_pass_threshold": threshold,
        "max_score": 100.0,
        "policy_level": "strict_socratic",
        "bank_status": "ready",
    }


@pytest.fixture
async def cbs_env() -> AsyncGenerator[dict[str, Any], None]:
    await _ensure_test_db()
    await asyncio.to_thread(_run_alembic_upgrade, TEST_DATABASE_URL)

    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    now = datetime.now(UTC)
    async with session_factory() as db:
        t1 = User(
            username="cbs_teacher_1",
            display_name="张老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
            created_at=now,
            updated_at=now,
        )
        t2 = User(
            username="cbs_teacher_2",
            display_name="王老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
            created_at=now,
            updated_at=now,
        )
        s1 = User(
            username="20260001",
            display_name="学生甲",
            student_no="20260001",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
            created_at=now,
            updated_at=now,
        )
        s2 = User(
            username="20260002",
            display_name="学生乙",
            student_no="20260002",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
            created_at=now,
            updated_at=now,
        )
        db.add_all([t1, t2, s1, s2])
        await db.commit()
        for u in (t1, t2, s1, s2):
            await db.refresh(u)

    app = create_app(enable_background_tasks=False)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory
    app.dependency_overrides[get_review_pipeline] = lambda: _StubScorePipeline()

    def _hdr(u: User) -> dict[str, str]:
        tok, _ = create_access_token(user_id=u.id, role=u.role)
        return {"Authorization": f"Bearer {tok}"}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield {
            "client": client,
            "t1": t1,
            "t2": t2,
            "s1": s1,
            "s2": s2,
            "t1_hdr": _hdr(t1),
            "t2_hdr": _hdr(t2),
            "s1_hdr": _hdr(s1),
            "s2_hdr": _hdr(s2),
        }

    await engine.dispose()


@pytest.mark.asyncio
async def test_classes_private_bank_sets_weighted_submit_and_teacher_review(
    cbs_env: dict[str, Any],
) -> None:
    client: AsyncClient = cbs_env["client"]
    t1_hdr = cbs_env["t1_hdr"]
    t2_hdr = cbs_env["t2_hdr"]
    s1_hdr = cbs_env["s1_hdr"]
    s2_hdr = cbs_env["s2_hdr"]

    # 1. 创建两个班级并导入学生（s1 在 1 班，s2 在 2 班；再额外新建一个新学号 20260003 入 1 班）
    c1_resp = await client.post(
        "/api/v1/teacher/classes",
        headers=t1_hdr,
        json={"name": "23软工1班", "class_code": "SE23-1", "description": "主修班"},
    )
    assert c1_resp.status_code == 201
    c1_id = c1_resp.json()["id"]

    c2_resp = await client.post(
        "/api/v1/teacher/classes",
        headers=t1_hdr,
        json={"name": "23计科2班", "class_code": "CS23-2", "description": "强化班"},
    )
    assert c2_resp.status_code == 201
    c2_id = c2_resp.json()["id"]

    # 跨教师越权访问班级 -> 403
    assert (await client.get(f"/api/v1/teacher/classes/{c1_id}", headers=t2_hdr)).status_code == 403

    imp1 = await client.post(
        f"/api/v1/teacher/classes/{c1_id}/students",
        headers=t1_hdr,
        json={
            "students": [
                {"student_no": "20260001", "display_name": "学生甲"},
                {"student_no": "20260003", "display_name": "新生丙"},
                {"student_no": "cbs_teacher_1", "display_name": "误填教师"},
            ]
        },
    )
    assert imp1.status_code == 200
    imp1_data = imp1.json()
    assert imp1_data["created_accounts_count"] == 1
    assert imp1_data["added_to_class_count"] == 2
    assert imp1_data["invalid_count"] == 1

    imp2 = await client.post(
        f"/api/v1/teacher/classes/{c2_id}/students",
        headers=t1_hdr,
        json={"students": [{"student_no": "20260002", "display_name": "学生乙"}]},
    )
    assert imp2.status_code == 200
    assert imp2.json()["added_to_class_count"] == 1

    # 2. 教师私有题库：创建 1 道编辑中草稿 + 2 道已完成题
    draft_resp = await client.post(
        "/api/v1/teacher/bank",
        headers=t1_hdr,
        json={
            "title": "未完成的草稿题",
            "description_md": "待补充",
            "language": "python",
            "starter_code": "",
            "bank_status": "draft",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["id"]

    p1_resp = await client.post(
        "/api/v1/teacher/bank",
        headers=t1_hdr,
        json=_sample_bank_ready_payload("题库原题 A", threshold=70.0),
    )
    assert p1_resp.status_code == 201
    p1_id = p1_resp.json()["id"]

    p2_resp = await client.post(
        "/api/v1/teacher/bank",
        headers=t1_hdr,
        json=_sample_bank_ready_payload("题库原题 B", threshold=75.0),
    )
    assert p2_resp.status_code == 201
    p2_id = p2_resp.json()["id"]

    # 验证私有题库对学生完全不可见（列表不可见、公开题库不可见、直查 404、试运行 404、提交 404）
    assert (await client.get("/api/v1/assignments", headers=s1_hdr)).json() == []
    assert (await client.get("/api/v1/problems/public", headers=s1_hdr)).json()["total"] == 0
    assert (await client.get(f"/api/v1/assignments/{p1_id}", headers=s1_hdr)).status_code == 404
    assert (
        await client.post(
            f"/api/v1/assignments/{p1_id}/dry-run",
            headers=s1_hdr,
            json={"filename": "solution.py", "source_code": "def solve(x): return x*2"},
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/assignments/{p1_id}/submissions/stream",
            headers=s1_hdr,
            json={"filename": "solution.py", "source_code": "def solve(x): return x*2"},
        )
    ).status_code == 404

    # 3. 组题校验：权重不为 100% -> 422；拉取草稿题 -> 400
    bad_weight = await client.post(
        "/api/v1/teacher/sets",
        headers=t1_hdr,
        json={
            "title": "坏权重套题",
            "is_published": True,
            "class_ids": [c1_id],
            "items": [
                {"source_problem_id": p1_id, "weight_percent": 30, "sort_order": 0},
                {"source_problem_id": p2_id, "weight_percent": 30, "sort_order": 1},
            ],
        },
    )
    assert bad_weight.status_code == 422

    bad_draft = await client.post(
        "/api/v1/teacher/sets",
        headers=t1_hdr,
        json={
            "title": "含草稿题套题",
            "is_published": True,
            "class_ids": [c1_id],
            "items": [{"source_problem_id": draft_id, "weight_percent": 100, "sort_order": 0}],
        },
    )
    assert bad_draft.status_code == 400

    # 正常组题：40% + 60% = 100%，先只发布给 1 班（验证分班可见性隔离）
    future_dl = (datetime.now(UTC) + timedelta(days=7)).isoformat()
    set_resp = await client.post(
        "/api/v1/teacher/sets",
        headers=t1_hdr,
        json={
            "title": "第一周综合套题",
            "description_md": "两道题加权 40% / 60%",
            "deadline": future_dl,
            "is_published": True,
            "class_ids": [c1_id],
            "items": [
                {"source_problem_id": p1_id, "weight_percent": 40, "sort_order": 0},
                {"source_problem_id": p2_id, "weight_percent": 60, "sort_order": 1},
            ],
        },
    )
    assert set_resp.status_code == 201
    set_data = set_resp.json()
    set_id = set_data["id"]
    item1_asg_id = set_data["items"][0]["assignment_id"]
    item2_asg_id = set_data["items"][1]["assignment_id"]
    # 快照隔离：副本 ID 与原题 ID 必须不同
    assert item1_asg_id != p1_id
    assert item2_asg_id != p2_id

    # 修改题库原题 A 的标题，验证已发布套题快照不受影响
    upd_bank = await client.put(
        f"/api/v1/teacher/bank/{p1_id}",
        headers=t1_hdr,
        json=_sample_bank_ready_payload("题库原题 A（改名后）", threshold=85.0),
    )
    assert upd_bank.status_code == 200
    assert (
        await client.get(f"/api/v1/teacher/sets/{set_id}", headers=t1_hdr)
    ).json()["items"][0]["title"] == "题库原题 A"

    # 验证分班隔离：s1 (1 班) 可见此套题；s2 (2 班) 不可见此套题且无法访问其快照题
    s1_sets = (await client.get("/api/v1/sets", headers=s1_hdr)).json()
    assert len(s1_sets) == 1
    assert s1_sets[0]["id"] == set_id
    assert (await client.get("/api/v1/sets", headers=s2_hdr)).json() == []
    assert (await client.get(f"/api/v1/sets/{set_id}", headers=s2_hdr)).status_code == 404
    other_asg_resp = await client.get(f"/api/v1/assignments/{item1_asg_id}", headers=s2_hdr)
    assert other_asg_resp.status_code == 404
    # 公开题库依然为空（套题副本绝不泄露到公开题库）
    assert (await client.get("/api/v1/problems/public", headers=s1_hdr)).json()["total"] == 0

    # 验证 s1 获取套题快照题详情时附带 set_context
    asg1_detail = (await client.get(f"/api/v1/assignments/{item1_asg_id}", headers=s1_hdr)).json()
    assert asg1_detail["set_context"]["set_id"] == set_id
    assert asg1_detail["set_context"]["weight_percent"] == 40.0
    assert len(asg1_detail["set_context"]["siblings"]) == 2

    # 4. s1 做第 1 题：先 60 分未达标 (阈值 70)，再 75 达标，再 92 达标，再 84 达标
    async def _submit_code(asg_id: str, score: float) -> str:
        resp = await client.post(
            f"/api/v1/assignments/{asg_id}/submissions/stream",
            headers=s1_hdr,
            json={
                "filename": "solution.py",
                "source_code": f"# SCORE={score}\ndef solve(x: int) -> int:\n    return x * 2\n",
            },
        )
        assert resp.status_code == 200
        return resp.text

    await _submit_code(item1_asg_id, 60.0)
    d_after_60 = (await client.get(f"/api/v1/sets/{set_id}", headers=s1_hdr)).json()
    assert d_after_60["ai_passed_count"] == 0
    assert d_after_60["can_submit"] is False

    await _submit_code(item1_asg_id, 75.0)
    await _submit_code(item1_asg_id, 92.0)
    await _submit_code(item1_asg_id, 84.0)

    # 单题 AI 达标后绝不进入原单题教师核验队列
    single_queue = (await client.get("/api/v1/teacher/reviews/queue", headers=t1_hdr)).json()
    assert single_queue["total"] == 0

    # 验证历史最高分逻辑：第 1 题取 92.0（不是最后一次 84.0），且因第 2 题未完成禁止整组提交
    d_mid = (await client.get(f"/api/v1/sets/{set_id}", headers=s1_hdr)).json()
    assert d_mid["ai_passed_count"] == 1
    assert d_mid["items"][0]["best_ai_score"] == 92.0
    assert d_mid["items"][0]["weighted_ai_score"] == 36.8
    assert d_mid["can_submit"] is False
    assert (await client.post(f"/api/v1/sets/{set_id}/submit", headers=s1_hdr)).status_code == 400

    # 5. s1 完成第 2 题（AI 80 分 >= 阈值 75）-> 加权总分 = 92*0.4 + 80*0.6 = 84.80
    await _submit_code(item2_asg_id, 80.0)
    d_ready = (await client.get(f"/api/v1/sets/{set_id}", headers=s1_hdr)).json()
    assert d_ready["ai_passed_count"] == 2
    assert d_ready["current_ai_weighted_score"] == 84.8
    assert d_ready["can_submit"] is True

    sub_set_resp = await client.post(f"/api/v1/sets/{set_id}/submit", headers=s1_hdr)
    assert sub_set_resp.status_code == 200
    sub_set_data = sub_set_resp.json()
    assert sub_set_data["status"] == "pending_teacher"
    assert sub_set_data["ai_weighted_score"] == 84.8
    set_sub_id = sub_set_data["set_submission_id"]

    # 提交整组后锁定单题再提交 -> 409
    locked_resp = await client.post(
        f"/api/v1/assignments/{item1_asg_id}/submissions/stream",
        headers=s1_hdr,
        json={"filename": "solution.py", "source_code": "# SCORE=99\ndef solve(x): return x*2\n"},
    )
    assert locked_resp.status_code == 409

    # 6. 教师人工核验台：查看队列与详情 -> 勾选第 2 题需修改并打回
    q_resp = await client.get(
        "/api/v1/teacher/set-reviews/queue",
        headers=t1_hdr,
        params={"class_id": c1_id, "status": "pending_teacher"},
    )
    assert q_resp.status_code == 200
    assert q_resp.json()["pending_total_count"] == 1
    assert q_resp.json()["items"][0]["set_submission_id"] == set_sub_id

    det_resp = await client.get(f"/api/v1/teacher/set-reviews/{set_sub_id}", headers=t1_hdr)
    assert det_resp.status_code == 200
    assert det_resp.json()["items"][0]["ai_score"] == 92.0
    assert det_resp.json()["items"][1]["ai_score"] == 80.0

    ret_resp = await client.post(
        f"/api/v1/teacher/set-reviews/{set_sub_id}",
        headers=t1_hdr,
        json={
            "decision": "returned",
            "revision_assignment_ids": [item2_asg_id],
            "teacher_comment": "第 2 题请优化变量命名后重交",
        },
    )
    assert ret_resp.status_code == 200
    assert ret_resp.json()["status"] == "returned"

    # 打回后：第 1 题保留 92 分已达标，第 2 题需重做（can_submit=False）
    d_ret = (await client.get(f"/api/v1/sets/{set_id}", headers=s1_hdr)).json()
    assert d_ret["status"] == "returned"
    assert d_ret["items"][0]["is_ai_passed"] is True
    assert d_ret["items"][1]["is_ai_passed"] is False
    assert d_ret["items"][1]["needs_revision"] is True
    assert d_ret["can_submit"] is False

    # 学生重做第 2 题拿到 90 分并重新整组提交 -> AI 加权总分 = 92*0.4 + 90*0.6 = 90.80
    await _submit_code(item2_asg_id, 90.0)
    resub_resp = await client.post(f"/api/v1/sets/{set_id}/submit", headers=s1_hdr)
    assert resub_resp.status_code == 200
    assert resub_resp.json()["ai_weighted_score"] == 90.8
    assert resub_resp.json()["attempt_count"] == 2

    # 教师终审通过：第 1 题调 95 分、第 2 题采纳 90 分 -> 最终加权总分 92.00
    pass_resp = await client.post(
        f"/api/v1/teacher/set-reviews/{set_sub_id}",
        headers=t1_hdr,
        json={
            "decision": "correct",
            "item_scores": [{"assignment_id": item1_asg_id, "final_score": 95.0}],
            "teacher_comment": "两题完成度都很高，第 1 题结构优雅加分！",
        },
    )
    assert pass_resp.status_code == 200
    assert pass_resp.json()["status"] == "correct"
    assert pass_resp.json()["final_weighted_score"] == 92.0

    # 套题学情统计 & 学生个人中心「我的班级」验证
    stats_resp = await client.get(
        f"/api/v1/teacher/sets/{set_id}/stats",
        headers=t1_hdr,
        params={"class_id": c1_id},
    )
    assert stats_resp.status_code == 200
    st_data = stats_resp.json()
    assert st_data["total_students"] == 2
    assert st_data["correct_count"] == 1
    assert st_data["avg_final_weighted_score"] == 92.0

    prof_resp = await client.get("/api/v1/profile/overview", headers=s1_hdr)
    assert prof_resp.status_code == 200
    prof_classes = prof_resp.json()["classes"]
    assert len(prof_classes) == 1
    assert prof_classes[0]["class_name"] == "23软工1班"
    assert prof_classes[0]["class_no"] == "SE23-1"
    assert prof_classes[0]["passed_count"] == 1
