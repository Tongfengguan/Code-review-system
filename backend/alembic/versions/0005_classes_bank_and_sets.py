"""Add classes, private problem bank fields, assignment sets, and set submissions.

Revision ID: 0005_classes_bank_and_sets
Revises: 0004_add_user_phone
Create Date: 2026-12-28 18:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_classes_bank_and_sets"
down_revision: str | None = "0004_add_user_phone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. assignments 扩展用途隔离、题库编辑状态与溯源字段
    op.add_column(
        "assignments",
        sa.Column(
            "scope",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'public'"),
        ),
    )
    op.add_column(
        "assignments",
        sa.Column(
            "bank_status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'ready'"),
        ),
    )
    op.add_column(
        "assignments",
        sa.Column(
            "source_problem_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignments.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_assignments_scope",
        "assignments",
        "scope IN ('bank', 'set_item', 'public', 'standalone')",
    )
    op.create_check_constraint(
        "ck_assignments_bank_status",
        "assignments",
        "bank_status IN ('draft', 'ready')",
    )
    op.create_index("idx_assignments_scope_teacher", "assignments", ["scope", "teacher_id"])

    # 2. submissions.status 约束补充 ai_passed（套题单题 AI 达标暂存态）
    op.drop_constraint("ck_submissions_status", "submissions", type_="check")
    op.create_check_constraint(
        "ck_submissions_status",
        "submissions",
        "status IN ('ai_reviewing', 'ai_rejected', 'ai_passed', 'pending_teacher', "
        "'superseded', 'correct', 'returned', 'failed')",
    )

    # 3. classes 班级表
    op.create_table(
        "classes",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "teacher_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("class_code", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("class_code", name="uq_classes_class_code"),
    )
    op.create_index("idx_classes_teacher_id", "classes", ["teacher_id"])

    # 4. class_students 班级-学生多对多成员表
    op.create_table(
        "class_students",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "class_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "joined_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("class_id", "student_id", name="uq_class_students_pair"),
    )
    op.create_index("idx_class_students_student_id", "class_students", ["student_id"])

    # 5. assignment_sets 作业套题表
    op.create_table(
        "assignment_sets",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "teacher_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("description_md", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("deadline", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "is_published",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("idx_assignment_sets_teacher_id", "assignment_sets", ["teacher_id"])

    # 6. assignment_set_classes 套题-班级多对多发布关联表
    op.create_table(
        "assignment_set_classes",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "set_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignment_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "class_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("classes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assigned_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("set_id", "class_id", name="uq_assignment_set_classes_pair"),
    )
    op.create_index("idx_assignment_set_classes_class_id", "assignment_set_classes", ["class_id"])

    # 7. assignment_set_items 套题题目明细与百分比权重表
    op.create_table(
        "assignment_set_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "set_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignment_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assignment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_problem_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("weight_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.UniqueConstraint("assignment_id", name="uq_assignment_set_items_assignment_id"),
        sa.CheckConstraint(
            "weight_percent > 0 AND weight_percent <= 100",
            name="ck_assignment_set_items_weight_percent",
        ),
        sa.CheckConstraint("sort_order >= 0", name="ck_assignment_set_items_sort_order"),
    )
    op.create_index("idx_assignment_set_items_set_id", "assignment_set_items", ["set_id"])

    # 8. set_submissions 学生整组作业提交与教师终审表
    op.create_table(
        "set_submissions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "set_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assignment_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'in_progress'"),
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ai_weighted_score", sa.Numeric(5, 2), nullable=True),
        sa.Column("final_weighted_score", sa.Numeric(5, 2), nullable=True),
        sa.Column(
            "item_snapshots",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "teacher_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("teacher_comment", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("submitted_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("reviewed_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("set_id", "student_id", name="uq_set_submissions_set_student"),
        sa.CheckConstraint(
            "status IN ('in_progress', 'pending_teacher', 'correct', 'returned')",
            name="ck_set_submissions_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_set_submissions_attempt_count"),
    )
    op.create_index(
        "idx_set_submissions_status",
        "set_submissions",
        ["set_id", "status", "submitted_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_set_submissions_status", table_name="set_submissions")
    op.drop_table("set_submissions")

    op.drop_index("idx_assignment_set_items_set_id", table_name="assignment_set_items")
    op.drop_table("assignment_set_items")

    op.drop_index("idx_assignment_set_classes_class_id", table_name="assignment_set_classes")
    op.drop_table("assignment_set_classes")

    op.drop_index("idx_assignment_sets_teacher_id", table_name="assignment_sets")
    op.drop_table("assignment_sets")

    op.drop_index("idx_class_students_student_id", table_name="class_students")
    op.drop_table("class_students")

    op.drop_index("idx_classes_teacher_id", table_name="classes")
    op.drop_table("classes")

    op.drop_constraint("ck_submissions_status", "submissions", type_="check")
    op.execute("UPDATE submissions SET status = 'superseded' WHERE status = 'ai_passed'")
    op.create_check_constraint(
        "ck_submissions_status",
        "submissions",
        "status IN ('ai_reviewing', 'ai_rejected', 'pending_teacher', "
        "'superseded', 'correct', 'returned', 'failed')",
    )

    op.drop_index("idx_assignments_scope_teacher", table_name="assignments")
    op.execute("DELETE FROM assignments WHERE scope IN ('set_item', 'bank')")
    op.drop_constraint("ck_assignments_bank_status", "assignments", type_="check")
    op.drop_constraint("ck_assignments_scope", "assignments", type_="check")
    op.drop_column("assignments", "source_problem_id")
    op.drop_column("assignments", "bank_status")
    op.drop_column("assignments", "scope")
