"""5 张核心业务物理表 ORM 模型汇总导出（严禁新增第 6 张业务物理表）。"""

from app.core.database import Base
from app.models.assignment import Assignment
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User

__all__ = [
    "Assignment",
    "Base",
    "ReviewReport",
    "Submission",
    "TeacherReview",
    "User",
]
