"""服务层公共基础工具：UTC 归一化、统一作业权限加载、组级行锁与隐藏用例状态计算。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assignment import Assignment
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import UserRole
from review_engine.schemas import HiddenTestCoarseStatus, compute_hidden_test_status


def ensure_utc(dt: datetime) -> datetime:
    """将 datetime 安全归一化为 UTC aware 时间戳。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def get_published_assignment(
    db: AsyncSession,
    assignment_id: UUID,
    *,
    not_found_detail: str = "作业不存在或尚未发布",
) -> Assignment:
    """加载已发布作业，不存在或未发布时统一返回 404。"""
    asg = (
        await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    ).scalar_one_or_none()
    if asg is None or not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    return asg


async def get_teacher_owned_assignment(
    db: AsyncSession,
    assignment_id: UUID,
    teacher: User,
    *,
    not_found_detail: str = "目标作业不存在",
    forbidden_detail: str = "权限不足：无权访问其他教师创建的作业",
) -> Assignment:
    """加载作业并严格校验其归属当前教师（越权返回 403）。"""
    asg = (
        await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    ).scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    if asg.teacher_id != teacher.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=forbidden_detail)
    return asg


async def get_assignment_for_user_access(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
    *,
    missing_detail: str = "作业不存在",
    unpublished_detail: str = "作业不存在或尚未发布",
    teacher_forbidden_detail: str = "权限不足：无权访问其他教师创建的作业",
) -> Assignment:
    """按师生角色统一加载作业并执行可见性/归属校验。"""
    asg = (
        await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    ).scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing_detail)
    if current_user.role == UserRole.STUDENT.value and not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=unpublished_detail)
    if current_user.role == UserRole.TEACHER.value and asg.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=teacher_forbidden_detail,
        )
    return asg


async def lock_submission_group(
    db: AsyncSession,
    assignment_id: UUID,
    student_id: UUID,
    *,
    populate_existing: bool = False,
) -> list[Submission]:
    """统一按 (assignment_id, student_id) 升序 (version_no, id) 加组级 FOR UPDATE 行锁。

    严格保持 tx1 / tx2 / 教师终审三处加锁顺序完全一致，杜绝 Read Committed 竞态与死锁。
    """
    stmt = (
        select(Submission)
        .where(
            Submission.assignment_id == assignment_id,
            Submission.student_id == student_id,
        )
        .order_by(Submission.version_no.asc(), Submission.id.asc())
        .with_for_update()
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return list((await db.execute(stmt)).scalars().all())


def count_configured_hidden_cases(test_cases_config: list[dict[str, Any]] | None) -> int:
    return sum(
        1
        for c in (test_cases_config or [])
        if isinstance(c, dict) and not bool(c.get("is_public", True))
    )


def compute_report_hidden_status(
    report: ReviewReport,
    assignment: Assignment,
) -> HiddenTestCoarseStatus:
    """结合报告落库计数与题目配置计算面向学生的粗粒度隐藏测试状态。"""
    config_hidden = count_configured_hidden_cases(assignment.test_cases_config)
    tests_evaluated = isinstance(report.tool_evidence, dict) and (
        report.tool_evidence.get("tests") is not None
    )
    return compute_hidden_test_status(
        int(report.hidden_passed_count or 0),
        max(int(report.hidden_total_count or 0), config_hidden),
        evaluated=tests_evaluated,
    )
