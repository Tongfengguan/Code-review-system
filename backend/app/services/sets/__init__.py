"""作业套题领域服务子包（按领域公用、教师 CRUD、学生整组流程、学情分析与整组核验拆分子模块）。"""

from app.services.sets.analytics import get_teacher_set_stats
from app.services.sets.domain import (
    build_student_assignment_set_context,
    compute_weighted_part,
    parse_item_snapshots,
    pick_best_ai_passed_submission,
)
from app.services.sets.review_workflow import (
    get_teacher_set_review_detail,
    list_teacher_set_review_queue,
    submit_teacher_set_review_decision,
)
from app.services.sets.student_flow import (
    build_student_set_progress,
    get_student_set_detail,
    list_student_sets,
    submit_student_set,
)
from app.services.sets.teacher_crud import (
    create_teacher_set,
    delete_teacher_set,
    get_teacher_set_detail,
    list_teacher_sets,
    update_teacher_set,
)

__all__ = [
    "build_student_assignment_set_context",
    "build_student_set_progress",
    "compute_weighted_part",
    "create_teacher_set",
    "delete_teacher_set",
    "get_student_set_detail",
    "get_teacher_set_detail",
    "get_teacher_set_review_detail",
    "get_teacher_set_stats",
    "list_student_sets",
    "list_teacher_set_review_queue",
    "list_teacher_sets",
    "parse_item_snapshots",
    "pick_best_ai_passed_submission",
    "submit_student_set",
    "submit_teacher_set_review_decision",
    "update_teacher_set",
]
