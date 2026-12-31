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
