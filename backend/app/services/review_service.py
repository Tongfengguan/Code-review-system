"""评审编排与 0-LLM 沙箱试运行服务兼容门面（实现已按职责拆分至 app.services.review 子包）。"""

from __future__ import annotations

from app.core.config import settings
from app.core.database import get_db_session_factory
from app.services.review.cache import (
    emit_cached_pipeline_events as _emit_cached_pipeline_events,
)
from app.services.review.cache import (
    find_reusable_cached_review_output as _find_reusable_cached_review_output,
)
from app.services.review.maintenance import (
    recover_zombie_reviews,
    recover_zombie_reviews_with_ids,
    run_periodic_maintenance_loop,
)
from app.services.review.public_judge import (
    execute_public_training_judge as _execute_public_training_judge,
)
from app.services.review.runtime import (
    REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC,
    SSE_HEARTBEAT_INTERVAL_SEC,
    SSE_POLL_INTERVAL_SEC,
    close_shared_llm_clients,
    get_review_concurrency_semaphore,
    get_review_pipeline,
    get_shared_llm_client,
)
from app.services.review.sandbox_runs import (
    run_assignment_custom_run,
    run_assignment_dry_run,
    run_teacher_custom_test,
    run_teacher_verify_cases,
)
from app.services.review.stream_tx import (
    PreparedStreamReview,
    SafeReviewStreamingResponse,
    StreamLifecycleState,
    create_reviewing_submission_tx1,
    encode_sse_frame,
    finalize_submission_review_tx2,
    mark_submission_failed_tx,
    stream_submission_review_events,
)
from app.services.review.stream_tx import (
    sanitize_sse_event_payload_for_student as _sanitize_sse_event_payload_for_student,
)
from review_engine.sandbox_runner import run_tests_in_sandbox
from review_engine.static_analyzer import analyze_static

__all__ = [
    "PreparedStreamReview",
    "REVIEW_CONCURRENCY_ACQUIRE_TIMEOUT_SEC",
    "SSE_HEARTBEAT_INTERVAL_SEC",
    "SSE_POLL_INTERVAL_SEC",
    "SafeReviewStreamingResponse",
    "StreamLifecycleState",
    "_emit_cached_pipeline_events",
    "_execute_public_training_judge",
    "_find_reusable_cached_review_output",
    "_sanitize_sse_event_payload_for_student",
    "analyze_static",
    "close_shared_llm_clients",
    "create_reviewing_submission_tx1",
    "encode_sse_frame",
    "finalize_submission_review_tx2",
    "get_db_session_factory",
    "get_review_concurrency_semaphore",
    "get_review_pipeline",
    "get_shared_llm_client",
    "mark_submission_failed_tx",
    "recover_zombie_reviews",
    "recover_zombie_reviews_with_ids",
    "run_assignment_custom_run",
    "run_assignment_dry_run",
    "run_periodic_maintenance_loop",
    "run_teacher_custom_test",
    "run_teacher_verify_cases",
    "run_tests_in_sandbox",
    "settings",
    "stream_submission_review_events",
]
