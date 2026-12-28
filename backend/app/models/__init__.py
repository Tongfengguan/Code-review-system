"""核心业务物理表 ORM 模型汇总导出（原 6 张基础表 + 班级/套题/整组提交 6 张扩展表）。"""

from app.core.database import Base
from app.models.assignment import Assignment
from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent, CourseClass
from app.models.review_report import ReviewReport
from app.models.solution_post import SolutionPost
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User

__all__ = [
    "Assignment",
    "AssignmentSet",
    "AssignmentSetClass",
    "AssignmentSetItem",
    "Base",
    "ClassStudent",
    "CourseClass",
    "ReviewReport",
    "SetSubmission",
    "SolutionPost",
    "Submission",
    "TeacherReview",
    "User",
]
