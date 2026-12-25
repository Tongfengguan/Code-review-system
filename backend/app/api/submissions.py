"""学生历史提交列表、双版本 Diff 对比与完整评审报告详情路由模块（接口 11~13）。

注：接口 9 (dry-run) 与接口 10 (submissions/stream) 由 Wave 2 独立模块挂载。
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_student, get_current_user
from app.models.user import User
from app.schemas.submissions import (
    ReviewReportDetailResponse,
    StudentReviewReportDetailResponse,
    SubmissionDiffResponse,
    SubmissionHistoryItemResponse,
    TeacherReviewReportDetailResponse,
)
from app.services.submission_service import (
    get_submission_report_detail,
    get_submissions_diff,
    list_my_submissions,
)

router = APIRouter(tags=["submissions"])


@router.get(
    "/assignments/{assignment_id}/submissions/mine",
    response_model=list[SubmissionHistoryItemResponse],
)
async def get_my_assignment_submissions(
    assignment_id: UUID,
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[SubmissionHistoryItemResponse]:
    """接口 11：查询当前登录学生在指定作业下的全部历史提交版本。"""
    return await list_my_submissions(
        db=db,
        assignment_id=assignment_id,
        student=current_student,
    )


@router.get("/submissions/diff", response_model=SubmissionDiffResponse)
async def diff_submissions(
    base_id: Annotated[UUID, Query(description="基准版本提交 ID")],
    target_id: Annotated[UUID, Query(description="目标版本提交 ID")],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SubmissionDiffResponse:
    """接口 12：生成同一作业两个历史提交版本的标准 unified_diff（仅本人或教师可查）。"""
    return await get_submissions_diff(
        db=db,
        base_id=base_id,
        target_id=target_id,
        current_user=current_user,
    )


@router.get("/submissions/{submission_id}/report", response_model=ReviewReportDetailResponse)
async def get_submission_report(
    submission_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentReviewReportDetailResponse | TeacherReviewReportDetailResponse:
    """接口 13：查询提交对应的评审报告详情（学生端与教师端 DTO 严格隔离）。"""
    return await get_submission_report_detail(
        db=db,
        submission_id=submission_id,
        current_user=current_user,
    )
