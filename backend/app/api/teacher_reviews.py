"""教师人工核验待审队列与终审裁决路由模块（接口 14~15）。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.enums import SubmissionStatus
from app.schemas.teacher import (
    TeacherCustomRunRequest,
    TeacherCustomRunResponse,
    TeacherReviewDecisionRequest,
    TeacherReviewDecisionResponse,
    TeacherReviewQueueResponse,
)
from app.services.review_service import run_teacher_custom_test
from app.services.teacher_service import (
    get_teacher_review_queue,
    submit_teacher_review_decision,
)

router = APIRouter(prefix="/teacher/reviews", tags=["teacher-reviews"])


@router.get("/queue", response_model=TeacherReviewQueueResponse)
async def list_review_queue(
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    assignment_id: Annotated[UUID | None, Query()] = None,
    status_param: Annotated[str | None, Query(alias="status")] = (
        SubmissionStatus.PENDING_TEACHER.value
    ),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TeacherReviewQueueResponse:
    """接口 14：分页拉取当前教师归属作业的核验队列（默认 pending_teacher 且排除 superseded）。"""
    return await get_teacher_review_queue(
        db=db,
        teacher=current_teacher,
        assignment_id=assignment_id,
        status_param=status_param,
        page=page,
        page_size=page_size,
    )


@router.post("/{submission_id}/run", response_model=TeacherCustomRunResponse)
async def run_student_submission_with_custom_input(
    submission_id: UUID,
    payload: TeacherCustomRunRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherCustomRunResponse:
    """教师端使用自定义样例在加固沙箱中运行学生提交的代码（0 LLM，不写库）。"""
    return await run_teacher_custom_test(
        db=db,
        submission_id=submission_id,
        teacher=current_teacher,
        req=payload,
    )


@router.post("/{submission_id}", response_model=TeacherReviewDecisionResponse)
async def review_submission_decision(
    submission_id: UUID,
    payload: TeacherReviewDecisionRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherReviewDecisionResponse:
    """接口 15：教师对 pending_teacher 提交执行行锁核验，标为 correct 或 returned。"""
    return await submit_teacher_review_decision(
        db=db,
        submission_id=submission_id,
        teacher=current_teacher,
        req=payload,
    )
