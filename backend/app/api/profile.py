"""公开题目列表与学生个人中心（个人信息、我的班级、我的题目、提交记录）路由模块。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_student, get_current_user
from app.models.user import User
from app.schemas.enums import AssignmentLanguage, SubmissionStatus
from app.schemas.profile import (
    ProfileOverviewResponse,
    ProfileProblemListResponse,
    ProfileSubmissionListResponse,
    PublicProblemListResponse,
)
from app.services.profile_service import (
    ProfileProblemScope,
    PublicProblemSortBy,
    PublicProblemStatusFilter,
    get_profile_overview,
    list_profile_problems,
    list_profile_submissions,
    list_public_problems,
)

router = APIRouter(tags=["public-problems-and-profile"])


@router.get("/problems/public", response_model=PublicProblemListResponse)
async def get_public_problems(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    keyword: Annotated[str | None, Query(max_length=128)] = None,
    language: Annotated[AssignmentLanguage | None, Query()] = None,
    status: Annotated[PublicProblemStatusFilter, Query()] = "all",
    sort_by: Annotated[PublicProblemSortBy, Query()] = "default",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 15,
) -> PublicProblemListResponse:
    """获取公开题目列表（学生与教师均可浏览，服务端筛选、排序与分页）。"""
    return await list_public_problems(
        db=db,
        current_user=current_user,
        keyword=keyword,
        language=language,
        status_filter=status,
        sort_by=sort_by,
        page=page,
        page_size=page_size,
    )


@router.get("/profile/overview", response_model=ProfileOverviewResponse)
async def get_my_profile_overview(
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileOverviewResponse:
    """获取学生个人中心总览（个人信息、统计指标、我的班级、得分走势与最近提交）。"""
    return await get_profile_overview(db=db, current_user=current_student)


@router.get("/profile/problems", response_model=ProfileProblemListResponse)
async def get_my_profile_problems(
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    scope: Annotated[ProfileProblemScope, Query()] = "submitted",
    language: Annotated[AssignmentLanguage | None, Query()] = None,
    keyword: Annotated[str | None, Query(max_length=128)] = None,
) -> ProfileProblemListResponse:
    """获取个人中心「我的题目」（支持已提交/已通过/未通过/全部筛选）。"""
    return await list_profile_problems(
        db=db,
        current_user=current_student,
        scope=scope,
        language=language,
        keyword=keyword,
    )


@router.get("/profile/submissions", response_model=ProfileSubmissionListResponse)
async def get_my_profile_submissions(
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    keyword: Annotated[str | None, Query(max_length=128)] = None,
    status: Annotated[SubmissionStatus | None, Query()] = None,
    language: Annotated[AssignmentLanguage | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 12,
) -> ProfileSubmissionListResponse:
    """获取个人中心跨作业全局「提交记录」（支持关键词、状态、语言筛选与分页）。"""
    return await list_profile_submissions(
        db=db,
        current_user=current_student,
        keyword=keyword,
        status_filter=status,
        language=language,
        page=page,
        page_size=page_size,
    )
