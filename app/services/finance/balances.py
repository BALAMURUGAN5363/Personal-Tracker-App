"""Turns grouped transactions into account and envelope balances.

A balance on any day is the opening balance plus everything after the opening date, or
minus everything before it. Each period therefore opens with exactly what the previous
one closed with, and nothing has to be carried forward by hand.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from app.core.constants import INFLOW_TYPES, SPENDING_TYPES, AccountType, BudgetBucket
from app.core.date_utils import DateRange
from app.models import Account
from app.repositories.finance_repository import FinanceRepository, Flow
from app.schemas.finance import AccountBalance, BalanceSheet, EnvelopeBalance

UNASSIGNED_NAME = "Not in an envelope"
type Place = tuple[int, int | None]


@dataclass(slots=True)
class Movement:
    credit: int = 0
    debit: int = 0
    spend: int = 0

    @property
    def net(self) -> int:
        return self.credit - self.debit


class Movements:
    """Money in and out of each account and each of its envelopes."""

    def __init__(self, flows: Iterable[Flow]) -> None:
        self.by_place: defaultdict[Place, Movement] = defaultdict(Movement)
        self.by_account: defaultdict[int, Movement] = defaultdict(Movement)
        for flow in flows:
            self._add(flow)

    def _add(self, flow: Flow) -> None:
        amount = flow.amount_minor
        source = self.by_place[flow.account_id, flow.envelope_id]
        account = self.by_account[flow.account_id]
        if flow.transaction_type in INFLOW_TYPES:
            source.credit += amount
            account.credit += amount
            return
        source.debit += amount
        if flow.transaction_type in SPENDING_TYPES:
            account.debit += amount
            source.spend += amount
            account.spend += amount
            return
        assert flow.to_account_id is not None
        self.by_place[flow.to_account_id, flow.to_envelope_id].credit += amount
        if flow.to_account_id != flow.account_id:
            account.debit += amount
            self.by_account[flow.to_account_id].credit += amount


def balance_sheet(repo: FinanceRepository, period: DateRange) -> BalanceSheet:
    """Opening, movement and closing for every account over ``period``."""
    accounts = repo.accounts()
    before = Movements(repo.flows(end=period.start - timedelta(days=1)))
    within = Movements(repo.flows(start=period.start, end=period.end))
    # What had already happened when each opening balance was taken.
    anchors: dict[date | None, Movements] = {None: Movements(())}
    for account in accounts:
        day = account.opening_balance_date
        if day not in anchors:
            assert day is not None
            anchors[day] = Movements(repo.flows(end=day - timedelta(days=1)))

    balances = [
        _account_balance(account, before, within, anchors[account.opening_balance_date])
        for account in accounts
    ]
    total = sum(balance.closing_minor for balance in balances if balance.include_in_total)
    others = sum(
        balance.closing_minor
        for balance in balances
        if not balance.include_in_total
        and balance.account_type in (AccountType.CASH, AccountType.CREDIT_CARD)
    )
    return BalanceSheet(accounts=balances, total_minor=total, available_minor=total + others)


def _account_balance(
    account: Account, before: Movements, within: Movements, anchor: Movements
) -> AccountBalance:
    parts: list[EnvelopeBalance] = []
    places: list[tuple[int | None, str, BudgetBucket | None, int]] = [
        (e.id, e.name, e.bucket, e.opening_balance_minor) for e in account.envelopes
    ]
    places.append((None, UNASSIGNED_NAME, None, account.opening_balance_minor))
    for envelope_id, name, bucket, recorded in places:
        place = (account.id, envelope_id)
        opening = recorded + before.by_place[place].net - anchor.by_place[place].net
        moved = within.by_place[place]
        parts.append(
            EnvelopeBalance(
                envelope_id=envelope_id,
                name=name,
                bucket=bucket,
                opening_minor=opening,
                credit_minor=moved.credit,
                debit_minor=moved.debit,
                spend_minor=moved.spend,
                closing_minor=opening + moved.net,
            )
        )
    moved = within.by_account[account.id]
    return AccountBalance(
        account_id=account.id,
        name=account.name,
        account_type=account.account_type,
        include_in_total=account.include_in_total,
        opening_minor=sum(part.opening_minor for part in parts),
        credit_minor=moved.credit,
        debit_minor=moved.debit,
        spend_minor=moved.spend,
        closing_minor=sum(part.closing_minor for part in parts),
        envelopes=parts if account.envelopes else [],
    )
