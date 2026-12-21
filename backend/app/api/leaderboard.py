"""单题通过人数与脱敏 Top 10 排行榜路由模块（接口 5）。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.leaderboard import LeaderboardResponse
from app.services.leaderboard_service import get_assignment_leaderboard

router = APIRouter(prefix="/assignments", tags=["leaderboard"])


@router.get("/{assignment_id}/leaderboard", response_model=LeaderboardResponse)
async def get_leaderboard(
    assignment_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> LeaderboardResponse:
    """接口 5：查询单题已通过人数、本人排名与脱敏 Top 10 排行榜（仅纳入 correct）。"""
    return await get_assignment_leaderboard(
        db=db,
        assignment_id=assignment_id,
        current_user=current_user,
    )
