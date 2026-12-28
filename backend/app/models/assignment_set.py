"""作业套题、套题班级关联、套题题目权重与整组提交物理表 ORM 模型。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.assignment import Assignment
    from app.models.course_class import CourseClass
    from app.models.user import User


class AssignmentSet(Base):
    """教师组卷生成的作业套题表（可同时发布给多个班级）。"""

    __tablename__ = "assignment_sets"
    __table_args__ = (
        Index("idx_assignment_sets_teacher_id", "teacher_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    teacher_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    description_md: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default=text("''"),
    )
    deadline: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    is_published: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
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

    teacher: Mapped[User] = relationship("User")
    class_links: Mapped[list[AssignmentSetClass]] = relationship(
        "AssignmentSetClass",
        back_populates="assignment_set",
        cascade="all, delete-orphan",
    )
    items: Mapped[list[AssignmentSetItem]] = relationship(
        "AssignmentSetItem",
        back_populates="assignment_set",
        cascade="all, delete-orphan",
        order_by="AssignmentSetItem.sort_order.asc()",
    )
    set_submissions: Mapped[list[SetSubmission]] = relationship(
        "SetSubmission",
        back_populates="assignment_set",
        cascade="all, delete-orphan",
    )


class AssignmentSetClass(Base):
    """作业套题与班级多对多发布关联表。"""

    __tablename__ = "assignment_set_classes"
    __table_args__ = (
        UniqueConstraint("set_id", "class_id", name="uq_assignment_set_classes_pair"),
        Index("idx_assignment_set_classes_class_id", "class_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignment_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    class_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("classes.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    assignment_set: Mapped[AssignmentSet] = relationship(
        "AssignmentSet",
        back_populates="class_links",
    )
    course_class: Mapped[CourseClass] = relationship(
        "CourseClass",
        back_populates="set_links",
    )


class AssignmentSetItem(Base):
    """套题内题目明细与百分比权重表（绑定独立的快照题目副本）。"""

    __tablename__ = "assignment_set_items"
    __table_args__ = (
        UniqueConstraint("assignment_id", name="uq_assignment_set_items_assignment_id"),
        CheckConstraint(
            "weight_percent > 0 AND weight_percent <= 100",
            name="ck_assignment_set_items_weight_percent",
        ),
        CheckConstraint("sort_order >= 0", name="ck_assignment_set_items_sort_order"),
        Index("idx_assignment_set_items_set_id", "set_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignment_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignments.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_problem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignments.id", ondelete="SET NULL"),
        nullable=True,
    )
    weight_percent: Mapped[float] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    assignment_set: Mapped[AssignmentSet] = relationship(
        "AssignmentSet",
        back_populates="items",
    )
    assignment: Mapped[Assignment] = relationship(
        "Assignment",
        foreign_keys=[assignment_id],
    )
    source_problem: Mapped[Assignment | None] = relationship(
        "Assignment",
        foreign_keys=[source_problem_id],
    )


class SetSubmission(Base):
    """学生整套作业提交、加权总分快照与教师整套终审表。"""

    __tablename__ = "set_submissions"
    __table_args__ = (
        UniqueConstraint("set_id", "student_id", name="uq_set_submissions_set_student"),
        CheckConstraint(
            "status IN ('in_progress', 'pending_teacher', 'correct', 'returned')",
            name="ck_set_submissions_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_set_submissions_attempt_count"),
        Index("idx_set_submissions_status", "set_id", "status", "submitted_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assignment_sets.id", ondelete="CASCADE"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="in_progress",
        server_default=text("'in_progress'"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    ai_weighted_score: Mapped[float | None] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=True,
    )
    final_weighted_score: Mapped[float | None] = mapped_column(
        Numeric(5, 2, asdecimal=False),
        nullable=True,
    )
    item_snapshots: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    teacher_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    teacher_comment: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default=text("''"),
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True),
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

    assignment_set: Mapped[AssignmentSet] = relationship(
        "AssignmentSet",
        back_populates="set_submissions",
    )
    student: Mapped[User] = relationship("User", foreign_keys=[student_id])
    teacher: Mapped[User | None] = relationship("User", foreign_keys=[teacher_id])
