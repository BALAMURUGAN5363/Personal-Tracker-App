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

## How money is counted

- **Income** is earned money only. Refunds, reimbursements and allowances are listed separately.
- **Expenditure** includes credit card purchases on the day they are made. Paying the card
  bill is a transfer, so it is not counted again. Refunds are not deducted.
- **Transfers** between accounts or envelopes never change income or expenditure.
- **Savings** is income less expenditure.
- **Available balance** is the 3-account total plus cash, less what is owed on the card.
- Every month opens with the previous month's closing balance. Enter the first one with
  **Set opening balances** at the bottom of the finance dashboard.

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
