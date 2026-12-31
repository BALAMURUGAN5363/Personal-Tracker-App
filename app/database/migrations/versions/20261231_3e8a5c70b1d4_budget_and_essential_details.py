"""budget categories and essential start dates

Revision ID: 3e8a5c70b1d4
Revises: 7c1d9b2e4a60
Create Date: 2026-12-31 13:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3e8a5c70b1d4"
down_revision: str | Sequence[str] | None = "7c1d9b2e4a60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("allocation_rules", sa.Column("category_ids", sa.JSON(), nullable=True))
    op.add_column("monthly_budgets", sa.Column("category_ids", sa.JSON(), nullable=True))
    op.add_column("essential_needs", sa.Column("start_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("essential_needs", "start_date")
    op.drop_column("monthly_budgets", "category_ids")
    op.drop_column("allocation_rules", "category_ids")
