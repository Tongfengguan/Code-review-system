"""公开题库数据集 datasets/public_problems.json 结构契约、编译与全量用例校验。"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

from app.schemas.assignments import AssignmentCreateRequest
from app.scripts.seed_db import _load_seed_assignment_specs
from review_engine.schemas import RubricDimensionSpec, SandboxTestCaseSpec

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_PROBLEMS_PATH = REPO_ROOT / "datasets" / "public_problems.json"


def _load_public_problems() -> list[dict[str, Any]]:
    raw = json.loads(PUBLIC_PROBLEMS_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    return raw


def _normalize_stdout(raw: str) -> str:
    lines = [ln.rstrip() for ln in raw.replace("\r\n", "\n").splitlines()]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def test_public_problems_schema_and_seed_integration() -> None:
    """校验 5 道公开题库题目均为 C++、无截止时间、Rubric 满 100 分且可被 seed_db 加载。"""
    problems = _load_public_problems()
    assert len(problems) == 5

    seen_slugs: set[str] = set()
    seen_titles: set[str] = set()
    for item in problems:
        slug = str(item.get("slug") or "")
        assert slug and slug not in seen_slugs
        seen_slugs.add(slug)

        req = AssignmentCreateRequest.model_validate(item)
        assert req.title not in seen_titles
        seen_titles.add(req.title)
        assert req.language.value == "cpp"
        assert req.deadline is None
        assert req.is_published is True
        assert req.entry_signature == {}
        assert req.reference_solution and req.reference_solution.strip()

        rubrics = [RubricDimensionSpec.model_validate(r) for r in item["rubric_config"]]
        assert round(sum(r.max_score for r in rubrics), 4) == 100.0

        cases = [SandboxTestCaseSpec.model_validate(c) for c in item["test_cases_config"]]
        assert sum(1 for c in cases if c.is_public) >= 3
        assert sum(1 for c in cases if not c.is_public) >= 3

    specs, source_label = _load_seed_assignment_specs()
    assert "public_problems.json" in source_label
    spec_titles = {s.title for s in specs}
    assert seen_titles.issubset(spec_titles)
    assert sum(1 for s in specs if s.deadline is None) == 5


@pytest.mark.parametrize(
    "problem",
    _load_public_problems(),
    ids=lambda item: str(item["slug"]),
)
def test_public_problems_cpp_reference_solutions_compile_and_pass_locally(
    problem: dict[str, Any],
) -> None:
    """若本机存在 g++，使用 C++17 (-Wall -Wextra -Werror) 编译并跑通每道题的全部公开+隐藏用例。"""
    gpp = shutil.which("g++")
    if gpp is None:
        pytest.skip("本机未检测到 g++ 编译器，跳过本地 C++ 参考解实测")

    slug = str(problem["slug"])
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)

        starter_src = tmp_path / f"{slug}_starter.cpp"
        starter_src.write_text(str(problem["starter_code"]), encoding="utf-8", newline="\n")
        starter_check = subprocess.run(
            [gpp, "-std=c++17", "-O2", "-Wall", "-fsyntax-only", str(starter_src)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert starter_check.returncode == 0, (
            f"{slug} starter_code 编译失败: {starter_check.stderr}"
        )

        ref_src = tmp_path / f"{slug}_ref.cpp"
        ref_bin = tmp_path / f"{slug}_ref.exe"
        ref_src.write_text(str(problem["reference_solution"]), encoding="utf-8", newline="\n")
        compile_res = subprocess.run(
            [
                gpp,
                "-std=c++17",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(ref_src),
                "-o",
                str(ref_bin),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert compile_res.returncode == 0, (
            f"{slug} reference_solution 编译失败: {compile_res.stderr}"
        )

        for tc in problem["test_cases_config"]:
            run_res = subprocess.run(
                [str(ref_bin)],
                input=str(tc["input"]),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            assert run_res.returncode == 0, f"{slug}/{tc['case_id']} 运行异常: {run_res.stderr}"
            assert _normalize_stdout(run_res.stdout) == _normalize_stdout(str(tc["expected"])), (
                f"{slug}/{tc['case_id']} 输出不匹配"
            )
