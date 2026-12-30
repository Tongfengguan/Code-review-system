"""Add admin role and user token_valid_after column for JWT revocation.

Revision ID: 0006_admin_role_token_rev
Revises: 0005_classes_bank_and_sets
Create Date: 2026-12-30 09:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006_admin_role_token_rev"
down_revision: str | None = "0005_classes_bank_and_sets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('student', 'teacher', 'admin')",
    )
    op.add_column(
        "users",
        sa.Column(
            "token_valid_after",
            postgresql.TIMESTAMP(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "token_valid_after")
    op.execute("DELETE FROM users WHERE role = 'admin'")
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('student', 'teacher')",
    )
