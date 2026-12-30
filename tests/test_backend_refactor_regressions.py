"""后端架构重构与 P0 缺陷修复专项回归测试集。

覆盖项：
1. 删除名下有作业的教师账号返回 409 Conflict（禁止裸 500 ForeignKeyViolation）。
2. 管理员 recover-zombies 运维接口返回真实的 recovered_submission_ids。
3. 正常结束的 POST-SSE 评审流不再触发冗余 mark_submission_failed_tx 补偿回查。
4. 公开日常训练 POST-SSE 流直接跳过 AI 评审缓存查询，零额外数据库查询。
5. finalize_submission_review_tx2 在 set_state_blocked=True 时输出准确的套题状态拦截文案。
6. 教师单题核验队列 pending_total_count 严格排除套题子题（scope='set_item'）。
7. 班级批量导生准确识别管理员账号为「管理员账号」（而非误报「教师账号」）。
8. X-Request-ID 请求追踪中间件自动生成与透传，PathTraversalError 统一映射为 HTTP 400。
9. 排行榜 SQL ROW_NUMBER() 窗口函数在超过 10 人时精准返回 Top 10 与第 12 名本人排名。
10. 管理员用户列表与班级可选学生列表 SQL ILIKE 通配符（% / _ / \\）安全转义。
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db_session, get_db_session_factory
from app.core.security import create_access_token, hash_password
from app.main import create_app
from app.models import (
    Assignment,
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    ClassStudent,
    CourseClass,
    SetSubmission,
    Submission,
    TeacherReview,
    User,
)
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentScope,
    SetSubmissionStatus,
    SubmissionStatus,
    TeacherDecision,
    UserRole,
)
from app.services import review_service
from app.services.review.stream_tx import PreparedStreamReview, finalize_submission_review_tx2
from db_helpers import create_clean_test_engine
from review_engine.schemas import (
    CaseExecutionResult,
    EntrySignatureSpec,
    GuardrailAudit,
    PathTraversalError,
    PipelineExecutionOutput,
    ReviewContext,
    ReviewResultSchema,
    RubricDimensionSpec,
    RubricItemScore,
    SandboxRunResult,
    SandboxTestCaseSpec,
    StageEvent,
    StaticAnalysisResult,
    ToolEvidenceBundle,
)


@pytest.fixture
async def refactor_api_env() -> AsyncGenerator[dict[str, Any], None]:
    engine = await create_clean_test_engine()
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    app = create_app(enable_background_tasks=False)

    @app.get("/api/v1/_test/path-traversal")
    async def _raise_path_traversal() -> dict[str, str]:
        raise PathTraversalError("非法路径穿越测试")

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_db_session_factory] = lambda: session_factory

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield {
            "app": app,
            "client": client,
            "session_factory": session_factory,
        }

    await engine.dispose()


def _auth_header(user: User) -> dict[str, str]:
    token, _ = create_access_token(str(user.id), user.role)
    return {"Authorization": f"Bearer {token}"}


def _make_passing_output(score: float = 92.0) -> PipelineExecutionOutput:
    static_res = StaticAnalysisResult(
        language="python",
        syntax_valid=True,
        signature_mismatch=False,
        issues=[],
        issue_lines=[],
    )
    tests_res = SandboxRunResult(
        ok=True,
        status="ok",
        exit_code=0,
        duration_ms=25,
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
                case_id="pub_1",
                is_public=True,
                passed=True,
                input="[1, 2]",
                expected="3",
                actual="3",
            )
        ],
    )
    report = ReviewResultSchema(
        overall_score=score,
        pass_rate=1.0,
        rubric_scores=[
            RubricItemScore(
                item_id="correctness",
                title="正确性",
                awarded_score=score,
                max_score=100.0,
                rationale="逻辑清晰且通过测试",
            )
        ],
        annotations=[],
        summary_markdown="实现正确，代码简洁清晰。",
        guardrail_audit=GuardrailAudit(),
        short_circuited=False,
        signature_gated=False,
        is_degraded=False,
        total_tokens=120,
        latency_ms=80,
    )
    return PipelineExecutionOutput(
        report=report,
        tool_evidence=ToolEvidenceBundle(static=static_res, tests=tests_res),
    )


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    parsed: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.split("\n\n"):
        if not block.strip() or block.strip().startswith(":"):
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            parsed.append((event_name, json.loads("\n".join(data_lines))))
    return parsed


@pytest.mark.asyncio
async def test_delete_teacher_with_assignments_returns_409_not_500(
    refactor_api_env: dict[str, Any],
) -> None:
    """删除名下有关联作业的教师应返回 409 Conflict 且保留教师账号，不抛 500。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]

    async with sf() as db:
        admin = User(
            username="adm_fk",
            display_name="管理员",
            role=UserRole.ADMIN.value,
            password_hash=hash_password("Pass1234!"),
        )
        teacher = User(
            username="teacher_fk",
            display_name="张老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([admin, teacher])
        await db.flush()
        asg = Assignment(
            teacher_id=teacher.id,
            title="关联作业",
            description_md="测试",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(a, b):\n    return a + b\n",
            entry_signature={"name": "solve", "required_args": 2, "total_args": 2},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1, 2], "expected": 3}
            ],
            is_published=True,
            deadline=datetime.now(UTC) + timedelta(days=3),
        )
        db.add(asg)
        await db.commit()

    resp = await client.delete(f"/api/v1/admin/users/{teacher.id}", headers=_auth_header(admin))
    assert resp.status_code == 409
    assert "作业" in resp.json()["detail"]

    async with sf() as db:
        still_there = await db.get(User, teacher.id)
        assert still_there is not None


@pytest.mark.asyncio
async def test_admin_recover_zombies_returns_real_submission_ids(
    refactor_api_env: dict[str, Any],
) -> None:
    """管理员执行 recover-zombies 应返回实际回收的 submission UUID 列表。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]

    now = datetime.now(UTC)
    async with sf() as db:
        admin = User(
            username="adm_zb",
            display_name="管理员",
            role=UserRole.ADMIN.value,
            password_hash=hash_password("Pass1234!"),
        )
        teacher = User(
            username="teacher_zb",
            display_name="李老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_zb",
            display_name="王同学",
            student_no="20238801",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([admin, teacher, student])
        await db.flush()
        asg = Assignment(
            teacher_id=teacher.id,
            title="僵尸回收测试题",
            description_md="测试",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(x):\n    return x\n",
            entry_signature={"name": "solve", "required_args": 1, "total_args": 1},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1], "expected": 1}
            ],
            is_published=True,
            deadline=now + timedelta(days=3),
        )
        db.add(asg)
        await db.flush()
        zombie = Submission(
            assignment_id=asg.id,
            student_id=student.id,
            version_no=1,
            filename="solution.py",
            source_code="def solve(x):\n    return x\n",
            code_sha256="a" * 64,
            status=SubmissionStatus.AI_REVIEWING.value,
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=10),
        )
        db.add(zombie)
        await db.commit()
        zombie_id = zombie.id

    resp = await client.post(
        "/api/v1/admin/maintenance/recover-zombies",
        headers=_auth_header(admin),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["recovered_count"] == 1
    assert body["recovered_submission_ids"] == [str(zombie_id)]

    async with sf() as db:
        reloaded = await db.get(Submission, zombie_id)
        assert reloaded is not None
        assert reloaded.status == SubmissionStatus.FAILED.value


@pytest.mark.asyncio
async def test_normal_sse_stream_skips_redundant_mark_failed_compensation(
    refactor_api_env: dict[str, Any],
) -> None:
    """正常完成的 POST-SSE 评审流不应触发冗余的 mark_submission_failed_tx 补偿回查。"""
    app = refactor_api_env["app"]
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]

    now = datetime.now(UTC)
    async with sf() as db:
        teacher = User(
            username="teacher_sse",
            display_name="赵老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_sse",
            display_name="孙同学",
            student_no="20238802",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([teacher, student])
        await db.flush()
        asg = Assignment(
            teacher_id=teacher.id,
            title="正常流无冗余回查题",
            description_md="返回两数之和",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(a, b):\n    return a + b\n",
            entry_signature={"name": "solve", "required_args": 2, "total_args": 2},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1, 2], "expected": 3}
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            is_published=True,
            deadline=now + timedelta(days=3),
        )
        db.add(asg)
        await db.commit()
        asg_id = asg.id

    class _FakePipeline:
        async def execute(
            self,
            ctx: ReviewContext,
            emit: Any = None,
        ) -> PipelineExecutionOutput:
            if emit is not None:
                await emit(
                    StageEvent(
                        event_type="stage_progress",
                        step_name="pre_check",
                        payload={"message": "ok"},
                        duration_ms=5,
                    )
                )
            return _make_passing_output(92.0)

    app.dependency_overrides[review_service.get_review_pipeline] = lambda: _FakePipeline()
    try:
        with patch(
            "app.services.review_service.mark_submission_failed_tx",
            wraps=review_service.mark_submission_failed_tx,
        ) as mark_failed_spy:
            resp = await client.post(
                f"/api/v1/assignments/{asg_id}/submissions/stream",
                headers=_auth_header(student),
                json={
                    "filename": "solution.py",
                    "source_code": "def solve(a, b):\n    return a + b\n",
                },
            )
            assert resp.status_code == 200
            events = _parse_sse_events(resp.text)
            done_events = [payload for ev, payload in events if ev == "done"]
            assert len(done_events) == 1
            assert done_events[0]["payload"]["status"] == SubmissionStatus.PENDING_TEACHER.value
            assert mark_failed_spy.call_count == 0
    finally:
        app.dependency_overrides.pop(review_service.get_review_pipeline, None)


@pytest.mark.asyncio
async def test_public_training_sse_stream_skips_ai_cache_lookup(
    refactor_api_env: dict[str, Any],
) -> None:
    """公开日常训练走 0-LLM 确定性判题，不应白查 AI 评审缓存。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]

    async with sf() as db:
        teacher = User(
            username="teacher_pub_nc",
            display_name="周老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_pub_nc",
            display_name="钱同学",
            student_no="20238803",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([teacher, student])
        await db.flush()
        asg = Assignment(
            teacher_id=teacher.id,
            title="公开训练无缓存查询题",
            description_md="返回两数之和",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(a, b):\n    return a + b\n",
            entry_signature={"name": "solve", "required_args": 2, "total_args": 2},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1, 2], "expected": 3}
            ],
            is_published=True,
            scope=AssignmentScope.PUBLIC.value,
            deadline=None,
        )
        db.add(asg)
        await db.commit()
        asg_id = asg.id

    fake_static = StaticAnalysisResult(
        language="python",
        syntax_valid=True,
        signature_mismatch=False,
        issues=[],
        issue_lines=[],
    )
    fake_tests = _make_passing_output(0.0).tool_evidence.tests
    assert fake_tests is not None

    with (
        patch(
            "app.services.review_service._find_reusable_cached_review_output",
            new=AsyncMock(return_value=None),
        ) as cache_spy,
        patch(
            "app.services.review_service.analyze_static",
            new=AsyncMock(return_value=fake_static),
        ),
        patch(
            "app.services.review_service.run_tests_in_sandbox",
            new=AsyncMock(return_value=fake_tests),
        ),
    ):
        resp = await client.post(
            f"/api/v1/assignments/{asg_id}/submissions/stream",
            headers=_auth_header(student),
            json={
                "filename": "solution.py",
                "source_code": "def solve(a, b):\n    return a + b\n",
            },
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        done_events = [payload for ev, payload in events if ev == "done"]
        assert len(done_events) == 1
        assert done_events[0]["payload"]["status"] == SubmissionStatus.CORRECT.value
        assert cache_spy.call_count == 0


@pytest.mark.asyncio
async def test_finalize_tx2_set_state_blocked_returns_accurate_message(
    refactor_api_env: dict[str, Any],
) -> None:
    """套题子题在评审期间整组已送审锁定（set_state_blocked）时，应返回准确的套题锁定提示文案。"""
    sf = refactor_api_env["session_factory"]
    now = datetime.now(UTC)

    async with sf() as db:
        teacher = User(
            username="teacher_setblk",
            display_name="吴老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_setblk",
            display_name="郑同学",
            student_no="20238804",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([teacher, student])
        await db.flush()

        cls = CourseClass(teacher_id=teacher.id, name="测试1班", class_code="CLS-BLK01")
        db.add(cls)
        await db.flush()
        db.add(ClassStudent(class_id=cls.id, student_id=student.id))

        asg = Assignment(
            teacher_id=teacher.id,
            title="套题子题",
            description_md="求和",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(a, b):\n    return a + b\n",
            entry_signature={"name": "solve", "required_args": 2, "total_args": 2},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1, 2], "expected": 3}
            ],
            ai_pass_threshold=60.0,
            max_score=100.0,
            is_published=True,
            scope=AssignmentScope.SET_ITEM.value,
            deadline=now + timedelta(days=5),
        )
        db.add(asg)
        await db.flush()

        aset = AssignmentSet(
            teacher_id=teacher.id,
            title="第一周套题",
            description_md="说明",
            deadline=now + timedelta(days=5),
            is_published=True,
        )
        db.add(aset)
        await db.flush()
        db.add(AssignmentSetClass(set_id=aset.id, class_id=cls.id))
        db.add(
            AssignmentSetItem(
                set_id=aset.id,
                assignment_id=asg.id,
                sort_order=0,
                weight_percent=100.0,
            )
        )
        # 模拟整组作业在子题评审期间已被送审进入 pending_teacher
        db.add(
            SetSubmission(
                set_id=aset.id,
                student_id=student.id,
                status=SetSubmissionStatus.PENDING_TEACHER.value,
                attempt_count=1,
                submitted_at=now,
            )
        )
        sub = Submission(
            assignment_id=asg.id,
            student_id=student.id,
            version_no=1,
            filename="solution.py",
            source_code="def solve(a, b):\n    return a + b\n",
            code_sha256="b" * 64,
            status=SubmissionStatus.AI_REVIEWING.value,
        )
        db.add(sub)
        await db.commit()

        prepared = PreparedStreamReview(
            submission_id=sub.id,
            assignment_id=asg.id,
            student_id=student.id,
            version_no=1,
            ai_pass_threshold=60.0,
            is_set_item=True,
            set_id=aset.id,
            is_public_training=False,
            code_sha256="b" * 64,
            review_context=ReviewContext(
                assignment_title=asg.title,
                problem_description=asg.description_md,
                language="python",
                filename="solution.py",
                source_code=sub.source_code,
                entry_signature=EntrySignatureSpec(name="solve", required_args=2, total_args=2),
                rubric=[
                    RubricDimensionSpec(
                        item_id="correctness",
                        title="正确性",
                        max_score=100.0,
                        criteria="通过",
                    )
                ],
                test_cases=[
                    SandboxTestCaseSpec(
                        case_id="pub_1",
                        is_public=True,
                        input=[1, 2],
                        expected=3,
                    )
                ],
            ),
        )

    done = await finalize_submission_review_tx2(
        session_factory=sf,
        prepared=prepared,
        output=_make_passing_output(95.0),
        model_name="test-model",
    )
    assert done.status == SubmissionStatus.SUPERSEDED
    assert done.passed_ai_gate is False
    assert "所属作业套题在评审期间已提交终审" in done.message
    assert "未达过审门槛" not in done.message


@pytest.mark.asyncio
async def test_teacher_review_queue_pending_total_excludes_set_items(
    refactor_api_env: dict[str, Any],
) -> None:
    """教师单题核验队列 pending_total_count 必须排除 scope='set_item' 的套题子题。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]
    now = datetime.now(UTC)

    async with sf() as db:
        teacher = User(
            username="teacher_q",
            display_name="林老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        student = User(
            username="stu_q",
            display_name="何同学",
            student_no="20238805",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([teacher, student])
        await db.flush()

        standalone_asg = Assignment(
            teacher_id=teacher.id,
            title="独立单题",
            description_md="desc",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(x):\n    return x\n",
            entry_signature={"name": "solve", "required_args": 1, "total_args": 1},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1], "expected": 1}
            ],
            is_published=True,
            scope=AssignmentScope.STANDALONE.value,
            deadline=now + timedelta(days=3),
        )
        set_item_asg = Assignment(
            teacher_id=teacher.id,
            title="套题子题不应计入单题队列",
            description_md="desc",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(x):\n    return x\n",
            entry_signature={"name": "solve", "required_args": 1, "total_args": 1},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1], "expected": 1}
            ],
            is_published=True,
            scope=AssignmentScope.SET_ITEM.value,
            deadline=now + timedelta(days=3),
        )
        db.add_all([standalone_asg, set_item_asg])
        await db.flush()
        db.add_all(
            [
                Submission(
                    assignment_id=standalone_asg.id,
                    student_id=student.id,
                    version_no=1,
                    filename="solution.py",
                    source_code="def solve(x):\n    return x\n",
                    code_sha256="c" * 64,
                    status=SubmissionStatus.PENDING_TEACHER.value,
                ),
                Submission(
                    assignment_id=set_item_asg.id,
                    student_id=student.id,
                    version_no=1,
                    filename="solution.py",
                    source_code="def solve(x):\n    return x\n",
                    code_sha256="d" * 64,
                    status=SubmissionStatus.PENDING_TEACHER.value,
                ),
            ]
        )
        await db.commit()

    resp = await client.get(
        "/api/v1/teacher/reviews/queue?status=all",
        headers=_auth_header(teacher),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["pending_total_count"] == 1
    assert body["items"][0]["assignment_title"] == "独立单题"


@pytest.mark.asyncio
async def test_class_batch_add_distinguishes_admin_from_teacher(
    refactor_api_env: dict[str, Any],
) -> None:
    """班级批量添加学生遇到管理员账号时，应准确提示「管理员账号」而非「教师账号」。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]

    async with sf() as db:
        admin = User(
            username="20239999",
            display_name="系统超管",
            role=UserRole.ADMIN.value,
            password_hash=hash_password("Pass1234!"),
        )
        teacher = User(
            username="teacher_role_chk",
            display_name="黄老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([admin, teacher])
        await db.flush()
        cls = CourseClass(teacher_id=teacher.id, name="算法1班", class_code="CLS-ADMCHK")
        db.add(cls)
        await db.commit()
        cls_id = cls.id

    resp = await client.post(
        f"/api/v1/teacher/classes/{cls_id}/students",
        headers=_auth_header(teacher),
        json={"students": [{"student_no": "20239999", "display_name": "系统超管"}]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["invalid_count"] == 1
    assert "管理员账号" in body["invalid_items"][0]["reason"]
    assert "教师账号" not in body["invalid_items"][0]["reason"]


@pytest.mark.asyncio
async def test_request_id_middleware_and_path_traversal_exception_handler(
    refactor_api_env: dict[str, Any],
) -> None:
    """验证 X-Request-ID 自动生成与透传，以及全局 PathTraversalError -> 400 映射。"""
    client: AsyncClient = refactor_api_env["client"]

    r1 = await client.get("/health")
    assert r1.status_code == 200
    assert r1.headers.get("X-Request-ID")

    r2 = await client.get("/health", headers={"X-Request-ID": "trace-abc-001"})
    assert r2.status_code == 200
    assert r2.headers.get("X-Request-ID") == "trace-abc-001"

    r3 = await client.get("/api/v1/_test/path-traversal")
    assert r3.status_code == 400
    assert "非法路径穿越测试" in r3.json()["detail"]


@pytest.mark.asyncio
async def test_leaderboard_sql_window_ranking_beyond_top_10(
    refactor_api_env: dict[str, Any],
) -> None:
    """超过 10 人通过时，SQL ROW_NUMBER() 窗口函数精确返回 Top 10 及第 12 名本人排名。"""
    client: AsyncClient = refactor_api_env["client"]
    sf = refactor_api_env["session_factory"]
    now = datetime.now(UTC)

    async with sf() as db:
        teacher = User(
            username="teacher_lb",
            display_name="高老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add(teacher)
        await db.flush()
        asg = Assignment(
            teacher_id=teacher.id,
            title="排行榜窗口测试题",
            description_md="desc",
            language=AssignmentLanguage.PYTHON.value,
            starter_code="def solve(x):\n    return x\n",
            entry_signature={"name": "solve", "required_args": 1, "total_args": 1},
            rubric_config=[
                {"item_id": "correctness", "title": "正确性", "max_score": 100, "criteria": "通过"}
            ],
            test_cases_config=[
                {"case_id": "pub_1", "is_public": True, "input": [1], "expected": 1}
            ],
            is_published=True,
            deadline=now + timedelta(days=5),
        )
        db.add(asg)
        await db.flush()

        students: list[User] = []
        for idx in range(1, 13):
            stu = User(
                username=f"lb_stu_{idx:02d}",
                display_name=f"学生{idx:02d}",
                student_no=f"202377{idx:02d}",
                role=UserRole.STUDENT.value,
                password_hash=hash_password("Pass1234!"),
            )
            students.append(stu)
        db.add_all(students)
        await db.flush()

        for idx, stu in enumerate(students, start=1):
            sub = Submission(
                assignment_id=asg.id,
                student_id=stu.id,
                version_no=1,
                filename="solution.py",
                source_code="def solve(x):\n    return x\n",
                code_sha256=f"{idx:064x}",
                status=SubmissionStatus.CORRECT.value,
                created_at=now + timedelta(seconds=idx),
            )
            db.add(sub)
            await db.flush()
            db.add(
                TeacherReview(
                    submission_id=sub.id,
                    teacher_id=teacher.id,
                    decision=TeacherDecision.CORRECT.value,
                    final_score=float(101 - idx),  # 学生01=100分 ... 学生12=89分
                    teacher_comment="ok",
                    reviewed_at=now + timedelta(seconds=idx),
                )
            )
        await db.commit()
        asg_id = asg.id
        stu_12 = students[-1]

    # 以第 12 名学生视角查询
    resp = await client.get(
        f"/api/v1/assignments/{asg_id}/leaderboard",
        headers=_auth_header(stu_12),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["passed_count"] == 12
    assert body["participant_count"] == 12
    assert len(body["top_entries"]) == 10
    assert body["top_entries"][0]["rank_no"] == 1
    assert body["top_entries"][0]["final_score"] == 100.0
    assert body["top_entries"][9]["rank_no"] == 10
    assert body["top_entries"][9]["final_score"] == 91.0
    assert body["my_rank"] == 12
    assert body["my_final_score"] == 89.0
    assert "第 12 名" in body["my_status_hint"]

    # 确认总提交数依然完整（测试库无脏数据）
    async with sf() as db:
        cnt = len((await db.execute(select(Submission.id))).scalars().all())
        assert cnt == 12


@pytest.mark.asyncio
async def test_ilike_wildcard_escaping_in_admin_users_and_class_available_students(
    refactor_api_env: dict[str, Any],
) -> None:
    """管理员用户检索与班级可选学生检索必须转义 SQL LIKE 通配符（% / _ / \\）。"""
    client: AsyncClient = refactor_api_env["client"]
    sf: async_sessionmaker[AsyncSession] = refactor_api_env["session_factory"]

    async with sf() as db:
        admin = User(
            username="admin_like_test",
            display_name="管理员",
            role=UserRole.ADMIN.value,
            password_hash=hash_password("Pass1234!"),
        )
        teacher = User(
            username="T_like_test",
            display_name="林老师",
            role=UserRole.TEACHER.value,
            password_hash=hash_password("Pass1234!"),
        )
        stu_plain = User(
            username="2023880001",
            display_name="普通学生甲",
            student_no="2023880001",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        stu_underscore = User(
            username="stu_under_02",
            display_name="特例_下划线",
            student_no="2023880002",
            role=UserRole.STUDENT.value,
            password_hash=hash_password("Pass1234!"),
        )
        db.add_all([admin, teacher, stu_plain, stu_underscore])
        await db.flush()

        cls = CourseClass(
            teacher_id=teacher.id,
            name="通配符回归班",
            class_code="CLS-WILDC1",
        )
        db.add(cls)
        await db.commit()
        cls_id = cls.id

    # 1. 管理员搜索 "%" 不应匹配任何不含字面 % 的用户
    r_adm_pct = await client.get(
        "/api/v1/admin/users",
        params={"keyword": "%"},
        headers=_auth_header(admin),
    )
    assert r_adm_pct.status_code == 200
    assert r_adm_pct.json()["total"] == 0

    # 2. 管理员搜索 "_" 应仅命中包含字面 "_" 的账号/姓名，不得把普通学生也匹配出来
    r_adm_us = await client.get(
        "/api/v1/admin/users",
        params={"keyword": "_"},
        headers=_auth_header(admin),
    )
    assert r_adm_us.status_code == 200
    matched_usernames = {item["username"] for item in r_adm_us.json()["items"]}
    assert "stu_under_02" in matched_usernames
    assert "2023880001" not in matched_usernames

    # 3. 班级可选学生搜索 "%" 应返回空列表；搜索 "_" 仅命中 stu_under_02
    r_cls_pct = await client.get(
        f"/api/v1/teacher/classes/{cls_id}/available-students",
        params={"keyword": "%"},
        headers=_auth_header(teacher),
    )
    assert r_cls_pct.status_code == 200
    assert r_cls_pct.json() == []

    r_cls_us = await client.get(
        f"/api/v1/teacher/classes/{cls_id}/available-students",
        params={"keyword": "_"},
        headers=_auth_header(teacher),
    )
    assert r_cls_us.status_code == 200
    assert [u["username"] for u in r_cls_us.json()] == ["stu_under_02"]

