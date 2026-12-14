"""5 张核心物理表与人机协同状态机枚举契约。"""

from enum import StrEnum


class UserRole(StrEnum):
    """users.role 枚举（师生双角色）。"""

    STUDENT = "student"
    TEACHER = "teacher"


class AssignmentLanguage(StrEnum):
    """assignments.language 枚举（支持 Python 3 函数模式、C11 / C++17 main() 模式）。"""

    PYTHON = "python"
    C = "c"
    CPP = "cpp"


class AssignmentPolicyLevel(StrEnum):
    """assignments.policy_level 防泄露教学引导策略级别枚举。"""

    STRICT_SOCRATIC = "strict_socratic"
    GUIDED_HINT = "guided_hint"


class SubmissionStatus(StrEnum):
    """submissions.status 7 态人机协同状态机枚举。"""

    AI_REVIEWING = "ai_reviewing"
    AI_REJECTED = "ai_rejected"
    PENDING_TEACHER = "pending_teacher"
    SUPERSEDED = "superseded"
    CORRECT = "correct"
    RETURNED = "returned"
    FAILED = "failed"


class StudentAssignmentViewStatus(StrEnum):
    """前端大厅与单题学情聚合视图状态枚举（包含未提交态 unsubmitted + 7 种提交物理态）。"""

    UNSUBMITTED = "unsubmitted"
    AI_REVIEWING = "ai_reviewing"
    AI_REJECTED = "ai_rejected"
    PENDING_TEACHER = "pending_teacher"
    SUPERSEDED = "superseded"
    CORRECT = "correct"
    RETURNED = "returned"
    FAILED = "failed"


class TeacherDecision(StrEnum):
    """teacher_reviews.decision 教师人工终审结论枚举。"""

    CORRECT = "correct"
    RETURNED = "returned"
