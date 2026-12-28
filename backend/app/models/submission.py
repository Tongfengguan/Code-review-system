"""表 4-3：submissions（学生多版本源码快照与协同审核状态机物理表 ORM 模型）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import CHAR, CheckConstraint, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.assignment import Assignment
    from app.models.review_report import ReviewReport
    from app.models.teacher_review import TeacherReview
    from app.models.user import User


class Submission(Base):
    """学生多版本源码快照与 7 态人机协同状态机表（含 3 个部分唯一索引并发锁）。"""

    __tablename__ = "submissions"
    __table_args__ = (
        CheckConstraint("version_no >= 1", name="ck_submissions_version_no"),
        CheckConstraint(
            "status IN ('ai_reviewing', 'ai_rejected', 'ai_passed', 'pending_teacher', "
            "'superseded', 'correct', 'returned', 'failed')",
            name="ck_submissions_status",
        ),
        Index(
            "uq_sub_asg_stu_ver",
            "assignment_id",
            "student_id",
            "version_no",
            unique=True,
        ),
        Index(
            "idx_sub_teacher_queue",
            "assignment_id",
            "status",
            "created_at",
        ),
        Index(
            "uq_sub_one_correct_per_stu",
            "assignment_id",
            "student_id",
            unique=True,
            postgresql_where=text("status = 'correct'"),
        ),
        Index(
            "uq_sub_one_pending_per_stu",
            "assignment_id",
            "student_id",
            unique=True,
            postgresql_where=text("status = 'pending_teacher'"),
        ),
        Index(
            "uq_sub_one_reviewing_per_stu",
            "assignment_id",
            "student_id",
            unique=True,
            postgresql_where=text("status = 'ai_reviewing'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignments.id", ondelete="CASCADE"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    filename: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="solution.py",
        server_default=text("'solution.py'"),
    )
    source_code: Mapped[str] = mapped_column(Text, nullable=False)
    code_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="ai_reviewing",
        server_default=text("'ai_reviewing'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    assignment: Mapped[Assignment] = relationship("Assignment", back_populates="submissions")
    student: Mapped[User] = relationship("User", back_populates="submissions")
    review_report: Mapped[ReviewReport | None] = relationship(
        "ReviewReport",
        back_populates="submission",
        uselist=False,
        cascade="all, delete-orphan",
    )
    teacher_review: Mapped[TeacherReview | None] = relationship(
        "TeacherReview",
        back_populates="submission",
        uselist=False,
        cascade="all, delete-orphan",
    )
