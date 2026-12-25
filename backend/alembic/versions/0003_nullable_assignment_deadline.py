"""Allow assignments.deadline to be NULL for open practice problems.

Revision ID: 0003_nullable_assignment_deadline
Revises: 0002_add_std_and_solution_posts
Create Date: 2026-12-26 01:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_nullable_deadline"
down_revision: str | None = "0002_add_std_and_solution_posts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "assignments",
        "deadline",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=True,
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE assignments SET deadline = now() + interval '30 days' WHERE deadline IS NULL"
        )
    )
    op.alter_column(
        "assignments",
        "deadline",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=False,
    )
