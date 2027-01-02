# PersonalPulse

Offline-first desktop app for tracking personal finance and health.
Built with Python 3.12, PySide6, SQLAlchemy 2.0 and SQLite.

## Install

Run `PersonalPulse-<version>-setup.exe` on 64-bit Windows 10 (version 1809 or later) or 11. The
program goes to `C:\Program Files\PersonalPulse`, which needs an administrator. To make the
installer yourself, see [Build for Windows](#build-for-windows).

- Everything you record stays in `%LOCALAPPDATA%\PersonalPulse\`, separately for each Windows user.
- To update, close the app and run the newer installer. Your data is kept and brought up to date
  the next time the app starts.
- Uninstalling also keeps your data. Delete the folder above if you want it gone.
- The installer is not signed, so Windows may warn about an unknown publisher.

## Set up for development

Needs Python 3.12. On Windows:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

On Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`. Without a desktop, Qt
also needs `sudo apt-get install libegl1 libgl1 libxkbcommon0 libdbus-1-3`.

## Run from the source

```powershell
python -m app.main                      # your data
python -m app.main --demo               # separate demo database
python -m app.main --data-dir C:\temp\pp  # any other folder
```

The first launch creates and seeds the database. The source and the installed program use the same
data folder, `%LOCALAPPDATA%\PersonalPulse\`, and nothing is ever written to this repository. Use
`--demo` or `--data-dir` to try out changes. The environment variables `PERSONALPULSE_DATA_DIR`
and `PERSONALPULSE_DEMO=1` do the same as the two flags.

Demo mode can also be opened from **Settings**. Its database is separate and starts with made-up
data. The app always opens with your own data unless started with `--demo`.

If something goes wrong, the details are in `logs\personal_pulse.log` in the data folder.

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

## Reports

**Reports > Export** saves a finance or health report for any period as Excel, PDF or CSV.

- Before a report is saved, its rows are added up again and compared with the dashboard. If a
  total differs, nothing is saved and the history says why.
- **Include notes** and **Leave out ...** decide what is in the file. Leaving out sensitive
  fields covers payees, accounts, payment methods and balances, or weight, calories, mood and
  stress. It does not cover metrics you added yourself, or what you typed in a description.
- Months in the budget, 50/30/20 and comparison tables are whole months, even when the period
  covers part of one.
- An existing file is never replaced. Every attempt is listed under **Earlier reports**.

## Import

**Reports > Import** shows every row before anything is saved. A backup is made first, and the
new rows are saved all together or not at all. An import cannot be undone with Ctrl+Z; restore
the backup instead.

| What it holds | Layout |
|---|---|
| Monthly finance workbook | A sheet for each month, such as `Jan - 2026`, with Credit, Debit and Description for each account, and a credit card list |
| Health workbook | Sheets with a Date heading beside others such as Weight (kg), Steps and Water (L) |
| Other finance or health table | Any CSV or Excel table. You choose what each column holds |

- **Already saved** means the same date, type, amount, accounts and description. For health it
  means that the day has an entry, which is kept.
- **Problem** rows are left out. Save them as a CSV file with the reason beside each, correct
  them, and import that file.
- In the finance workbook, both sides of a transfer become one entry. A credit that nothing
  explains is saved as *Refund or other credit*, so it does not count as income. Colours, such
  as green for paid, and purchase or installment plans are not read.
- The totals written in the sheets are compared with the rows that were read.

## Backups

- One automatic backup is made each day that the app is open. The latest 7 days, 4 weeks and 12
  months that have one are kept, which you can change. Backups you make yourself are never
  deleted.
- Each one is a whole copy made by SQLite and checked before it gets its name.
- Restoring backs up the present data first and puts it back if anything fails. Older backups
  are brought up to date. The PIN stays as it is now.
- Backups and reports are **not encrypted**. They are in `backups` and `exports` beside the
  database.

## PIN lock

A PIN of 4 to 12 digits under **Settings** locks the window at each start and with Ctrl+L. Only a
salted scrypt hash is stored. After 5 wrong tries each further one has to wait, up to an hour.

The PIN does not encrypt the database, so it does not stop someone who can open your files. If
you forget it, `python -m app.main --reset-pin` removes it and keeps your data.

## Test

```powershell
pytest                     # everything
pytest tests/unit          # one part
pip install pytest-xdist   # optional
pytest -n 4                # four at a time
```

| Folder | What it covers |
|---|---|
| `tests/unit` | Money, dates and rules, the layers of the code, and the packaging script |
| `tests/database` | Upgrading every earlier schema, and databases that cannot be used |
| `tests/integration` | Services on a real SQLite file, reports, imports and backups |
| `tests/ui` | Every page, dialog and button, without showing a window |

Tests use a temporary folder and never your data. Any error inside a click or a redraw fails the
test that caused it.

## Build for Windows

On Windows, with the development setup above:

```powershell
python scripts/build_windows.py               # dist\PersonalPulse\PersonalPulse.exe
python scripts/build_windows.py --installer   # also dist\installer\PersonalPulse-<version>-setup.exe
```

The installer needs [Inno Setup 6](https://jrsoftware.org/isdl.php). The script

1. packs the app with PyInstaller, including the style sheets, the icon and the migrations,
2. checks that no file is missing and that no database, log or workbook got in,
3. runs the packaged program once in an empty folder: migrations, every page in both themes, every
   kind of report, and a backup,
4. runs `installer/personal_pulse.iss`.

The version comes from `__version__` in `app/__init__.py`. Raise it for each release, and never
change `AppId` in the installer script, because updates are recognised by it.

On GitHub, the **Windows build** workflow does all this for each pull request and for `main`, then
installs, updates and uninstalls the result with `scripts/check_installer.ps1`. The installer is
attached to the run for download.

## Change the schema

Edit the models in `app/models/`, then:

```powershell
alembic revision --autogenerate -m "describe the change"
```

Pending migrations are applied each time the app starts.
