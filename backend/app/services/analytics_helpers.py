"""跨服务复用的学情聚合、公开训练状态投影、高频失败用例统计与上一版本解析。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.schemas.enums import StudentAssignmentViewStatus, SubmissionStatus


async def fetch_assignment_aggregates(
    db: AsyncSession,
    assignment_ids: list[UUID],
) -> dict[UUID, tuple[int, int, int]]:
    """批量聚合每道作业的 (passed_count, participant_count, pending_teacher_count)。"""
    if not assignment_ids:
        return {}

    stmt = (
        select(
            Submission.assignment_id,
            func.count(
                distinct(
                    case(
                        (
                            Submission.status == SubmissionStatus.CORRECT.value,
                            Submission.student_id,
                        ),
                        else_=None,
                    )
                )
            ).label("passed_count"),
            func.count(distinct(Submission.student_id)).label("participant_count"),
            func.count(
                case(
                    (Submission.status == SubmissionStatus.PENDING_TEACHER.value, 1),
                    else_=None,
                )
            ).label("pending_teacher_count"),
        )
        .where(Submission.assignment_id.in_(assignment_ids))
        .group_by(Submission.assignment_id)
    )
    rows = (await db.execute(stmt)).all()
    return {
        row.assignment_id: (
            int(row.passed_count or 0),
            int(row.participant_count or 0),
            int(row.pending_teacher_count or 0),
        )
        for row in rows
    }


async def fetch_student_latest_progress(
    db: AsyncSession,
    student_id: UUID,
    assignment_ids: list[UUID],
) -> dict[UUID, tuple[StudentAssignmentViewStatus, float | None, float | None, bool]]:
    """批量提取当前学生在指定作业上的最新状态、AI分、终审分及通过锁定标记（延迟加载大字段）。"""
    if not assignment_ids:
        return {}

    stmt = (
        select(Submission)
        .options(
            defer(Submission.source_code),
            selectinload(Submission.review_report).defer(ReviewReport.tool_evidence),
            selectinload(Submission.review_report).defer(ReviewReport.annotations),
            selectinload(Submission.review_report).defer(ReviewReport.summary_markdown),
            selectinload(Submission.teacher_review),
        )
        .where(
            Submission.student_id == student_id,
            Submission.assignment_id.in_(assignment_ids),
        )
        .order_by(Submission.assignment_id, Submission.version_no.desc())
    )
    subs = (await db.execute(stmt)).scalars().all()

    grouped: dict[UUID, list[Submission]] = {}
    for sub in subs:
        grouped.setdefault(sub.assignment_id, []).append(sub)

    progress: dict[UUID, tuple[StudentAssignmentViewStatus, float | None, float | None, bool]] = {}
    for asg_id, stu_subs in grouped.items():
        latest = stu_subs[0]
        view_status = StudentAssignmentViewStatus(latest.status)
        latest_ai_score = (
            float(latest.review_report.ai_score) if latest.review_report is not None else None
        )
        is_locked_correct = any(s.status == SubmissionStatus.CORRECT.value for s in stu_subs)

        final_score: float | None = None
        if latest.teacher_review is not None and latest.teacher_review.final_score is not None:
            final_score = float(latest.teacher_review.final_score)
        else:
            for s in stu_subs:
                if (
                    s.status == SubmissionStatus.CORRECT.value
                    and s.teacher_review is not None
                    and s.teacher_review.final_score is not None
                ):
                    final_score = float(s.teacher_review.final_score)
                    break

        progress[asg_id] = (view_status, latest_ai_score, final_score, is_locked_correct)

    return progress


def project_public_training_view(
    my_status: StudentAssignmentViewStatus,
    my_ai_score: float | None,
    my_final_score: float | None,
    is_locked_correct: bool,
    *,
    is_public_training: bool,
) -> tuple[StudentAssignmentViewStatus, float | None, float | None]:
    """公开日常训练题（无截止时间）仅展示 AC/WA 状态并隐藏分数维度。"""
    if not is_public_training:
        return my_status, my_ai_score, my_final_score
    if is_locked_correct:
        projected_status = StudentAssignmentViewStatus.CORRECT
    elif my_status != StudentAssignmentViewStatus.UNSUBMITTED:
        projected_status = StudentAssignmentViewStatus.AI_REJECTED
    else:
        projected_status = my_status
    return projected_status, None, None


def build_case_meta_map(
    test_cases_config: list[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """根据题目预设测试用例配置构建 {case_id: {name, is_public, order}} 映射。"""
    case_meta: dict[str, dict[str, Any]] = {}
    for idx, c in enumerate(test_cases_config or []):
        if isinstance(c, dict) and "case_id" in c:
            cid = str(c["case_id"])
            case_meta[cid] = {
                "name": c.get("name"),
                "is_public": bool(c.get("is_public", True)),
                "order": idx,
            }
    return case_meta


def accumulate_case_failures(
    tool_evidence: dict[str, Any] | None,
    eval_counts: dict[str, int],
    fail_counts: dict[str, int],
    dynamic_meta: dict[str, dict[str, Any]],
) -> None:
    """从单份评审报告的 tool_evidence.tests.case_results 累加每个用例的评估与失败次数。"""
    if not isinstance(tool_evidence, dict):
        return
    tests_obj = tool_evidence.get("tests")
    case_results = tests_obj.get("case_results") if isinstance(tests_obj, dict) else None
    if not isinstance(case_results, list):
        return
    seen_in_submission: set[str] = set()
    for cr in case_results:
        if not isinstance(cr, dict) or "case_id" not in cr:
            continue
        cid = str(cr["case_id"])
        if cid in seen_in_submission:
            continue
        seen_in_submission.add(cid)
        eval_counts[cid] = eval_counts.get(cid, 0) + 1
        if not bool(cr.get("passed", False)):
            fail_counts[cid] = fail_counts.get(cid, 0) + 1
        if cid not in dynamic_meta:
            dynamic_meta[cid] = {
                "name": cr.get("name"),
                "is_public": bool(cr.get("is_public", True)),
                "order": 9999,
            }


async def resolve_prev_submission_ids(
    db: AsyncSession,
    submissions: Sequence[Submission],
) -> dict[UUID, UUID]:
    """批量解析同生同题紧邻上一版本的 prev_submission_id（单次查询 + 哈希分组避免 O(N*M) 扫描）。"""
    candidates = [s for s in submissions if s.version_no > 1]
    if not candidates:
        return {}

    # 对同一 (assignment_id, student_id) 取最大 version_no 构造紧致查询条件
    max_ver_by_pair: dict[tuple[UUID, UUID], int] = {}
    for s in candidates:
        pair = (s.assignment_id, s.student_id)
        if s.version_no > max_ver_by_pair.get(pair, 0):
            max_ver_by_pair[pair] = s.version_no

    pair_clauses = [
        and_(
            Submission.assignment_id == asg_id,
            Submission.student_id == stu_id,
            Submission.version_no < max_ver,
        )
        for (asg_id, stu_id), max_ver in max_ver_by_pair.items()
    ]
    prev_stmt = (
        select(
            Submission.id,
            Submission.assignment_id,
            Submission.student_id,
            Submission.version_no,
        )
        .where(or_(*pair_clauses))
        .order_by(Submission.version_no.desc())
    )
    prev_rows = (await db.execute(prev_stmt)).all()

    rows_by_pair: dict[tuple[UUID, UUID], list[tuple[int, UUID]]] = {}
    for pr in prev_rows:
        rows_by_pair.setdefault((pr.assignment_id, pr.student_id), []).append(
            (int(pr.version_no), pr.id)
        )

    prev_map: dict[UUID, UUID] = {}
    for s in candidates:
        for ver, pid in rows_by_pair.get((s.assignment_id, s.student_id), ()):
            if ver < s.version_no:
                prev_map[s.id] = pid
                break
    return prev_map
