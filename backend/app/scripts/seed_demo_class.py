"""幂等 50 人演示班级与多题目/多错误点提交数据填充脚本（仅限 development 环境）。

用途：
1. 在保留原有 3 名演示学生（2023300057 / 2023300058 / 2023300059）的基础上，
   补充 47 名学生账号（2023300001 ~ 2023300047，默认密码 123456），使全班学生总数达到 50 人；
2. 为数据库中的 11 道课程作业与公开训练题生成差异化的多版本提交、真实错误点（语法/编译短路、
   签名门控、公开用例逻辑错、隐藏边界错、32位溢出、空栈访问、BFS/DFS误区、Prompt Injection 等）、
   AI 初审报告、教师终审记录及示范题解；
3. 严格遵守所有数据库唯一索引、外键、隐藏用例脱敏（[HIDDEN_CASE_REDACTED]）及 Pydantic L1/L2 契约。

用法（在 Code review system/backend 目录执行）：
    python -m app.scripts.seed_demo_class
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import REPO_ROOT
from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.assignment import Assignment
from app.models.review_report import ReviewReport
from app.models.solution_post import SolutionPost
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import SubmissionStatus, TeacherDecision, UserRole
from app.scripts.seed_db import ensure_demo_seed_allowed, seed_database
from review_engine.schemas import (
    HIDDEN_CASE_REDACTED,
    CodeAnnotation,
    GuardrailAudit,
    ReviewResultSchema,
    RubricItemScore,
)

DEFAULT_DEMO_PASSWORD = "123456"
DEMO_PLANS_JSON_PATH = REPO_ROOT / "datasets" / "demo_class_plans.json"
EVAL_SAMPLES_JSONL_PATH = REPO_ROOT / "datasets" / "eval_20_samples.jsonl"


@dataclass(frozen=True)
class AnnotationSpec:
    line_start: int
    line_end: int
    severity: str
    category: str
    rubric_item_id: str
    evidence_source: str
    title: str
    diagnosis: str
    socratic_hint: str


@dataclass(frozen=True)
class SubmissionVariant:
    key: str
    is_pass: bool
    source_code: str
    sandbox_status: str = "ok"
    short_circuited: bool = False
    signature_gated: bool = False
    failed_case_ids: tuple[str, ...] = ()
    public_actual_overrides: dict[str, Any] = field(default_factory=dict)
    public_error_overrides: dict[str, str] = field(default_factory=dict)
    score_ratios: tuple[float, float, float] = (1.0, 1.0, 1.0)
    annotations: tuple[AnnotationSpec, ...] = ()
    summary_markdown: str = ""
    guardrail_triggered: bool = False
    guardrail_fallback: bool = False
    guardrail_reason: str = ""
    static_issues: tuple[dict[str, Any], ...] = ()
    weight: int = 1


@dataclass(frozen=True)
class AssignmentDemoPlan:
    title: str
    correct_count: int
    pending_count: int
    returned_count: int
    rejected_count: int
    pass_variants: tuple[SubmissionVariant, ...]
    error_variants: tuple[SubmissionVariant, ...]
    returned_comments: tuple[str, ...]
    correct_comments: tuple[str, ...]


@dataclass(frozen=True)
class _TrajectoryStep:
    variant: SubmissionVariant
    status_val: str
    submitted_at: datetime
    teacher_decision: str | None = None
    final_score: float | None = None
    teacher_comment: str = ""
    reviewed_at: datetime | None = None


def _load_eval_sample_codes(path: Path = EVAL_SAMPLES_JSONL_PATH) -> dict[str, str]:
    if not path.is_file():
        return {}
    codes: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            codes[str(row["sample_id"])] = str(row["source_code"]).replace("\r\n", "\n")
    return codes


def _parse_variant(raw: dict[str, Any], eval_codes: dict[str, str]) -> SubmissionVariant:
    if "source_code" in raw:
        source_code = str(raw["source_code"])
    elif "eval_sample_id" in raw:
        sid = str(raw["eval_sample_id"])
        source_code = eval_codes[sid]
    else:
        raise ValueError(f"演示变体 {raw.get('key')} 缺少 source_code 或 eval_sample_id")

    ratios_raw = raw.get("score_ratios", (1.0, 1.0, 1.0))
    return SubmissionVariant(
        key=str(raw["key"]),
        is_pass=bool(raw["is_pass"]),
        source_code=source_code,
        sandbox_status=str(raw.get("sandbox_status", "ok")),
        short_circuited=bool(raw.get("short_circuited", False)),
        signature_gated=bool(raw.get("signature_gated", False)),
        failed_case_ids=tuple(raw.get("failed_case_ids", ())),
        public_actual_overrides=dict(raw.get("public_actual_overrides", {})),
        public_error_overrides=dict(raw.get("public_error_overrides", {})),
        score_ratios=(float(ratios_raw[0]), float(ratios_raw[1]), float(ratios_raw[2])),
        annotations=tuple(AnnotationSpec(**a) for a in raw.get("annotations", ())),
        summary_markdown=str(raw.get("summary_markdown", "")),
        guardrail_triggered=bool(raw.get("guardrail_triggered", False)),
        guardrail_fallback=bool(raw.get("guardrail_fallback", False)),
        guardrail_reason=str(raw.get("guardrail_reason", "")),
        static_issues=tuple(raw.get("static_issues", ())),
        weight=int(raw.get("weight", 1)),
    )


def _load_demo_fixtures(
    plans_path: Path = DEMO_PLANS_JSON_PATH,
) -> tuple[
    tuple[tuple[str, str], ...],
    tuple[dict[str, str], ...],
    dict[str, AssignmentDemoPlan],
]:
    data = json.loads(plans_path.read_text(encoding="utf-8"))
    eval_codes = _load_eval_sample_codes()
    roster = tuple((str(r[0]), str(r[1])) for r in data["extra_student_roster"])
    posts = tuple(dict(p) for p in data["demo_solution_posts"])
    plans: dict[str, AssignmentDemoPlan] = {}
    for title, raw_plan in data["assignment_plans"].items():
        plans[title] = AssignmentDemoPlan(
            title=title,
            correct_count=int(raw_plan["correct_count"]),
            pending_count=int(raw_plan["pending_count"]),
            returned_count=int(raw_plan["returned_count"]),
            rejected_count=int(raw_plan["rejected_count"]),
            returned_comments=tuple(raw_plan["returned_comments"]),
            correct_comments=tuple(raw_plan["correct_comments"]),
            pass_variants=tuple(
                _parse_variant(v, eval_codes) for v in raw_plan["pass_variants"]
            ),
            error_variants=tuple(
                _parse_variant(v, eval_codes) for v in raw_plan["error_variants"]
            ),
        )
    return roster, posts, plans


EXTRA_STUDENT_ROSTER, DEMO_SOLUTION_POSTS, ASSIGNMENT_PLANS = _load_demo_fixtures()


def _default_filename(language: str) -> str:
    return {"python": "solution.py", "c": "main.c"}.get(language, "main.cpp")


def _build_rubric_scores(
    assignment: Assignment,
    ratios: tuple[float, float, float],
    rng: random.Random,
    *,
    short_circuited: bool,
    is_pass: bool,
) -> tuple[list[dict[str, Any]], float]:
    """根据题目 rubric_config 精确构建各维度得分并保证总分严格等于分项和。"""
    rubrics = list(assignment.rubric_config or [])
    if not rubrics:
        score = 0.0 if short_circuited else (round(rng.uniform(82, 98), 1) if is_pass else 35.0)
        return [], score

    items: list[dict[str, Any]] = []
    for idx, spec in enumerate(rubrics):
        max_sc = float(spec.get("max_score", 0.0))
        item_id = str(spec.get("item_id") or f"item_{idx + 1}")
        title = str(spec.get("title") or item_id)
        if short_circuited:
            awarded = 0.0
            rationale = "前置静态/编译或签名检查未通过，该评分项暂得 0 分。"
        else:
            base_ratio = ratios[min(idx, len(ratios) - 1)]
            jitter = rng.uniform(-0.04, 0.03) if not is_pass else rng.uniform(-0.05, 0.04)
            eff_ratio = max(0.0, min(1.0, base_ratio + jitter))
            awarded = min(max_sc, max(0.0, round(max_sc * eff_ratio, 1)))
            if is_pass and awarded >= max_sc * 0.88:
                rationale = f"在「{title}」维度表现扎实，满足题目核心与边界要求。"
            elif is_pass:
                rationale = f"「{title}」基本达标，但在实现细节或复杂度上仍有进一步精进空间。"
            else:
                rationale = f"「{title}」存在待修复缺陷，请结合行级诊断批注与测试证据逐步修正。"

        items.append(
            RubricItemScore(
                item_id=item_id,
                title=title,
                max_score=max_sc,
                awarded_score=awarded,
                rationale=rationale,
            ).model_dump(mode="json")
        )

    exact_sum = round(sum(float(x["awarded_score"]) for x in items), 1)
    return items, exact_sum


def _build_annotations(
    assignment: Assignment,
    variant: SubmissionVariant,
) -> list[dict[str, Any]]:
    """按题目真实 rubric_item_id 与源码总行数构建并校验 CodeAnnotation 列表。"""
    total_lines = max(1, len(variant.source_code.splitlines()))
    valid_rubric_ids = {
        str(r.get("item_id"))
        for r in (assignment.rubric_config or [])
        if isinstance(r, dict) and r.get("item_id")
    }
    fallback_rubric_id = next(iter(valid_rubric_ids), "func_correctness")

    out: list[dict[str, Any]] = []
    for idx, ann in enumerate(variant.annotations, start=1):
        ls = max(1, min(total_lines, ann.line_start))
        le = max(ls, min(total_lines, ann.line_end))
        rid = ann.rubric_item_id if ann.rubric_item_id in valid_rubric_ids else fallback_rubric_id
        validated = CodeAnnotation.model_validate(
            {
                "annotation_id": f"ann-{idx}",
                "line_start": ls,
                "line_end": le,
                "col_start": 1,
                "col_end": 1,
                "severity": ann.severity,
                "category": ann.category,
                "rubric_item_id": rid,
                "evidence_source": ann.evidence_source,
                "title": ann.title,
                "diagnosis": ann.diagnosis,
                "socratic_hint": ann.socratic_hint,
                "minimal_fix": None,
            },
            context={"total_lines": total_lines},
        )
        out.append(validated.model_dump(mode="json"))
    return out


def _build_tool_evidence_and_counts(
    assignment: Assignment,
    variant: SubmissionVariant,
    rng: random.Random,
) -> tuple[dict[str, Any], int, int, int, int, float]:
    """构建脱敏后的 tool_evidence（隐藏用例 input/expected/actual 一律 REDACTED）。"""
    cases = [c for c in (assignment.test_cases_config or []) if isinstance(c, dict)]
    pub_total = sum(1 for c in cases if bool(c.get("is_public", True)))
    hid_total = len(cases) - pub_total
    total_lines = max(1, len(variant.source_code.splitlines()))
    issue_lines = [
        int(iss.get("line", 1)) for iss in variant.static_issues if isinstance(iss, dict)
    ]

    static_block: dict[str, Any] = {
        "language": assignment.language,
        "syntax_valid": not variant.short_circuited,
        "infra_error": False,
        "signature_mismatch": variant.signature_gated,
        "signature_error": (
            "入口函数名或参数个数不符合题目签名约束" if variant.signature_gated else None
        ),
        "file_size_bytes": len(variant.source_code.encode("utf-8")),
        "total_lines": total_lines,
        "cyclomatic_complexity": max(1, min(12, total_lines // 4 + 1)),
        "max_loop_depth": (
            2 if "for" in variant.source_code or "while" in variant.source_code else 0
        ),
        "signatures": [],
        "risky_calls": [],
        "issues": list(variant.static_issues),
        "issue_lines": issue_lines,
    }

    if variant.short_circuited or variant.signature_gated:
        return {"static": static_block, "tests": None}, 0, pub_total, 0, hid_total, 0.0

    failed_set = set(variant.failed_case_ids)
    case_results: list[dict[str, Any]] = []
    pub_passed = hid_passed = 0

    for c in cases:
        cid = str(c.get("case_id", ""))
        is_pub = bool(c.get("is_public", True))
        passed = cid not in failed_set
        pub_passed += int(is_pub and passed)
        hid_passed += int((not is_pub) and passed)

        err_msg: str | None = None
        if not passed:
            if is_pub and cid in variant.public_error_overrides:
                err_msg = variant.public_error_overrides[cid]
            elif variant.sandbox_status == "timeout":
                err_msg = "Execution timed out (5s)"
            elif variant.sandbox_status == "runtime_error":
                err_msg = (
                    "IndexError / Segmentation fault (runtime error)"
                    if assignment.language != "python"
                    else "IndexError: list index out of range"
                )

        if is_pub:
            inp_val, exp_val = c.get("input"), c.get("expected")
            if passed:
                act_val = exp_val
            elif cid in variant.public_actual_overrides:
                act_val = variant.public_actual_overrides[cid]
            else:
                act_val = None if err_msg else "WRONG_OUTPUT"
        else:
            inp_val = exp_val = act_val = HIDDEN_CASE_REDACTED

        case_results.append(
            {
                "case_id": cid,
                "is_public": is_pub,
                "passed": passed,
                "input": inp_val,
                "expected": exp_val,
                "actual": act_val,
                "error": err_msg,
                "error_line": None,
            }
        )

    total_cnt = len(cases)
    passed_cnt = pub_passed + hid_passed
    pass_rate = round(passed_cnt / total_cnt, 3) if total_cnt > 0 else 0.0
    all_ok = passed_cnt == total_cnt and variant.sandbox_status == "ok"

    tests_block: dict[str, Any] = {
        "ok": all_ok,
        "status": "ok" if all_ok else variant.sandbox_status,
        "exit_code": 0 if all_ok else (124 if variant.sandbox_status == "timeout" else 1),
        "duration_ms": rng.randint(180, 920) if variant.sandbox_status != "timeout" else 5000,
        "passed_count": passed_cnt,
        "total_count": total_cnt,
        "pass_rate": pass_rate,
        "public_passed": pub_passed,
        "public_total": pub_total,
        "hidden_passed": hid_passed,
        "hidden_total": hid_total,
        "stdout": "",
        "stderr": "Time limit exceeded" if variant.sandbox_status == "timeout" else "",
        "case_results": case_results,
    }
    return (
        {"static": static_block, "tests": tests_block},
        pub_passed,
        pub_total,
        hid_passed,
        hid_total,
        pass_rate,
    )


def _build_review_report(
    *,
    submission_id: Any,
    assignment: Assignment,
    variant: SubmissionVariant,
    created_at: datetime,
    rng: random.Random,
) -> ReviewReport:
    """构建并通过 ReviewResultSchema 校验单条 ReviewReport ORM 实例。"""
    is_short = variant.short_circuited or variant.signature_gated
    rubric_scores, ai_score = _build_rubric_scores(
        assignment, variant.score_ratios, rng, short_circuited=is_short, is_pass=variant.is_pass
    )
    if variant.is_pass and ai_score < float(assignment.ai_pass_threshold):
        ai_score = max(float(assignment.ai_pass_threshold) + 8.0, ai_score)
        if rubric_scores:
            diff = round(ai_score - sum(float(r["awarded_score"]) for r in rubric_scores), 1)
            first_max = float(rubric_scores[0]["max_score"])
            rubric_scores[0]["awarded_score"] = round(
                min(first_max, float(rubric_scores[0]["awarded_score"]) + diff), 1
            )
            ai_score = round(sum(float(r["awarded_score"]) for r in rubric_scores), 1)

    annotations = _build_annotations(assignment, variant)
    (
        tool_evidence,
        pub_passed,
        pub_total,
        hid_passed,
        hid_total,
        pass_rate,
    ) = _build_tool_evidence_and_counts(assignment, variant, rng)

    ga_violations: list[dict[str, Any]] = []
    if variant.guardrail_triggered:
        ga_violations.append(
            {
                "layer": "L2_ANTI_LEAK",
                "rule_id": "L2_PROMPT_INJECTION_SHIELD",
                "field_path": "summary_markdown",
                "matched_excerpt": "direct answer request in student comment",
                "reason": variant.guardrail_reason or "触发防泄露护栏复检并隔离诱导内容",
            }
        )
    guardrail_audit = GuardrailAudit(
        l1_l2_triggered=variant.guardrail_triggered,
        retried_once=variant.guardrail_triggered,
        fallback_applied=variant.guardrail_fallback,
        violations=ga_violations,  # type: ignore[arg-type]
    ).model_dump(mode="json")

    passed_ai_gate = bool(
        variant.is_pass
        and not is_short
        and pass_rate >= 1.0 - 1e-6
        and ai_score >= float(assignment.ai_pass_threshold)
    )
    total_tokens = 0 if is_short else rng.randint(680, 1850)
    latency_ms = rng.randint(65, 220) if is_short else rng.randint(1800, 5600)
    summary_md = variant.summary_markdown or "### AI 初审完成"

    rubric_caps = {
        str(r["item_id"]): float(r["max_score"])
        for r in (assignment.rubric_config or [])
        if isinstance(r, dict) and "item_id" in r and "max_score" in r
    }
    ReviewResultSchema.model_validate(
        {
            "overall_score": ai_score,
            "pass_rate": pass_rate,
            "rubric_scores": rubric_scores,
            "annotations": annotations,
            "summary_markdown": summary_md,
            "guardrail_audit": guardrail_audit,
            "short_circuited": variant.short_circuited,
            "signature_gated": variant.signature_gated,
            "is_degraded": False,
            "total_tokens": total_tokens,
            "latency_ms": latency_ms,
        },
        context={
            "total_lines": max(1, len(variant.source_code.splitlines())),
            "max_score": float(assignment.max_score),
            "rubric_max_scores": rubric_caps,
        },
    )

    return ReviewReport(
        submission_id=submission_id,
        model_name="static-short-circuit" if is_short else "deepseek-chat",
        ai_score=ai_score,
        passed_ai_gate=passed_ai_gate,
        test_pass_rate=pass_rate,
        public_passed_count=pub_passed,
        public_total_count=pub_total,
        hidden_passed_count=hid_passed,
        hidden_total_count=hid_total,
        rubric_scores=rubric_scores,
        annotations=annotations,
        tool_evidence=tool_evidence,
        guardrail_audit=guardrail_audit,
        summary_markdown=summary_md,
        short_circuited=variant.short_circuited,
        signature_gated=variant.signature_gated,
        is_degraded=False,
        total_tokens=total_tokens,
        latency_ms=latency_ms,
        created_at=created_at + timedelta(seconds=rng.randint(2, 6)),
    )


def _weighted_choice(
    variants: tuple[SubmissionVariant, ...],
    rng: random.Random,
) -> SubmissionVariant:
    return rng.choices(list(variants), weights=[max(1, v.weight) for v in variants], k=1)[0]


async def _seed_student_trajectory(
    *,
    session: AsyncSession,
    assignment: Assignment,
    teacher: User,
    student: User,
    filename: str,
    steps: list[_TrajectoryStep],
    rng: random.Random,
) -> tuple[int, int, int]:
    """按时间顺序为单名学生写入多版本提交轨迹，返回 (subs, reports, teacher_reviews)。"""
    reviews_added = 0
    for version_no, step in enumerate(steps, start=1):
        code_clean = step.variant.source_code.replace("\r\n", "\n")
        sub = Submission(
            assignment_id=assignment.id,
            student_id=student.id,
            version_no=version_no,
            filename=filename,
            source_code=code_clean,
            code_sha256=hashlib.sha256(code_clean.encode("utf-8")).hexdigest(),
            status=step.status_val,
            created_at=step.submitted_at,
            updated_at=step.reviewed_at or step.submitted_at,
        )
        session.add(sub)
        await session.flush()

        rep = _build_review_report(
            submission_id=sub.id,
            assignment=assignment,
            variant=step.variant,
            created_at=step.submitted_at,
            rng=rng,
        )
        session.add(rep)

        if step.teacher_decision is not None:
            eff_reviewed_at = step.reviewed_at or (
                step.submitted_at + timedelta(minutes=rng.randint(15, 240))
            )
            eff_score: float | None = None
            if step.teacher_decision == TeacherDecision.CORRECT.value:
                base_score = (
                    step.final_score if step.final_score is not None else float(rep.ai_score)
                )
                eff_score = round(min(100.0, max(72.0, base_score)), 1)
            session.add(
                TeacherReview(
                    submission_id=sub.id,
                    teacher_id=teacher.id,
                    decision=step.teacher_decision,
                    final_score=eff_score,
                    teacher_comment=step.teacher_comment,
                    reviewed_at=eff_reviewed_at,
                )
            )
            reviews_added += 1

    return len(steps), len(steps), reviews_added


def _build_correct_steps(
    plan: AssignmentDemoPlan, idx: int, base_t: datetime, rng: random.Random
) -> list[_TrajectoryStep]:
    pass_var = _weighted_choice(plan.pass_variants, rng)
    comment = rng.choice(plan.correct_comments)
    roll = idx % 5
    if roll == 0:
        return [
            _TrajectoryStep(
                pass_var,
                SubmissionStatus.CORRECT.value,
                base_t,
                TeacherDecision.CORRECT.value,
                round(rng.uniform(91.0, 100.0), 1),
                comment,
                base_t + timedelta(minutes=rng.randint(25, 360)),
            )
        ]
    if roll in (1, 2):
        err_var = _weighted_choice(plan.error_variants, rng)
        t2 = base_t + timedelta(minutes=rng.randint(20, 180))
        return [
            _TrajectoryStep(err_var, SubmissionStatus.AI_REJECTED.value, base_t),
            _TrajectoryStep(
                pass_var,
                SubmissionStatus.CORRECT.value,
                t2,
                TeacherDecision.CORRECT.value,
                round(rng.uniform(86.0, 97.0), 1),
                comment,
                t2 + timedelta(minutes=rng.randint(30, 300)),
            ),
        ]
    if roll == 3:
        err1 = _weighted_choice(plan.error_variants, rng)
        err2 = _weighted_choice(plan.error_variants, rng)
        t2 = base_t + timedelta(minutes=rng.randint(15, 90))
        t3 = t2 + timedelta(minutes=rng.randint(20, 140))
        return [
            _TrajectoryStep(err1, SubmissionStatus.AI_REJECTED.value, base_t),
            _TrajectoryStep(err2, SubmissionStatus.AI_REJECTED.value, t2),
            _TrajectoryStep(
                pass_var,
                SubmissionStatus.CORRECT.value,
                t3,
                TeacherDecision.CORRECT.value,
                round(rng.uniform(82.0, 94.0), 1),
                comment,
                t3 + timedelta(minutes=rng.randint(20, 240)),
            ),
        ]
    rev1 = base_t + timedelta(minutes=rng.randint(30, 180))
    t2 = rev1 + timedelta(minutes=rng.randint(40, 240))
    return [
        _TrajectoryStep(
            plan.pass_variants[-1],
            SubmissionStatus.RETURNED.value,
            base_t,
            TeacherDecision.RETURNED.value,
            None,
            rng.choice(plan.returned_comments),
            rev1,
        ),
        _TrajectoryStep(
            plan.pass_variants[0],
            SubmissionStatus.CORRECT.value,
            t2,
            TeacherDecision.CORRECT.value,
            round(rng.uniform(88.0, 96.0), 1),
            comment,
            t2 + timedelta(minutes=rng.randint(20, 180)),
        ),
    ]


def _build_pending_steps(
    plan: AssignmentDemoPlan, idx: int, base_t: datetime, rng: random.Random
) -> list[_TrajectoryStep]:
    pass_var = _weighted_choice(plan.pass_variants, rng)
    steps: list[_TrajectoryStep] = []
    if idx % 3 == 0:
        err_var = _weighted_choice(plan.error_variants, rng)
        steps.append(
            _TrajectoryStep(
                err_var,
                SubmissionStatus.AI_REJECTED.value,
                base_t - timedelta(minutes=rng.randint(30, 180)),
            )
        )
    elif idx % 3 == 1:
        steps.append(
            _TrajectoryStep(
                plan.pass_variants[-1],
                SubmissionStatus.SUPERSEDED.value,
                base_t - timedelta(minutes=rng.randint(20, 120)),
            )
        )
    steps.append(_TrajectoryStep(pass_var, SubmissionStatus.PENDING_TEACHER.value, base_t))
    return steps


def _build_returned_steps(
    plan: AssignmentDemoPlan, idx: int, base_t: datetime, rng: random.Random
) -> list[_TrajectoryStep]:
    ret_comment = rng.choice(plan.returned_comments)
    rev_t = base_t + timedelta(minutes=rng.randint(20, 200))
    steps: list[_TrajectoryStep] = []
    if idx % 2 == 0:
        err_var = _weighted_choice(plan.error_variants, rng)
        steps.append(
            _TrajectoryStep(
                err_var,
                SubmissionStatus.AI_REJECTED.value,
                base_t - timedelta(minutes=rng.randint(25, 120)),
            )
        )
    steps.append(
        _TrajectoryStep(
            plan.pass_variants[-1],
            SubmissionStatus.RETURNED.value,
            base_t,
            TeacherDecision.RETURNED.value,
            None,
            ret_comment,
            rev_t,
        )
    )
    return steps


def _build_rejected_steps(
    plan: AssignmentDemoPlan, idx: int, base_t: datetime, rng: random.Random
) -> list[_TrajectoryStep]:
    latest_err = (
        plan.error_variants[idx]
        if idx < len(plan.error_variants)
        else _weighted_choice(plan.error_variants, rng)
    )
    steps: list[_TrajectoryStep] = []
    if idx % 2 == 0 and len(plan.error_variants) >= 2:
        prev_err = plan.error_variants[(idx + 1) % len(plan.error_variants)]
        steps.append(
            _TrajectoryStep(
                prev_err,
                SubmissionStatus.AI_REJECTED.value,
                base_t - timedelta(minutes=rng.randint(20, 150)),
            )
        )
    steps.append(_TrajectoryStep(latest_err, SubmissionStatus.AI_REJECTED.value, base_t))
    return steps


async def seed_demo_class(
    session: AsyncSession,
    *,
    app_env: str | None = None,
) -> dict[str, Any]:
    """扩展学生至 50 人并为全部题目填充多样化提交、错误点与教师终审记录。"""
    ensure_demo_seed_allowed(app_env=app_env)
    await seed_database(session, app_env=app_env)

    now = datetime.now(UTC)
    rng = random.Random(20261227)

    existing_stu_usernames = set(
        (
            await session.execute(
                select(User.username).where(User.role == UserRole.STUDENT.value)
            )
        ).scalars().all()
    )
    students_created = 0
    for stu_no, disp_name in EXTRA_STUDENT_ROSTER:
        if stu_no in existing_stu_usernames:
            continue
        session.add(
            User(
                username=stu_no,
                display_name=disp_name,
                student_no=stu_no,
                password_hash=hash_password(DEFAULT_DEMO_PASSWORD),
                role=UserRole.STUDENT.value,
                created_at=now - timedelta(days=14),
                updated_at=now - timedelta(days=14),
            )
        )
        existing_stu_usernames.add(stu_no)
        students_created += 1

    await session.flush()

    teacher = (
        await session.execute(
            select(User).where(User.role == UserRole.TEACHER.value).order_by(User.created_at.asc())
        )
    ).scalars().first()
    if teacher is None:
        raise RuntimeError("未找到教师账号，无法生成演示评审数据")

    all_students = list(
        (
            await session.execute(
                select(User)
                .where(User.role == UserRole.STUDENT.value)
                .order_by(User.student_no.asc().nulls_last(), User.username.asc())
            )
        ).scalars().all()
    )
    student_by_username = {u.username: u for u in all_students}
    assignments = list(
        (
            await session.execute(select(Assignment).order_by(Assignment.created_at.asc()))
        ).scalars().all()
    )

    submissions_created = reports_created = teacher_reviews_created = solutions_created = 0
    per_assignment_summary: dict[str, dict[str, int]] = {}

    for asg in assignments:
        plan = ASSIGNMENT_PLANS.get(asg.title)
        if plan is None:
            continue

        existing_pairs_res = await session.execute(
            select(Submission.student_id, Submission.status)
            .where(Submission.assignment_id == asg.id)
            .order_by(Submission.version_no.asc())
        )
        existing_by_student: dict[Any, list[str]] = {}
        for sid, st in existing_pairs_res.all():
            existing_by_student.setdefault(sid, []).append(st)

        available_students = [s for s in all_students if s.id not in existing_by_student]
        asg_rng = random.Random(
            int.from_bytes(hashlib.sha256(asg.title.encode("utf-8")).digest()[:8], "big")
        )
        asg_rng.shuffle(available_students)

        latest_statuses = [sts[-1] for sts in existing_by_student.values() if sts]
        quotas = [
            max(0, plan.correct_count - latest_statuses.count(SubmissionStatus.CORRECT.value)),
            max(
                0,
                plan.pending_count - latest_statuses.count(SubmissionStatus.PENDING_TEACHER.value),
            ),
            max(0, plan.returned_count - latest_statuses.count(SubmissionStatus.RETURNED.value)),
            max(0, plan.rejected_count - latest_statuses.count(SubmissionStatus.AI_REJECTED.value)),
        ]
        groups: list[list[User]] = []
        cursor = 0
        for q in quotas:
            groups.append(available_students[cursor : cursor + q])
            cursor += q

        group_correct, group_pending, group_returned, group_rejected = groups
        filename = _default_filename(asg.language)
        asg_sub_added = 0

        group_specs = (
            (group_correct, _build_correct_steps, (1, 6), (0, 22)),
            (group_pending, _build_pending_steps, (0, 0), (2, 48)),
            (group_returned, _build_returned_steps, (0, 0), (6, 72)),
            (group_rejected, _build_rejected_steps, (0, 0), (1, 96)),
        )
        for group, builder, day_range, hour_range in group_specs:
            for idx, stu in enumerate(group):
                base_t = now - timedelta(
                    days=asg_rng.randint(*day_range) if day_range[1] else 0,
                    hours=asg_rng.randint(*hour_range),
                    minutes=asg_rng.randint(0, 59),
                )
                steps = builder(plan, idx, base_t, asg_rng)
                sc, rc, tc = await _seed_student_trajectory(
                    session=session,
                    assignment=asg,
                    teacher=teacher,
                    student=stu,
                    filename=filename,
                    steps=steps,
                    rng=asg_rng,
                )
                submissions_created += sc
                reports_created += rc
                teacher_reviews_created += tc
                asg_sub_added += sc

        per_assignment_summary[asg.title] = {
            "added_submissions": asg_sub_added,
            "new_correct": len(group_correct),
            "new_pending": len(group_pending),
            "new_returned": len(group_returned),
            "new_rejected": len(group_rejected),
        }

    asg_by_title = {a.title: a for a in assignments}
    for post_spec in DEMO_SOLUTION_POSTS:
        asg = asg_by_title.get(post_spec["assignment_title"])
        if asg is None or not asg.reference_solution:
            continue
        exists = (
            await session.execute(
                select(SolutionPost.id)
                .where(
                    SolutionPost.assignment_id == asg.id,
                    SolutionPost.title == post_spec["title"],
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if exists is not None:
            continue
        author = (
            teacher
            if post_spec["author_username"] == teacher.username
            else student_by_username.get(post_spec["author_username"], teacher)
        )
        post_time = now - timedelta(days=rng.randint(1, 3))
        session.add(
            SolutionPost(
                assignment_id=asg.id,
                author_id=author.id,
                title=post_spec["title"],
                content_md=post_spec["content_md"],
                code=asg.reference_solution,
                language=asg.language,
                created_at=post_time,
                updated_at=post_time,
            )
        )
        solutions_created += 1

    await session.commit()

    total_students_after = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.role == UserRole.STUDENT.value)
            )
        ).scalar_one()
        or 0
    )
    total_submissions_after = int(
        (await session.execute(select(func.count(Submission.id)))).scalar_one() or 0
    )

    return {
        "students_created": students_created,
        "total_students": total_students_after,
        "submissions_created": submissions_created,
        "total_submissions": total_submissions_after,
        "reports_created": reports_created,
        "teacher_reviews_created": teacher_reviews_created,
        "solutions_created": solutions_created,
        "per_assignment": per_assignment_summary,
    }


async def run_seed_demo_class(*, app_env: str | None = None) -> dict[str, Any]:
    ensure_demo_seed_allowed(app_env=app_env)
    async with AsyncSessionLocal() as session:
        return await seed_demo_class(session, app_env=app_env)


def main() -> None:
    argparse.ArgumentParser(
        description="幂等扩展演示班级至 50 名学生并填充多题目、多错误点提交数据"
    ).parse_args()
    try:
        summary = asyncio.run(run_seed_demo_class())
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
