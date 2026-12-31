"""Wording for stored values."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from app.core.constants import Justification, Necessity, PaymentMethod, TransactionType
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


def options[E: StrEnum](labels: dict[E, str]) -> list[tuple[str, E]]:
    return [(label, value) for value, label in labels.items()]


def format_date(day: date) -> str:
    return f"{day.day:02d} {day:%b %Y}"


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
