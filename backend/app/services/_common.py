"""服务层公共工具：UTC 归一化、作业与班级套题隔离校验、组级行锁与隐藏用例状态计算。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assignment import Assignment
from app.models.assignment_set import AssignmentSet, AssignmentSetClass, AssignmentSetItem
from app.models.course_class import ClassStudent, CourseClass
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import AssignmentLanguage, AssignmentScope, UserRole
from review_engine.schemas import HiddenTestCoarseStatus, compute_hidden_test_status


def ensure_utc(dt: datetime) -> datetime:
    """将 datetime 安全归一化为 UTC aware 时间戳。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_public_training_assignment(asg: Assignment) -> bool:
    """判定是否为公开日常训练题：公开/独立作用域且不设截止时间（仅 AC/WA，免教师核验）。"""
    return (
        asg.scope in (AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value)
        and asg.deadline is None
    )


async def is_student_allowed_set_item(
    db: AsyncSession,
    assignment_id: UUID,
    student_id: UUID,
) -> bool:
    """校验学生是否有权访问套题内的某道快照题目（套题已发布且学生属于套题关联的至少一个班级）。"""
    stmt = (
        select(AssignmentSetItem.id)
        .join(AssignmentSet, AssignmentSetItem.set_id == AssignmentSet.id)
        .join(AssignmentSetClass, AssignmentSetClass.set_id == AssignmentSet.id)
        .join(ClassStudent, ClassStudent.class_id == AssignmentSetClass.class_id)
        .where(
            AssignmentSetItem.assignment_id == assignment_id,
            AssignmentSet.is_published.is_(True),
            ClassStudent.student_id == student_id,
        )
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def get_published_assignment(
    db: AsyncSession,
    assignment_id: UUID,
    *,
    student: User | None = None,
    not_found_detail: str = "作业不存在或尚未发布",
) -> Assignment:
    """加载学生可访问的已发布作业（严格拦截私有题库题与非本班套题）。"""
    asg = (
        await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    ).scalar_one_or_none()
    if asg is None or not asg.is_published or asg.scope == AssignmentScope.BANK.value:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    if (
        asg.scope == AssignmentScope.SET_ITEM.value
        and student is not None
        and student.role == UserRole.STUDENT.value
    ):
        allowed = await is_student_allowed_set_item(db, asg.id, student.id)
        if not allowed:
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


def dump_entry_signature(sig: Any, language: AssignmentLanguage) -> dict[str, Any]:
    """将 Python 入口签名模型/字典序列化为 JSONB 字典，C/C++ 统一归一化为空字典 {}。"""
    if language != AssignmentLanguage.PYTHON or not sig:
        return {}
    if hasattr(sig, "model_dump"):
        return sig.model_dump(mode="json")
    if isinstance(sig, dict):
        return dict(sig)
    return {}


def count_test_cases(raw_cases: list[dict[str, Any]] | None) -> tuple[int, int]:
    """统计测试用例配置中的 (public_count, hidden_count)。"""
    pub = 0
    hid = 0
    for c in raw_cases or []:
        if isinstance(c, dict):
            if bool(c.get("is_public", True)):
                pub += 1
            else:
                hid += 1
    return pub, hid


def exclude_public_training_clause() -> Any:
    """SQLAlchemy 过滤条件：排除不设截止时间的公开日常训练题（不进教师人工核验队列）。"""
    return not_(
        and_(
            Assignment.scope.in_(
                [AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value]
            ),
            Assignment.deadline.is_(None),
        )
    )


async def get_teacher_owned_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
    *,
    not_found_detail: str = "目标班级不存在",
    forbidden_detail: str = "权限不足：无权管理其他教师创建的班级",
) -> CourseClass:
    """加载教学班级并严格校验其归属当前教师（越权返回 403）。"""
    cls = (
        await db.execute(select(CourseClass).where(CourseClass.id == class_id))
    ).scalar_one_or_none()
    if cls is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
    if cls.teacher_id != teacher.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=forbidden_detail)
    return cls


async def get_assignment_for_user_access(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
    *,
    missing_detail: str = "作业不存在",
    unpublished_detail: str = "作业不存在或尚未发布",
    teacher_forbidden_detail: str = "权限不足：无权访问其他教师创建的作业",
) -> Assignment:
    """按师生及管理员角色统一加载作业并执行私有题库隔离、班级归属与教师归属校验。"""
    asg = (
        await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    ).scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing_detail)
    if current_user.role == UserRole.ADMIN.value:
        return asg
    if current_user.role == UserRole.STUDENT.value:
        if asg.scope == AssignmentScope.BANK.value or not asg.is_published:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=unpublished_detail)
        if asg.scope == AssignmentScope.SET_ITEM.value:
            allowed = await is_student_allowed_set_item(db, asg.id, current_user.id)
            if not allowed:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=unpublished_detail,
                )
        return asg
    if current_user.role == UserRole.TEACHER.value:
        if asg.teacher_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=teacher_forbidden_detail,
            )
        return asg
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问目标作业")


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


def build_ilike_pattern(keyword: str) -> str:
    """转义 LIKE 通配符并构造包含匹配模式（配合 .ilike(..., escape='\\\\') 使用）。"""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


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
