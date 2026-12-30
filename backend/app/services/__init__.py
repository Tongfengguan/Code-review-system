"""业务网关服务层汇总导出（常规 REST 服务、0-LLM 试运行、两段短事务 POST-SSE、套题组卷与巡检）。"""

from app.core.database import get_db_session_factory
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
from app.services.review import (
    PreparedStreamReview,
    SafeReviewStreamingResponse,
    StreamLifecycleState,
    create_reviewing_submission_tx1,
    encode_sse_frame,
    finalize_submission_review_tx2,
    get_review_concurrency_semaphore,
    get_review_pipeline,
    mark_submission_failed_tx,
    recover_zombie_reviews,
    recover_zombie_reviews_with_ids,
    run_assignment_dry_run,
    run_periodic_maintenance_loop,
    stream_submission_review_events,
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
    "PreparedStreamReview",
    "SafeReviewStreamingResponse",
    "StreamLifecycleState",
    "authenticate_and_issue_token",
    "create_assignment",
    "create_reviewing_submission_tx1",
    "encode_sse_frame",
    "finalize_submission_review_tx2",
    "get_assignment_detail_for_user",
    "get_assignment_leaderboard",
    "get_db_session_factory",
    "get_review_concurrency_semaphore",
    "get_review_pipeline",
    "get_submission_report_detail",
    "get_submissions_diff",
    "get_teacher_assignment_stats",
    "get_teacher_review_queue",
    "list_assignments_for_user",
    "list_my_submissions",
    "mark_submission_failed_tx",
    "mask_display_name",
    "mask_student_no",
    "recover_zombie_reviews",
    "recover_zombie_reviews_with_ids",
    "run_assignment_dry_run",
    "run_periodic_maintenance_loop",
    "stream_submission_review_events",
    "submit_teacher_review_decision",
    "update_assignment",
]
