"""FastAPI /api/v1 全部 27 个 REST 与 POST-SSE 路由汇总注册器。

包含 15 个核心业务闭环接口与 12 个扩展接口
（公开题库、个人中心、题解社区、ZIP 导题、教师自定义运行、教师注册与学生批量导入）。
"""

from fastapi import APIRouter

from app.api import (
    assignments,
    auth,
    leaderboard,
    profile,
    review_stream,
    solutions,
    submissions,
    teacher_assignments,
    teacher_reviews,
    teacher_students,
)

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(assignments.router)
api_v1_router.include_router(profile.router)
api_v1_router.include_router(solutions.router)
api_v1_router.include_router(leaderboard.router)
api_v1_router.include_router(teacher_assignments.router)
api_v1_router.include_router(teacher_students.router)
api_v1_router.include_router(review_stream.router)
api_v1_router.include_router(submissions.router)
api_v1_router.include_router(teacher_reviews.router)

__all__ = ["api_v1_router"]
