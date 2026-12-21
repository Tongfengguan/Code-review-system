"""表 4-5：teacher_reviews（教师人工终审记录物理表 ORM 模型）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.submission import Submission
    from app.models.user import User


class TeacherReview(Base):
    """教师人工终审记录表（一对一绑定 submission）。"""

    __tablename__ = "teacher_reviews"
    __table_args__ = (
        UniqueConstraint("submission_id", name="uq_teacher_reviews_submission_id"),
        CheckConstraint("decision IN ('correct', 'returned')", name="ck_teacher_reviews_decision"),
        CheckConstraint(
            "(decision = 'correct' AND final_score IS NOT NULL "
            "AND final_score >= 0 AND final_score <= 100) "
            "OR (decision = 'returned' AND (final_score IS NULL "
            "OR (final_score >= 0 AND final_score <= 100)))",
            name="ck_teacher_reviews_final_score",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    submission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
    )
    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    final_score: Mapped[float | None] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=True,
    )
    teacher_comment: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default=text("''"),
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    submission: Mapped[Submission] = relationship("Submission", back_populates="teacher_review")
    teacher: Mapped[User] = relationship("User", back_populates="teacher_reviews")
