"""作业题解区业务逻辑（防抄袭门控、列表查询、发布、编辑与删除）。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.solution_post import SolutionPost
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import AssignmentLanguage, SubmissionStatus, UserRole
from app.schemas.solutions import (
    SolutionListResponse,
    SolutionPostCreateRequest,
    SolutionPostItemResponse,
    SolutionPostUpdateRequest,
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def _load_assignment_or_404(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
) -> Assignment:
    res = await db.execute(select(Assignment).where(Assignment.id == assignment_id))
    asg = res.scalar_one_or_none()
    if asg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在")

    if current_user.role == UserRole.STUDENT.value and not asg.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="作业不存在或尚未发布")

    if current_user.role == UserRole.TEACHER.value and asg.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权管理其他教师作业的题解区",
        )
    return asg


async def _check_solution_access(
    db: AsyncSession,
    assignment: Assignment,
    current_user: User,
) -> tuple[bool, bool, str | None]:
    """检查当前用户是否满足题解区查看/发布条件。

    规则：
    - 归属教师：始终可查看与发布。
    - 学生：本人已通过该题（存在 status='correct' 提交）或题目已过截止时间，方可查看与发布。
    """
    if current_user.role == UserRole.TEACHER.value:
        return True, True, None

    now = datetime.now(UTC)
    if assignment.deadline is not None and now >= _ensure_utc(assignment.deadline):
        return True, True, None

    passed_res = await db.execute(
        select(Submission.id)
        .where(
            Submission.assignment_id == assignment.id,
            Submission.student_id == current_user.id,
            Submission.status == SubmissionStatus.CORRECT.value,
        )
        .limit(1)
    )
    if passed_res.scalar_one_or_none() is not None:
        return True, True, None

    return (
        False,
        False,
        "为保障作业公平性，需本人通过本题（教师终审正确）或题目截止后方可查看与发布题解。",
    )


def _to_item_response(
    post: SolutionPost,
    assignment: Assignment,
    current_user: User,
) -> SolutionPostItemResponse:
    is_author = post.author_id == current_user.id
    is_owner_teacher = (
        current_user.role == UserRole.TEACHER.value and assignment.teacher_id == current_user.id
    )
    return SolutionPostItemResponse(
        id=post.id,
        assignment_id=post.assignment_id,
        author_id=post.author_id,
        author_display_name=post.author.display_name,
        author_role=UserRole(post.author.role),
        author_student_no=post.author.student_no,
        title=post.title,
        content_md=post.content_md,
        code=post.code,
        language=AssignmentLanguage(post.language),
        can_edit=is_author,
        can_delete=is_author or is_owner_teacher,
        created_at=post.created_at,
        updated_at=post.updated_at,
    )


async def list_solutions(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
) -> SolutionListResponse:
    """获取指定作业的题解列表（未达解锁条件时返回空列表与锁态原因）。"""
    asg = await _load_assignment_or_404(db, assignment_id, current_user)
    can_access, can_post, reason = await _check_solution_access(db, asg, current_user)
    if not can_access:
        return SolutionListResponse(
            can_access=False,
            can_post=False,
            access_reason=reason,
            total=0,
            items=[],
        )

    stmt = (
        select(SolutionPost)
        .options(selectinload(SolutionPost.author))
        .where(SolutionPost.assignment_id == asg.id)
        .order_by(SolutionPost.created_at.desc(), SolutionPost.id.desc())
    )
    posts = (await db.execute(stmt)).scalars().all()
    items = [_to_item_response(p, asg, current_user) for p in posts]
    return SolutionListResponse(
        can_access=True,
        can_post=can_post,
        access_reason=None,
        total=len(items),
        items=items,
    )


async def create_solution_post(
    db: AsyncSession,
    assignment_id: UUID,
    current_user: User,
    req: SolutionPostCreateRequest,
) -> SolutionPostItemResponse:
    """发布新题解（校验解锁门控）。"""
    asg = await _load_assignment_or_404(db, assignment_id, current_user)
    can_access, can_post, reason = await _check_solution_access(db, asg, current_user)
    if not can_access or not can_post:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=reason or "当前暂不可发布题解",
        )

    title = req.title.strip()
    content_md = req.content_md.strip()
    code = req.code.replace("\r\n", "\n").replace("\r", "\n")
    if not title or not content_md or not code.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="题解标题、思路说明与分享代码均不能为空",
        )

    now = datetime.now(UTC)
    post = SolutionPost(
        assignment_id=asg.id,
        author_id=current_user.id,
        title=title,
        content_md=content_md,
        code=code,
        language=asg.language,
        created_at=now,
        updated_at=now,
    )
    db.add(post)
    await db.commit()

    refreshed = (
        await db.execute(
            select(SolutionPost)
            .options(selectinload(SolutionPost.author))
            .where(SolutionPost.id == post.id)
        )
    ).scalar_one()
    return _to_item_response(refreshed, asg, current_user)


async def update_solution_post(
    db: AsyncSession,
    assignment_id: UUID,
    post_id: UUID,
    current_user: User,
    req: SolutionPostUpdateRequest,
) -> SolutionPostItemResponse:
    """编辑已有题解（仅作者本人可编辑）。"""
    asg = await _load_assignment_or_404(db, assignment_id, current_user)
    post = (
        await db.execute(
            select(SolutionPost)
            .options(selectinload(SolutionPost.author))
            .where(
                SolutionPost.id == post_id,
                SolutionPost.assignment_id == asg.id,
            )
        )
    ).scalar_one_or_none()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="题解不存在")

    if post.author_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：仅题解作者本人可编辑",
        )

    title = req.title.strip()
    content_md = req.content_md.strip()
    code = req.code.replace("\r\n", "\n").replace("\r", "\n")
    if not title or not content_md or not code.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="题解标题、思路说明与分享代码均不能为空",
        )

    post.title = title
    post.content_md = content_md
    post.code = code
    post.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(post)
    return _to_item_response(post, asg, current_user)


async def delete_solution_post(
    db: AsyncSession,
    assignment_id: UUID,
    post_id: UUID,
    current_user: User,
) -> None:
    """删除题解（作者本人或作业归属教师可删除）。"""
    asg = await _load_assignment_or_404(db, assignment_id, current_user)
    post = (
        await db.execute(
            select(SolutionPost).where(
                SolutionPost.id == post_id,
                SolutionPost.assignment_id == asg.id,
            )
        )
    ).scalar_one_or_none()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="题解不存在")

    is_author = post.author_id == current_user.id
    is_owner_teacher = (
        current_user.role == UserRole.TEACHER.value and asg.teacher_id == current_user.id
    )
    if not (is_author or is_owner_teacher):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：仅作者或作业归属教师可删除该题解",
        )

    await db.delete(post)
    await db.commit()
