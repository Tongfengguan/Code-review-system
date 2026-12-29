"""通过人数统计与脱敏 Top 10 排行榜聚合服务（设计文档第 4.2.2 节）。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import SubmissionStatus, TeacherDecision
from app.schemas.leaderboard import LeaderboardEntryResponse, LeaderboardResponse
from app.services._common import get_assignment_for_user_access, is_public_training_assignment


def mask_display_name(display_name: str) -> str:
    """脱敏姓名为首字 + '**'（如 '郑俊杰' -> '郑**'）。"""
    clean = (display_name or "").strip()
    if not clean:
        return "***"
    return f"{clean[0]}**"


def mask_student_no(student_no: str | None) -> str | None:
    """脱敏学号中间 4 位（如 '2023300057' -> '2023****57'）。"""
    if student_no is None:
        return None
    clean = student_no.strip()
    if not clean:
        return None
    if len(clean) >= 7:
        prefix_len = len(clean) - 6
        return f"{clean[:prefix_len]}****{clean[-2:]}"
    if len(clean) >= 3:
        return f"{clean[0]}****{clean[-1]}"
    return "****"


async def get_assignment_leaderboard(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
) -> LeaderboardResponse:
    """查询单题已通过人数、参与人数、本人排名与脱敏 Top 10 榜单（仅纳入 status='correct'）。"""
    asg = await get_assignment_for_user_access(
        db,
        assignment_id,
        current_user,
        missing_detail="作业不存在或尚未发布",
        teacher_forbidden_detail="权限不足：无权查看其他教师作业的排行榜",
    )
    is_pub_train = is_public_training_assignment(asg)

    counts_stmt = select(
        func.count(
            distinct(
                case(
                    (Submission.status == SubmissionStatus.CORRECT.value, Submission.student_id),
                    else_=None,
                )
            )
        ).label("passed_count"),
        func.count(distinct(Submission.student_id)).label("participant_count"),
    ).where(Submission.assignment_id == assignment_id)
    counts_row = (await db.execute(counts_stmt)).one()
    passed_count = int(counts_row.passed_count or 0)
    participant_count = int(counts_row.participant_count or 0)

    if is_pub_train:
        ranked_stmt = (
            select(
                Submission.student_id,
                Submission.version_no.label("submit_attempts"),
                User.display_name,
                User.student_no,
                Submission.created_at.label("reviewed_at"),
            )
            .join(User, User.id == Submission.student_id)
            .where(
                Submission.assignment_id == assignment_id,
                Submission.status == SubmissionStatus.CORRECT.value,
            )
            .order_by(
                Submission.version_no.asc(),
                Submission.created_at.asc(),
                Submission.id.asc(),
            )
        )
        ranked_rows = (await db.execute(ranked_stmt)).all()
        my_rank = None
        my_final_score = None
        my_status_hint = "暂未通过全部样例（AC），AC 后自动上榜"
        top_entries: list[LeaderboardEntryResponse] = []
        for idx, row in enumerate(ranked_rows, start=1):
            is_me = row.student_id == current_user.id
            if is_me:
                my_rank = idx
                my_final_score = None
                my_status_hint = f"已通过全部样例（AC），当前位列第 {idx} 名"
            if idx <= 10:
                top_entries.append(
                    LeaderboardEntryResponse(
                        rank_no=idx,
                        masked_display_name=(
                            row.display_name if is_me else mask_display_name(row.display_name)
                        ),
                        masked_student_no=(
                            row.student_no if is_me else mask_student_no(row.student_no)
                        ),
                        final_score=0.0,
                        reviewed_at=row.reviewed_at,
                        submit_attempts=int(row.submit_attempts),
                        is_me=is_me,
                    )
                )
        return LeaderboardResponse(
            assignment_id=assignment_id,
            is_public_training=True,
            passed_count=passed_count,
            participant_count=participant_count,
            my_rank=my_rank,
            my_final_score=my_final_score,
            my_status_hint=my_status_hint,
            top_entries=top_entries,
        )

    ranked_stmt = (
        select(
            Submission.student_id,
            Submission.version_no.label("submit_attempts"),
            User.display_name,
            User.student_no,
            TeacherReview.final_score,
            TeacherReview.reviewed_at,
        )
        .join(
            TeacherReview,
            (TeacherReview.submission_id == Submission.id)
            & (TeacherReview.decision == TeacherDecision.CORRECT.value),
        )
        .join(User, User.id == Submission.student_id)
        .where(
            Submission.assignment_id == assignment_id,
            Submission.status == SubmissionStatus.CORRECT.value,
        )
        .order_by(
            TeacherReview.final_score.desc(),
            TeacherReview.reviewed_at.asc(),
            Submission.version_no.asc(),
            Submission.id.asc(),
        )
    )
    ranked_rows = (await db.execute(ranked_stmt)).all()

    my_rank: int | None = None
    my_final_score: float | None = None
    my_status_hint = "暂未通过教师终审，暂未上榜"
    top_entries: list[LeaderboardEntryResponse] = []

    for idx, row in enumerate(ranked_rows, start=1):
        is_me = row.student_id == current_user.id
        score_val = float(row.final_score if row.final_score is not None else 0.0)

        if is_me:
            my_rank = idx
            my_final_score = score_val
            my_status_hint = f"已通过教师终审，当前位列第 {idx} 名"

        if idx <= 10:
            top_entries.append(
                LeaderboardEntryResponse(
                    rank_no=idx,
                    masked_display_name=(
                        row.display_name if is_me else mask_display_name(row.display_name)
                    ),
                    masked_student_no=(
                        row.student_no if is_me else mask_student_no(row.student_no)
                    ),
                    final_score=score_val,
                    reviewed_at=row.reviewed_at,
                    submit_attempts=int(row.submit_attempts),
                    is_me=is_me,
                )
            )

    return LeaderboardResponse(
        assignment_id=assignment_id,
        passed_count=passed_count,
        participant_count=participant_count,
        my_rank=my_rank,
        my_final_score=my_final_score,
        my_status_hint=my_status_hint,
        top_entries=top_entries,
    )
