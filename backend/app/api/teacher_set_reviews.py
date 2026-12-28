"""教师端人工核验台：套题整组核验队列、详情与终审裁决路由模块。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.enums import SetSubmissionStatus
from app.schemas.sets import (
    TeacherSetReviewDecisionRequest,
    TeacherSetReviewDecisionResponse,
    TeacherSetReviewDetailResponse,
    TeacherSetReviewQueueResponse,
)
from app.services.set_service import (
    get_teacher_set_review_detail,
    list_teacher_set_review_queue,
    submit_teacher_set_review_decision,
)

router = APIRouter(prefix="/teacher/set-reviews", tags=["teacher-set-reviews"])


@router.get("/queue", response_model=TeacherSetReviewQueueResponse)
async def get_set_review_queue(
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    class_id: Annotated[UUID | None, Query()] = None,
    set_id: Annotated[UUID | None, Query()] = None,
    status_param: Annotated[str | None, Query(alias="status")] = (
        SetSubmissionStatus.PENDING_TEACHER.value
    ),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TeacherSetReviewQueueResponse:
    """分页拉取教师套题整组待审/已审队列（支持按班级、套题与状态筛选）。"""
    return await list_teacher_set_review_queue(
        db=db,
        teacher=current_teacher,
        class_id=class_id,
        set_id=set_id,
        status_param=status_param,
        page=page,
        page_size=page_size,
    )


@router.get("/{set_submission_id}", response_model=TeacherSetReviewDetailResponse)
async def get_set_review_detail(
    set_submission_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherSetReviewDetailResponse:
    """获取整组作业核验详情（返回套题各题权重、绑定最高 AI 达标提交 ID 与分值）。"""
    return await get_teacher_set_review_detail(
        db=db,
        set_submission_id=set_submission_id,
        teacher=current_teacher,
    )


@router.post("/{set_submission_id}", response_model=TeacherSetReviewDecisionResponse)
async def review_set_submission(
    set_submission_id: UUID,
    payload: TeacherSetReviewDecisionRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherSetReviewDecisionResponse:
    """教师对整组作业执行人工终审：采纳或微调单题分自动算加权总分通过，或打回重做。"""
    return await submit_teacher_set_review_decision(
        db=db,
        set_submission_id=set_submission_id,
        teacher=current_teacher,
        req=payload,
    )
