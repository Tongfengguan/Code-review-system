"""接口 9（0 LLM 公开用例试运行）与接口 10（两段短事务 POST-SSE 流式初审）路由模块。

关键连接池红线：
- 接口 10 (POST /assignments/{assignment_id}/submissions/stream) 返回 StreamingResponse，
  严禁在任何路由依赖链中使用带 yield 的 Depends(get_db_session)（否则 FastAPI 会在整个推流期间
  挂起该会话不释放连接，违背“流式运行期 0 DB 连接占用”红线）。
- 因此本模块为流式端点提供非 yield 的 get_stream_student 鉴权依赖，使用短生命周期
  session_factory() 查询用户后立即退出上下文关闭连接。
"""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db_session
from app.core.security import (
    bearer_scheme,
    extract_user_id_from_credentials,
    get_current_student,
)
from app.models.user import User
from app.schemas.enums import UserRole
from app.schemas.submissions import (
    DryRunRequest,
    DryRunResponse,
    StudentCustomRunRequest,
    StudentCustomRunResponse,
    SubmissionStreamRequest,
)
from app.services import review_service
from app.services.review_service import (
    create_reviewing_submission_tx1,
    get_db_session_factory,
    get_review_concurrency_semaphore,
    get_review_pipeline,
    run_assignment_custom_run,
    run_assignment_dry_run,
    stream_submission_review_events,
)
from review_engine.pipeline import ReviewPipeline

router = APIRouter(prefix="/assignments", tags=["review-stream"])


async def get_stream_student(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession],
        Depends(get_db_session_factory),
    ],
) -> User:
    """面向 StreamingResponse 的零连接驻留鉴权依赖：校验学生身份并在返回前立即关闭数据库会话。"""
    user_uuid = extract_user_id_from_credentials(credentials)

    async with session_factory() as db:
        user = (await db.execute(select(User).where(User.id == user_uuid))).scalar_one_or_none()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="当前认证用户不存在或已被移除",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.role != UserRole.STUDENT.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：该接口仅允许学生角色访问",
        )
    return user


@router.post("/{assignment_id}/dry-run", response_model=DryRunResponse)
async def dry_run_assignment_public_cases(
    assignment_id: UUID,
    payload: DryRunRequest,
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> DryRunResponse:
    """接口 9：学生端 0 LLM 一键试运行公开测试用例（不创建 submissions 记录）。"""
    return await run_assignment_dry_run(
        db=db,
        assignment_id=assignment_id,
        req=payload,
        student=current_student,
    )


@router.post("/{assignment_id}/custom-run", response_model=StudentCustomRunResponse)
async def custom_run_assignment_input(
    assignment_id: UUID,
    payload: StudentCustomRunRequest,
    current_student: Annotated[User, Depends(get_current_student)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentCustomRunResponse:
    """学生端 0 LLM 自定义输入沙箱自测（不写库，不触碰任何隐藏用例）。"""
    return await run_assignment_custom_run(
        db=db,
        assignment_id=assignment_id,
        req=payload,
        student=current_student,
    )


@router.post("/{assignment_id}/submissions/stream")
async def stream_assignment_submission_review(
    assignment_id: UUID,
    payload: SubmissionStreamRequest,
    request: Request,
    current_student: Annotated[User, Depends(get_stream_student)],
    session_factory: Annotated[
        async_sessionmaker[AsyncSession],
        Depends(get_db_session_factory),
    ],
    pipeline: Annotated[ReviewPipeline, Depends(get_review_pipeline)],
) -> StreamingResponse:
    """接口 10：两段短事务 POST-SSE 流式初审网关（前置限流 + 零占库推流 + 行锁覆盖旧单）。"""
    sem = get_review_concurrency_semaphore()
    try:
        await asyncio.wait_for(
            sem.acquire(),
            timeout=review_service.REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC,
        )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="当前并发评审人数已达上限，请稍后再试",
        ) from exc

    sem_released = False

    def _release_once() -> None:
        nonlocal sem_released
        if not sem_released:
            sem_released = True
            sem.release()

    transferred_to_stream = False
    try:
        prepared = await create_reviewing_submission_tx1(
            session_factory=session_factory,
            assignment_id=assignment_id,
            student=current_student,
            req=payload,
        )
        event_stream = stream_submission_review_events(
            request=request,
            prepared=prepared,
            session_factory=session_factory,
            pipeline=pipeline,
            release_semaphore=_release_once,
        )
        response = StreamingResponse(
            event_stream,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        transferred_to_stream = True
        return response
    finally:
        if not transferred_to_stream:
            _release_once()
