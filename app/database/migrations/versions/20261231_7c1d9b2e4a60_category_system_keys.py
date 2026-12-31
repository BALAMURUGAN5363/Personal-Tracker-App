"""category system keys

Revision ID: 7c1d9b2e4a60
Revises: fa5532201082
Create Date: 2026-12-31 12:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c1d9b2e4a60"
down_revision: str | Sequence[str] | None = "fa5532201082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied, not imported: a migration must keep doing what it did when it was written.
KEYS = [
    ("income", "Salary", "salary"),
    ("income", "Bonus", "bonus"),
    ("refund", "Purchase Refund", "refund"),
    ("refund", "Reimbursement", "reimbursement"),
    ("transfer", "Allowance", "allowance_transfer"),
    ("transfer", "Account Transfer", "account_transfer"),
    ("transfer", "Envelope Transfer", "envelope_transfer"),
    ("transfer", "Cash Withdrawal", "cash_withdrawal"),
    ("transfer", "Credit Card Bill", "card_bill"),
]


def upgrade() -> None:
    op.add_column("finance_categories", sa.Column("system_key", sa.String(40), nullable=True))
    op.create_index(
        "ix_finance_categories_system_key", "finance_categories", ["system_key"], unique=True
    )
    statement = sa.text(
        "UPDATE finance_categories SET system_key = :key "
        "WHERE category_type = :type AND name = :name AND is_system = 1"
    )
    for category_type, name, key in KEYS:
        op.get_bind().execute(statement, {"key": key, "type": category_type, "name": name})


def downgrade() -> None:
    op.drop_index("ix_finance_categories_system_key", table_name="finance_categories")
    op.drop_column("finance_categories", "system_key")
