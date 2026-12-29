"""Context7 全栈代码审查发现的 P0/P1/P2/P3 修复项零依赖离线回归测试集。

覆盖项（均无需外部 PostgreSQL / Docker Daemon 即可确定性执行）：
- P0-1: 公开训练 0-LLM 判题命中静态错误/警告（含 end_col=None 与超长消息）不抛 ValidationError
- P1-1: LLM_MAX_RETRIES=0 遵循 OpenAI SDK 惯例与 Settings 无缝贯通
- P1-3: PyJWT 2.x 分算法（HS256/HS384/HS512）RFC 7518 §3.2 密钥最小字节长度与 safe_model_dump 脱敏
- P1-4: 慢沙箱 / ZIP / SSE 路由依赖图零长生命周期 yield get_db_session 驻留
- P1-5: 测试用例硬上限统一对齐 50 组（ZIP 解析、发题、私有题库草稿/已完成、参考答案验题）
- P2-1: docker-py wait(timeout=...)、logs(stream=True) 有界截断、remove(force=True, v=True)
- P2-2: Assignment ORM 索引元数据与 0005 迁移一致（idx_assignments_scope_teacher）
"""

from __future__ import annotations

import io
import time
import zipfile
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.core.config import (
    MIN_PRODUCTION_JWT_SECRET_BYTES_BY_ALG,
    Settings,
)
from app.core.database import get_db_session
from app.core.security import create_access_token, decode_access_token
from app.main import create_app
from app.models.assignment import Assignment
from app.schemas.assignments import MAX_TEST_CASE_COUNT, AssignmentCreateRequest
from app.schemas.bank import BankProblemUpsertRequest
from app.schemas.enums import AssignmentLanguage, BankProblemStatus
from app.schemas.teacher import TeacherVerifyCasesRequest
from app.services.review_service import _execute_public_training_judge
from app.services.testcase_zip_service import MAX_CASE_COUNT, parse_testcases_zip
from review_engine import sandbox_runner
from review_engine.llm_client import AsyncLLMClient
from review_engine.schemas import (
    EntrySignatureSpec,
    ReviewContext,
    RubricDimensionSpec,
    SandboxTestCaseSpec,
    StageEvent,
    StaticAnalysisResult,
    StaticIssue,
)


def _collect_dependency_callables(dependant: Dependant) -> set[Any]:
    callables: set[Any] = set()
    if dependant.call is not None:
        callables.add(dependant.call)
    for sub in dependant.dependencies:
        callables.update(_collect_dependency_callables(sub))
    return callables


def _iter_api_routes(routes: list[Any], prefix: str = "") -> list[tuple[str, APIRoute]]:
    found: list[tuple[str, APIRoute]] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append((prefix + route.path, route))
        elif hasattr(route, "original_router"):
            inc_prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
            found.extend(_iter_api_routes(route.original_router.routes, prefix + inc_prefix))
    return found


def _build_cases(count: int) -> list[SandboxTestCaseSpec]:
    return [
        SandboxTestCaseSpec(
            case_id=f"c_{i}",
            name=f"case {i}",
            is_public=(i == 1),
            input="1 2\n",
            expected="3\n",
        )
        for i in range(1, count + 1)
    ]


# ==============================================================================
# P0-1: 公开日常训练静态错误 / Ruff 警告不再触发 CodeAnnotation ValidationError
# ==============================================================================


@pytest.mark.asyncio
async def test_p0_public_training_judge_handles_static_issues_without_validation_error() -> None:
    """命中语法错误（end_col=None）及超长消息时，公开训练判题正常短路返回合法 CodeAnnotation。"""
    events: list[StageEvent] = []

    async def _emit(ev: StageEvent) -> None:
        events.append(ev)

    fake_static = StaticAnalysisResult(
        language="python",
        syntax_valid=False,
        signature_mismatch=False,
        issues=[
            StaticIssue(
                source="ast",
                code="SYNTAX_ERROR",
                severity="error",
                line=1,
                col=5,
                end_line=None,
                end_col=None,
                message="invalid syntax " + ("X" * 450),
            ),
            StaticIssue(
                source="ruff",
                code="E501_" + ("A" * 58),
                severity="warning",
                line=2,
                col=1,
                end_line=2,
                end_col=None,
                message="line too long " + ("Y" * 450),
            ),
        ],
        issue_lines=[1, 2],
    )

    ctx = ReviewContext(
        assignment_title="公开训练两数之和",
        problem_description="返回两数之和",
        language="python",
        filename="solution.py",
        source_code="def solve(a, b)\n    return a + b\n",
        entry_signature=EntrySignatureSpec(name="solve", required_args=2, total_args=2),
        rubric=[
            RubricDimensionSpec(
                item_id="correctness",
                title="正确性",
                max_score=100.0,
                criteria="通过全部样例",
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
    )

    with patch(
        "app.services.review_service.analyze_static",
        new=AsyncMock(return_value=fake_static),
    ):
        output = await _execute_public_training_judge(
            context=ctx,
            emit=_emit,
            sandbox_config=sandbox_runner.get_sandbox_config(),
            t0=time.perf_counter(),
        )

    assert output.report.short_circuited is True
    assert len(output.report.annotations) == 1
    ann = output.report.annotations[0]
    assert ann.col_start >= 1
    assert ann.col_end >= ann.col_start
    assert ann.rubric_item_id == "public_training"
    assert 1 <= len(ann.title) <= 80
    assert 1 <= len(ann.diagnosis) <= 400
    assert 1 <= len(ann.evidence_source) <= 80
    assert any(ev.event_type == "annotation" for ev in events)


# ==============================================================================
# P1-1: Settings(LLM_MAX_RETRIES=0) 与 AsyncLLMClient OpenAI 惯例贯通
# ==============================================================================


def test_p1_settings_llm_max_retries_zero_constructs_client_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    cfg = Settings(_env_file=None)
    assert cfg.LLM_MAX_RETRIES == 0

    client = AsyncLLMClient(api_key="", max_retries=cfg.LLM_MAX_RETRIES)
    assert client.max_retries == 0


# ==============================================================================
# P1-3: PyJWT 分算法最小密钥长度（HS256>=32B, HS384>=48B, HS512>=64B）与脱敏导出
# ==============================================================================


@pytest.mark.parametrize(
    ("alg", "too_short_len", "valid_len"),
    [
        ("HS256", 31, 32),
        ("HS384", 47, 48),
        ("HS512", 63, 64),
    ],
)
def test_p1_jwt_secret_minimum_length_per_algorithm(
    monkeypatch: pytest.MonkeyPatch,
    alg: str,
    too_short_len: int,
    valid_len: int,
) -> None:
    assert MIN_PRODUCTION_JWT_SECRET_BYTES_BY_ALG[alg] == valid_len

    strong_pg = "ProdStrongPgPwd_2026!"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_ALGORITHM", alg)
    monkeypatch.setenv("POSTGRES_PASSWORD", strong_pg)
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+asyncpg://educode:{strong_pg}@127.0.0.1:5432/educode_db",
    )
    monkeypatch.setenv("ALLOW_DEMO_ACCOUNTS", "false")

    short_secret = "K" * too_short_len
    monkeypatch.setenv("JWT_SECRET", short_secret)
    with pytest.raises(ValidationError) as exc_short:
        Settings(_env_file=None)
    assert f"{valid_len} 字节" in str(exc_short.value)
    assert short_secret not in str(exc_short.value)

    valid_secret = "V" * valid_len
    monkeypatch.setenv("JWT_SECRET", valid_secret)
    monkeypatch.setenv("LLM_API_KEY", "sk-secret-prod-key")
    prod_cfg = Settings(_env_file=None)

    dumped = prod_cfg.safe_model_dump()
    assert dumped["JWT_SECRET"] == "***"
    assert dumped["POSTGRES_PASSWORD"] == "***"
    assert dumped["DATABASE_URL"] == "***"
    assert dumped["LLM_API_KEY"] == "***"

    with patch("app.core.security.settings", prod_cfg):
        token, _ = create_access_token("00000000-0000-0000-0000-000000000001", "teacher")
        payload = decode_access_token(token)
        assert payload["sub"] == "00000000-0000-0000-0000-000000000001"


# ==============================================================================
# P1-4: 慢沙箱 / ZIP / SSE 路由绝不绑定长生命周期 yield get_db_session
# ==============================================================================


def test_p1_slow_sandbox_and_zip_routes_do_not_hold_yield_db_session() -> None:
    app = create_app(enable_background_tasks=False)
    target_routes = {
        ("GET", "/api/v1/teacher/assignments/testcases-template-zip"),
        ("POST", "/api/v1/teacher/assignments/parse-testcases-zip"),
        ("POST", "/api/v1/teacher/assignments/verify-cases"),
        ("POST", "/api/v1/assignments/{assignment_id}/dry-run"),
        ("POST", "/api/v1/assignments/{assignment_id}/custom-run"),
        ("POST", "/api/v1/assignments/{assignment_id}/submissions/stream"),
        ("POST", "/api/v1/teacher/reviews/{submission_id}/run"),
    }

    found_routes: set[tuple[str, str]] = set()
    for full_path, route in _iter_api_routes(list(app.routes)):
        for method in route.methods:
            key = (method, full_path)
            if key in target_routes:
                found_routes.add(key)
                dep_calls = _collect_dependency_callables(route.dependant)
                assert get_db_session not in dep_calls, (
                    f"路由 {method} {full_path} 不应持有长生命周期 yield get_db_session"
                )

    assert found_routes == target_routes


# ==============================================================================
# P1-5: 测试用例上限全栈统一为 50 组
# ==============================================================================


def test_p1_test_case_limit_unified_to_50() -> None:
    assert MAX_TEST_CASE_COUNT == 50
    assert MAX_CASE_COUNT == 50

    # 1) ZIP 解析：50 组通过，51 组返回 400
    def _make_zip(n: int) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for i in range(1, n + 1):
                zf.writestr(f"{i}.in", f"{i} 1\n".encode())
                zf.writestr(f"{i}.out", f"{i + 1}\n".encode())
        return buf.getvalue()

    ok_zip = parse_testcases_zip(_make_zip(50), AssignmentLanguage.CPP)
    assert len(ok_zip.parsed_cases) == 50

    with pytest.raises(HTTPException) as exc_zip:
        parse_testcases_zip(_make_zip(51), AssignmentLanguage.CPP)
    assert exc_zip.value.status_code == 400
    assert "50" in str(exc_zip.value.detail)

    # 2) AssignmentCreateRequest / BankProblemUpsertRequest / TeacherVerifyCasesRequest
    rubric = [
        RubricDimensionSpec(item_id="c", title="正确性", max_score=100.0, criteria="通过测试")
    ]
    cases_50 = _build_cases(50)
    cases_51 = _build_cases(51)

    AssignmentCreateRequest(
        title="测试题",
        description_md="描述",
        language=AssignmentLanguage.CPP,
        starter_code="int main(){return 0;}",
        rubric_config=rubric,
        test_cases_config=cases_50,
    )
    with pytest.raises(ValidationError):
        AssignmentCreateRequest(
            title="测试题",
            description_md="描述",
            language=AssignmentLanguage.CPP,
            starter_code="int main(){return 0;}",
            rubric_config=rubric,
            test_cases_config=cases_51,
        )

    BankProblemUpsertRequest(
        title="草稿题",
        language=AssignmentLanguage.CPP,
        test_cases_config=cases_50,
        bank_status=BankProblemStatus.DRAFT,
    )
    with pytest.raises(ValidationError):
        BankProblemUpsertRequest(
            title="草稿题",
            language=AssignmentLanguage.CPP,
            test_cases_config=cases_51,
            bank_status=BankProblemStatus.DRAFT,
        )

    TeacherVerifyCasesRequest(
        language=AssignmentLanguage.CPP,
        reference_solution="int main(){return 0;}",
        test_cases_config=cases_50,
    )
    with pytest.raises(ValidationError):
        TeacherVerifyCasesRequest(
            language=AssignmentLanguage.CPP,
            reference_solution="int main(){return 0;}",
            test_cases_config=cases_51,
        )


# ==============================================================================
# P2-1 & P2-2: Docker 日志有界读取、wait(timeout=...)、remove(v=True) 与 ORM 索引同步
# ==============================================================================


def test_p2_bounded_container_log_reader_caps_stream_and_closes_handle() -> None:
    closed = False

    class _FakeStream:
        def __init__(self) -> None:
            self._count = 0

        def __iter__(self) -> _FakeStream:
            return self

        def __next__(self) -> bytes:
            self._count += 1
            if self._count > 100:
                raise StopIteration
            return b"A" * 100

        def close(self) -> None:
            nonlocal closed
            closed = True

    fake_container = MagicMock()
    fake_container.logs.return_value = _FakeStream()

    result = sandbox_runner._read_container_logs_bounded(
        fake_container,
        stdout=False,
        stderr=True,
        max_bytes=250,
    )
    assert len(result) == 250
    assert result == b"A" * 250
    assert closed is True
    fake_container.logs.assert_called_once_with(stdout=False, stderr=True, stream=True)


@pytest.mark.asyncio
async def test_p2_execute_in_hardened_container_passes_wait_timeout_and_remove_volumes() -> None:
    fake_container = MagicMock()
    fake_container.wait.return_value = {"StatusCode": 0}
    fake_container.attrs = {"State": {"OOMKilled": False}}
    fake_container.logs.side_effect = [iter([b"hello\n"]), iter([b""])]

    fake_client = MagicMock()
    fake_client.containers.create.return_value = fake_container

    with patch.object(
        sandbox_runner,
        "_get_docker_client",
        new=AsyncMock(return_value=fake_client),
    ):
        res = await sandbox_runner.execute_in_hardened_container(
            command=["python3", "-c", "print('hello')"],
            volumes={},
            timeout_sec=3.0,
        )

    assert res.exit_code == 0
    assert res.stdout == "hello\n"
    fake_container.wait.assert_called_once_with(timeout=5.0)
    fake_container.remove.assert_called_once_with(force=True, v=True)


def test_p2_assignment_orm_metadata_contains_scope_teacher_index() -> None:
    idx_map = {idx.name: [col.name for col in idx.columns] for idx in Assignment.__table__.indexes}
    assert idx_map.get("idx_assignments_scope_teacher") == ["scope", "teacher_id"]
