"""核心物理表与人机协同状态机枚举契约。"""

from enum import StrEnum


class UserRole(StrEnum):
    """users.role 枚举（学生 / 教师 / 系统管理员三角色）。"""

    STUDENT = "student"
    TEACHER = "teacher"
    ADMIN = "admin"


class AssignmentLanguage(StrEnum):
    """assignments.language 枚举（支持 Python 3 函数模式、C11 / C++17 main() 模式）。"""

    PYTHON = "python"
    C = "c"
    CPP = "cpp"


class AssignmentPolicyLevel(StrEnum):
    """assignments.policy_level 防泄露教学引导策略级别枚举。"""

    STRICT_SOCRATIC = "strict_socratic"
    GUIDED_HINT = "guided_hint"


class AssignmentScope(StrEnum):
    """assignments.scope 用途隔离枚举：私有题库 / 套题副本 / 公开训练题 / 独立单题。"""

    BANK = "bank"
    SET_ITEM = "set_item"
    PUBLIC = "public"
    STANDALONE = "standalone"


class BankProblemStatus(StrEnum):
    """教师私有题库题目编辑状态枚举：编辑中草稿 / 已完成就绪。"""

    DRAFT = "draft"
    READY = "ready"


class SubmissionStatus(StrEnum):
    """submissions.status 人机协同状态机枚举（含套题单题达标暂存态 ai_passed）。"""

    AI_REVIEWING = "ai_reviewing"
    AI_REJECTED = "ai_rejected"
    AI_PASSED = "ai_passed"
    PENDING_TEACHER = "pending_teacher"
    SUPERSEDED = "superseded"
    CORRECT = "correct"
    RETURNED = "returned"
    FAILED = "failed"


class StudentAssignmentViewStatus(StrEnum):
    """前端大厅与学情聚合视图状态枚举（包含未提交态 unsubmitted + 全部提交物理态）。"""

    UNSUBMITTED = "unsubmitted"
    AI_REVIEWING = "ai_reviewing"
    AI_REJECTED = "ai_rejected"
    AI_PASSED = "ai_passed"
    PENDING_TEACHER = "pending_teacher"
    SUPERSEDED = "superseded"
    CORRECT = "correct"
    RETURNED = "returned"
    FAILED = "failed"


class SetSubmissionStatus(StrEnum):
    """set_submissions.status 整组作业提交状态机枚举。"""

    IN_PROGRESS = "in_progress"
    PENDING_TEACHER = "pending_teacher"
    CORRECT = "correct"
    RETURNED = "returned"


class TeacherDecision(StrEnum):
    """teacher_reviews.decision 教师人工终审结论枚举。"""

    CORRECT = "correct"
    RETURNED = "returned"
