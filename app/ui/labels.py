"""Wording for stored values."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from app.core.constants import (
    BudgetBucket,
    BudgetStatus,
    DueState,
    FinancialGoalType,
    Frequency,
    GoalStatus,
    Justification,
    Necessity,
    PaymentMethod,
    Priority,
    TransactionType,
    WasteRule,
)
from app.schemas.finance import TransactionRead

NECESSITY = {
    Necessity.ESSENTIAL: "Essential",
    Necessity.NON_ESSENTIAL: "Non-essential",
    Necessity.UNCLASSIFIED: "Unclassified",
}
JUSTIFICATION = {
    Justification.JUSTIFIED: "Justified",
    Justification.UNWANTED: "Unwanted",
    Justification.NEEDS_REVIEW: "Needs review",
}
PAYMENT_METHOD = {
    PaymentMethod.UPI: "UPI",
    PaymentMethod.DEBIT_CARD: "Debit card",
    PaymentMethod.CREDIT_CARD: "Credit card",
    PaymentMethod.NET_BANKING: "Net banking",
    PaymentMethod.AUTO_DEBIT: "Auto debit",
    PaymentMethod.CASH: "Cash",
    PaymentMethod.OTHER: "Other",
}
TRANSACTION_TYPE = {
    TransactionType.INCOME: "Income",
    TransactionType.EXPENSE: "Expense",
    TransactionType.CREDIT_CARD_SPEND: "Card purchase",
    TransactionType.TRANSFER: "Transfer",
    TransactionType.CARD_SETTLEMENT: "Card bill payment",
    TransactionType.REFUND: "Refund or other credit",
}
PRIORITY = {
    Priority.P1_CRITICAL: "P1 Critical",
    Priority.P2_REQUIRED: "P2 Required",
    Priority.P3_ADJUSTABLE: "P3 Adjustable",
    Priority.P4_OPTIONAL: "P4 Optional",
}
FREQUENCY = {
    Frequency.MONTHLY: "Monthly",
    Frequency.QUARTERLY: "Every 3 months",
    Frequency.HALF_YEARLY: "Every 6 months",
    Frequency.YEARLY: "Yearly",
    Frequency.WEEKLY: "Weekly",
    Frequency.DAILY: "Daily",
    Frequency.ONCE: "Once",
}
DUE_STATE = {
    DueState.PAID: "Paid",
    DueState.PARTLY_PAID: "Partly paid",
    DueState.DUE: "Unpaid",
    DueState.OVERDUE: "Overdue",
    DueState.SKIPPED: "Skipped",
    DueState.NOT_DUE: "Not due",
}
BUDGET_STATUS = {
    BudgetStatus.COMFORTABLE: "Comfortable",
    BudgetStatus.APPROACHING: "Approaching",
    BudgetStatus.NEAR_LIMIT: "Near limit",
    BudgetStatus.OVERSPENT: "Overspent",
}
BUCKET = {
    BudgetBucket.NEEDS: "Family envelope",
    BudgetBucket.WANTS: "Personal envelope",
    BudgetBucket.SAVINGS: "Money saved",
}
WASTE_RULE = {
    WasteRule.UNUSED_RECURRING: "Unused repeat",
    WasteRule.REPEATED_SMALL: "Small spends",
    WasteRule.BUDGET_OVERSHOOT: "Over budget",
    WasteRule.IMPULSE_TAG: "Impulse",
    WasteRule.DUPLICATE: "Duplicate",
    WasteRule.SPENDING_SPIKE: "Spike",
    WasteRule.CONVENIENCE_FEE: "Fee",
}
GOAL_TYPE = {
    FinancialGoalType.SAVINGS: "Savings goal",
    FinancialGoalType.PURCHASE: "Planned purchase",
    FinancialGoalType.INSTALLMENT: "Installment plan",
}
GOAL_STATUS = {
    GoalStatus.ACTIVE: "Active",
    GoalStatus.PAUSED: "Paused",
    GoalStatus.COMPLETED: "Completed",
    GoalStatus.CANCELLED: "Cancelled",
}
# The style sheets colour these; the words always say the same thing.
DUE_TONE = {
    DueState.PAID: "good",
    DueState.PARTLY_PAID: "info",
    DueState.OVERDUE: "bad",
    DueState.DUE: "warn",
}
BUDGET_TONE = {
    BudgetStatus.COMFORTABLE: "good",
    BudgetStatus.APPROACHING: "info",
    BudgetStatus.NEAR_LIMIT: "warn",
    BudgetStatus.OVERSPENT: "bad",
}


def options[E: StrEnum](labels: dict[E, str]) -> list[tuple[str, E]]:
    return [(label, value) for value, label in labels.items()]


def format_date(day: date) -> str:
    return f"{day.day:02d} {day:%b %Y}"


def format_month(day: date) -> str:
    return f"{day:%B %Y}"


def format_bp(percent_bp: int) -> str:
    """Basis points as a percentage: 5000 is ``50%`` and 1250 is ``12.5%``."""
    whole, part = divmod(percent_bp, 100)
    return f"{whole}.{part:02d}".rstrip("0").rstrip(".") + "%"


def place(row: TransactionRead) -> str:
    """Where the money was, such as ``ICICI Bank · Savings → SBI Bank``."""

    def part(account: str, envelope: str | None) -> str:
        return f"{account} · {envelope}" if envelope else account

    text = part(row.account_name, row.envelope_name)
    if row.to_account_name:
        text += f" → {part(row.to_account_name, row.to_envelope_name)}"
    return text


def classification(row: TransactionRead) -> str:
    if not row.is_spending:
        return ""
    return f"{NECESSITY[row.necessity]} · {JUSTIFICATION[row.justification]}"
