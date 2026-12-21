"""Initial 5 core tables, 3 partial unique indexes, and GIN index.

Revision ID: 0001_initial_5_tables
Revises: None
Create Date: 2026-12-20 04:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_5_tables"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. 表 4-1: users
    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=False),
        sa.Column("student_no", sa.String(length=32), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('student', 'teacher')", name="ck_users_role"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username", name="uq_users_username"),
    )

    # 2. 表 4-2: assignments
    op.create_table(
        "assignments",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("teacher_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("description_md", sa.Text(), nullable=False),
        sa.Column(
            "language",
            sa.String(length=16),
            server_default=sa.text("'python'"),
            nullable=False,
        ),
        sa.Column("starter_code", sa.Text(), nullable=False),
        sa.Column(
            "entry_signature",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "rubric_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "test_cases_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "ai_pass_threshold",
            sa.Numeric(precision=5, scale=2, asdecimal=False),
            server_default=sa.text("60.00"),
            nullable=False,
        ),
        sa.Column(
            "max_score",
            sa.Numeric(precision=5, scale=2, asdecimal=False),
            server_default=sa.text("100.00"),
            nullable=False,
        ),
        sa.Column(
            "policy_level",
            sa.String(length=24),
            server_default=sa.text("'strict_socratic'"),
            nullable=False,
        ),
        sa.Column("deadline", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "is_published",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "language IN ('python', 'c', 'cpp')",
            name="ck_assignments_language",
        ),
        sa.CheckConstraint(
            "policy_level IN ('strict_socratic', 'guided_hint')",
            name="ck_assignments_policy_level",
        ),
        sa.ForeignKeyConstraint(["teacher_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

    # 3. 表 4-3: submissions
    op.create_table(
        "submissions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("assignment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column(
            "filename",
            sa.String(length=64),
            server_default=sa.text("'solution.py'"),
            nullable=False,
        ),
        sa.Column("source_code", sa.Text(), nullable=False),
        sa.Column("code_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'ai_reviewing'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("version_no >= 1", name="ck_submissions_version_no"),
        sa.CheckConstraint(
            "status IN ('ai_reviewing', 'ai_rejected', 'pending_teacher', "
            "'superseded', 'correct', 'returned', 'failed')",
            name="ck_submissions_status",
        ),
        sa.ForeignKeyConstraint(["assignment_id"], ["assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["student_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_sub_asg_stu_ver",
        "submissions",
        ["assignment_id", "student_id", "version_no"],
        unique=True,
    )
    op.create_index(
        "idx_sub_teacher_queue",
        "submissions",
        ["assignment_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_sub_one_correct_per_stu",
        "submissions",
        ["assignment_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("status = 'correct'"),
    )
    op.create_index(
        "uq_sub_one_pending_per_stu",
        "submissions",
        ["assignment_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending_teacher'"),
    )
    op.create_index(
        "uq_sub_one_reviewing_per_stu",
        "submissions",
        ["assignment_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ai_reviewing'"),
    )

    # 4. 表 4-4: review_reports
    op.create_table(
        "review_reports",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("submission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column(
            "ai_score",
            sa.Numeric(precision=5, scale=2, asdecimal=False),
            nullable=False,
        ),
        sa.Column("passed_ai_gate", sa.Boolean(), nullable=False),
        sa.Column(
            "test_pass_rate",
            sa.Numeric(precision=4, scale=3, asdecimal=False),
            server_default=sa.text("0.000"),
            nullable=False,
        ),
        sa.Column(
            "public_passed_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "public_total_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "hidden_passed_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "hidden_total_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "rubric_scores",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "annotations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "tool_evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "guardrail_audit",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("summary_markdown", sa.Text(), nullable=False),
        sa.Column(
            "short_circuited",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "signature_gated",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "is_degraded",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "total_tokens",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "latency_ms",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", name="uq_review_reports_submission_id"),
    )
    op.create_index(
        "idx_review_reports_annotations_gin",
        "review_reports",
        ["annotations"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"annotations": "jsonb_path_ops"},
    )

    # 5. 表 4-5: teacher_reviews
    op.create_table(
        "teacher_reviews",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("submission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("teacher_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column(
            "final_score",
            sa.Numeric(precision=5, scale=2, asdecimal=False),
            nullable=True,
        ),
        sa.Column(
            "teacher_comment",
            sa.Text(),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column(
            "reviewed_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('correct', 'returned')",
            name="ck_teacher_reviews_decision",
        ),
        sa.CheckConstraint(
            "(decision = 'correct' AND final_score IS NOT NULL "
            "AND final_score >= 0 AND final_score <= 100) "
            "OR (decision = 'returned' AND (final_score IS NULL "
            "OR (final_score >= 0 AND final_score <= 100)))",
            name="ck_teacher_reviews_final_score",
        ),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["teacher_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("submission_id", name="uq_teacher_reviews_submission_id"),
    )


def downgrade() -> None:
    op.drop_table("teacher_reviews")
    op.drop_index("idx_review_reports_annotations_gin", table_name="review_reports")
    op.drop_table("review_reports")
    op.drop_index("uq_sub_one_reviewing_per_stu", table_name="submissions")
    op.drop_index("uq_sub_one_pending_per_stu", table_name="submissions")
    op.drop_index("uq_sub_one_correct_per_stu", table_name="submissions")
    op.drop_index("idx_sub_teacher_queue", table_name="submissions")
    op.drop_index("uq_sub_asg_stu_ver", table_name="submissions")
    op.drop_table("submissions")
    op.drop_table("assignments")
    op.drop_table("users")
