"""核心业务物理表 ORM 模型汇总导出（5 张核心表 + solution_posts 题解区扩展表）。"""

from app.core.database import Base
from app.models.assignment import Assignment
from app.models.review_report import ReviewReport
from app.models.solution_post import SolutionPost
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User

__all__ = [
    "Assignment",
    "Base",
    "ReviewReport",
    "SolutionPost",
    "Submission",
    "TeacherReview",
    "User",
]
