"""表 4-2：assignments（代码作业任务与 AI 初审门槛物理表 ORM 模型）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.solution_post import SolutionPost
    from app.models.submission import Submission
    from app.models.user import User


class Assignment(Base):
    """代码作业任务与 AI 初审门槛配置表。"""

    __tablename__ = "assignments"
    __table_args__ = (
        CheckConstraint("language IN ('python', 'c', 'cpp')", name="ck_assignments_language"),
        CheckConstraint(
            "policy_level IN ('strict_socratic', 'guided_hint')",
            name="ck_assignments_policy_level",
        ),
        CheckConstraint(
            "scope IN ('bank', 'set_item', 'public', 'standalone')",
            name="ck_assignments_scope",
        ),
        CheckConstraint(
            "bank_status IN ('draft', 'ready')",
            name="ck_assignments_bank_status",
        ),
        Index("idx_assignments_scope_teacher", "scope", "teacher_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    description_md: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="python",
        server_default=text("'python'"),
    )
    starter_code: Mapped[str] = mapped_column(Text, nullable=False)
    reference_solution: Mapped[str | None] = mapped_column(Text, nullable=True)
    entry_signature: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    rubric_config: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    test_cases_config: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    ai_pass_threshold: Mapped[float] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=False,
        default=60.0,
        server_default=text("60.00"),
    )
    max_score: Mapped[float] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=False,
        default=100.0,
        server_default=text("100.00"),
    )
    policy_level: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="strict_socratic",
        server_default=text("'strict_socratic'"),
    )
    deadline: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    is_published: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="public",
        server_default=text("'public'"),
    )
    bank_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="ready",
        server_default=text("'ready'"),
    )
    source_problem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignments.id", ondelete="SET NULL"),
        nullable=True,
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

    teacher: Mapped[User] = relationship("User", back_populates="published_assignments")
    submissions: Mapped[list[Submission]] = relationship(
        "Submission",
        back_populates="assignment",
        cascade="all, delete-orphan",
    )
    solution_posts: Mapped[list[SolutionPost]] = relationship(
        "SolutionPost",
        back_populates="assignment",
        cascade="all, delete-orphan",
    )
