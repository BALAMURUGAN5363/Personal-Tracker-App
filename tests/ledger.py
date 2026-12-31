"""Short ways to put entries in a test database. All amounts are invented."""

from __future__ import annotations

from datetime import date

from app.core.constants import CategoryType, SystemCategory
from app.core.date_utils import DateRange
from app.schemas.finance import AccountRead, BalanceSheet, OpeningBalance, TransactionRead
from app.services.finance import FinanceServices

MARCH = DateRange(date(2026, 3, 1), date(2026, 3, 31))
APRIL = DateRange(date(2026, 4, 1), date(2026, 4, 30))


class Ledger:
    def __init__(self, services: FinanceServices) -> None:
        self.services = services
        accounts = {account.name: account for account in services.transactions.accounts()}
        self.icici, self.sbi = accounts["ICICI Bank"].id, accounts["SBI Bank"].id
        self.canara, self.card = accounts["Canara Bank"].id, accounts["Credit Card"].id
        self.cash = accounts["Cash"].id
        self.family, self.personal, self.savings = (e.id for e in accounts["ICICI Bank"].envelopes)

    def category(self, name: str, kind: CategoryType = CategoryType.EXPENSE) -> int:
        return next(
            c.id
            for c in self.services.transactions.categories()
            if c.name == name and c.category_type is kind
        )

    def system(self, key: SystemCategory) -> int:
        return next(c.id for c in self.services.transactions.categories() if c.system_key == key)

    def receive(
        self,
        amount: int,
        key: SystemCategory = SystemCategory.SALARY,
        *,
        on: date = date(2026, 3, 1),
        account: int | None = None,
        **extra: object,
    ) -> TransactionRead:
        return self.services.income.record(
            category_id=self.system(key),
            account_id=account or self.icici,
            amount_minor=amount,
            received_on=on,
            **extra,
        )

    def spend(
        self,
        amount: int,
        *,
        on: date = date(2026, 3, 10),
        account: int | None = None,
        title: str = "Test spend",
        **extra: object,
    ) -> TransactionRead:
        return self.services.expenses.record(
            account_id=account or self.icici,
            amount_minor=amount,
            spent_on=on,
            title=title,
            **extra,
        )

    def move(
        self,
        amount: int,
        source: int,
        target: int,
        *,
        on: date = date(2026, 3, 15),
        **extra: object,
    ) -> TransactionRead:
        return self.services.cashflow.transfer(
            from_account_id=source,
            to_account_id=target,
            amount_minor=amount,
            moved_on=on,
            **extra,
        )

    def open_with(
        self, amount: int, account: int, envelope: int | None = None, *, on: date = MARCH.start
    ) -> None:
        self.services.transactions.set_opening_balances(
            [OpeningBalance(account_id=account, envelope_id=envelope, amount_minor=amount)], on
        )

    def account(self, name: str) -> AccountRead:
        return next(a for a in self.services.transactions.accounts() if a.name == name)


def closing(sheet: BalanceSheet) -> dict[str, int]:
    return {account.name: account.closing_minor for account in sheet.accounts}
