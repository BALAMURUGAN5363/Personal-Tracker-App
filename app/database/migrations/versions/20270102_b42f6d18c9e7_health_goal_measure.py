"""health goal measure

Revision ID: b42f6d18c9e7
Revises: 3e8a5c70b1d4
Create Date: 2027-01-02 04:40:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b42f6d18c9e7"
down_revision: str | Sequence[str] | None = "3e8a5c70b1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain SQL, because SQLite can only add a CHECK together with its column.
    op.execute(
        "ALTER TABLE health_goals ADD COLUMN measure VARCHAR(32) NOT NULL DEFAULT 'average' "
        "CONSTRAINT ck_health_goals_measure CHECK (measure IN ('average', 'total'))"
    )


def downgrade() -> None:
    op.drop_column("health_goals", "measure")
