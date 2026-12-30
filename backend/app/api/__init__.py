"""FastAPI /api/v1 全部 REST 与 POST-SSE 路由汇总注册器。"""

from fastapi import APIRouter

from app.api import (
    admin,
    assignments,
    auth,
    leaderboard,
    profile,
    review_stream,
    solutions,
    student_sets,
    submissions,
    teacher_assignments,
    teacher_bank,
    teacher_classes,
    teacher_reviews,
    teacher_set_reviews,
    teacher_sets,
    teacher_students,
)

api_v1_router = APIRouter()
api_v1_router.include_router(auth.router)
api_v1_router.include_router(admin.router)
api_v1_router.include_router(assignments.router)
api_v1_router.include_router(student_sets.router)
api_v1_router.include_router(profile.router)
api_v1_router.include_router(solutions.router)
api_v1_router.include_router(leaderboard.router)
api_v1_router.include_router(teacher_assignments.router)
api_v1_router.include_router(teacher_classes.router)
api_v1_router.include_router(teacher_bank.router)
api_v1_router.include_router(teacher_sets.router)
api_v1_router.include_router(teacher_set_reviews.router)
api_v1_router.include_router(teacher_students.router)
api_v1_router.include_router(review_stream.router)
api_v1_router.include_router(submissions.router)
api_v1_router.include_router(teacher_reviews.router)

__all__ = ["api_v1_router"]
