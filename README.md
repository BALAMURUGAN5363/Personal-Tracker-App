# PersonalPulse

Offline-first desktop app for tracking personal finance and health.
Built with Python 3.12, PySide6, SQLAlchemy 2.0 and SQLite.

## Setup (Windows)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Run

```powershell
python -m app.main                      # your data
python -m app.main --demo               # separate demo database
python -m app.main --data-dir C:\temp\pp  # any other folder
```

The first launch creates and seeds the database. Data lives in
`%LOCALAPPDATA%\PersonalPulse\`, never in this repository. The environment variables
`PERSONALPULSE_DATA_DIR` and `PERSONALPULSE_DEMO=1` do the same as the two flags.

## Finance shortcuts

| Keys | Action |
|---|---|
| Ctrl+E, Ctrl+I, Ctrl+T | Add an expense, income or transfer |
| Ctrl+F | Search transactions |
| Ctrl+Z | Undo the last change made since launch |
| Ctrl+S, Ctrl+Shift+S | In a dialog: save, or save and add another |
| Esc | Close a dialog without saving |

## Health shortcuts

| Keys | Action |
|---|---|
| Ctrl+H | Log today, or carry on with what is already logged |
| Ctrl+S | In a dialog: save |
| Esc | Close a dialog without saving |

## How money is counted

- **Income** is earned money only. Refunds, reimbursements and allowances are listed separately.
- **Expenditure** includes credit card purchases on the day they are made. Paying the card
  bill is a transfer, so it is not counted again. Refunds are not deducted.
- **Transfers** between accounts or envelopes never change income or expenditure.
- **Savings** is income less expenditure.
- **Available balance** is the 3-account total plus cash, less what is owed on the card.
- Every month opens with the previous month's closing balance. Enter the first one with
  **Set opening balances** at the bottom of the finance dashboard.

## Planning

- **Essentials** holds the month's repeating commitments and planned essentials. Mark one
  paid by recording the payment or by matching one already in your transactions. The payment
  date decides which month it counts for. Unpaid items due within 5 days, and overdue ones,
  show in a strip at the top of Finance.
- **Essential coverage** is income divided by the active essentials that fall due that month.
- **Budget** divides income by the active profile, which must total 100%. Once a month is
  over, its split is stored and later profile changes cannot alter it. If income for a closed
  month changes, you can choose to divide the new amount by the same percentages.
- **50/30/20 analysis**: needs is what left the Family envelope, wants the Personal envelope,
  and savings is income less both. A card bill counts when it is paid from one of them, and
  card purchases are left out, so nothing is counted twice. This differs from **Savings** on
  the dashboard, which counts card purchases on the day they are made.
- **Waste** is confirmed when you mark an expense unwanted. Suspected waste comes from the
  rules below and never includes anything you marked justified or unwanted.
- **Goals** track savings, planned purchases and installment plans. An installment can be
  recorded as an expense at the same time; both then change together.

| Suspected waste | When |
|---|---|
| Unused repeat | A repeating, non-essential charge you have not marked justified |
| Small spends | 5 or more of up to ₹300 at one payee in a month |
| Over budget | The latest non-essential spending in an overspent share, up to the excess |
| Impulse | Tagged `impulse` |
| Duplicate | Same amount and payee within 3 days |
| Spike | A category over 1.5 times its 3-month average, and at least ₹500 above it |
| Fee | Convenience, platform, late and similar fees |

The limits are in `WasteLimits` in `app/services/finance/waste_service.py`.

## Overview

The first page shows this month's money beside today's health. Each figure comes from the page
that owns it, so the two always agree.

- **Pending payments** are unpaid essentials and commitments due by the end of the month, or
  within 5 days, and last month's if still unpaid.
- **Habits done** counts the active habits that reached their target for the current day, week
  or month.
- **Missing daily records** are the last 14 days without a health entry, not counting today.
- **Insights** come from fixed rules, as *Warning*, *Needs review*, *Positive progress* or
  *Information*. The limits are in `InsightLimits` in `app/services/insight_engine.py`.
- **Possible links** put a day's spending beside that day's health over the last 90 days. They
  do not show that one causes the other. Outside food means the **Dining Out** category.

## How periods are compared

Under Finance, **Compare** sets a month or quarter beside another one.

- **% change** is `(current - previous) / previous * 100`. It is `N/A` when the earlier amount is
  zero, and also when it is a deficit, where a percentage would point the wrong way.
- **Average of the 3 months before** leaves out months before your first entry.
- **Month-end spending** is an estimate: spending so far / days so far * days in the month. Early
  in a month it is very rough. Entries dated ahead are not counted yet.
- **Quarters** are calendar quarters, such as January to March.

## How health is counted

- **One entry per day**, with only what you logged. Blank fields are never treated as zero.
- **Averages** use only the days that have a value, and show `N/A` when there are none.
- **Sleep** belongs to the day you woke up. It is worked out from the two times, past
  midnight if need be, unless you type the hours yourself.
- **Missing days** are past days without an entry since your first one. Today is not missing
  until it is over, and does not break a streak before then.
- **Metrics** can be added, edited and hidden under Analytics. Hiding one keeps its values.
  Built-in metrics cannot be deleted. The steps target sets the "8,000+ steps" figure.
- **Habits** are ticked by the day. A weekly or monthly habit keeps its streak when it is done
  on enough days in each week (from Monday) or month.
- **Health goals** check a day's value, or the average or total of a week or month. Only
  periods with something logged, and that the goal covers in full, count as met or missed.
  Changing a target does not alter finished periods.
- **Possible links** compare two metrics over at least 7 days. They are exploratory and do not
  show that one causes the other.

## Test

```powershell
pytest
```

## Change the schema

Edit the models in `app/models/`, then:

```powershell
alembic revision --autogenerate -m "describe the change"
```

Pending migrations are applied each time the app starts.
