"""常规 REST 业务逻辑服务层汇总导出（不含 Wave 2 的流式 SSE 与试运行服务）。"""

from app.services.assignment_service import (
    create_assignment,
    get_assignment_detail_for_user,
    list_assignments_for_user,
    update_assignment,
)
from app.services.auth_service import authenticate_and_issue_token
from app.services.leaderboard_service import (
    get_assignment_leaderboard,
    mask_display_name,
    mask_student_no,
)
from app.services.submission_service import (
    get_submission_report_detail,
    get_submissions_diff,
    list_my_submissions,
)
from app.services.teacher_service import (
    get_teacher_assignment_stats,
    get_teacher_review_queue,
    submit_teacher_review_decision,
)

__all__ = [
    "authenticate_and_issue_token",
    "create_assignment",
    "get_assignment_detail_for_user",
    "get_assignment_leaderboard",
    "get_submission_report_detail",
    "get_submissions_diff",
    "get_teacher_assignment_stats",
    "get_teacher_review_queue",
    "list_assignments_for_user",
    "list_my_submissions",
    "mask_display_name",
    "mask_student_no",
    "submit_teacher_review_decision",
    "update_assignment",
]
