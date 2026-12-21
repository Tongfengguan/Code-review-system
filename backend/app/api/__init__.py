"""FastAPI /api/v1 路由汇总注册器。"""

from fastapi import APIRouter

from app.api import (
    assignments,
    auth,
    leaderboard,
    submissions,
    teacher_assignments,
    teacher_reviews,
)

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(assignments.router)
api_v1_router.include_router(leaderboard.router)
api_v1_router.include_router(teacher_assignments.router)
api_v1_router.include_router(submissions.router)
api_v1_router.include_router(teacher_reviews.router)

__all__ = ["api_v1_router"]
