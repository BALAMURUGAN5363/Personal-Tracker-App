"""Rules about the code itself, so that later changes cannot quietly break them."""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator
from pathlib import Path

import pytest

import app
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices

APP = Path(app.__file__).parent
DATABASE = {"sqlalchemy", "sqlite3", "alembic", "app.database", "app.models", "app.repositories"}
SCREEN = {"PySide6", "app.ui", "app.workers"}
# What each layer must not know about: UI -> services -> repositories -> models.
FORBIDDEN = {
    "ui": DATABASE,
    "workers": DATABASE | {"app.ui"},
    "services": SCREEN,
    "repositories": SCREEN | {"app.services"},
    "models": SCREEN | {"app.services", "app.repositories", "app.schemas"},
    "schemas": SCREEN | {"app.services", "app.repositories", "app.database", "sqlalchemy"},
    "core": SCREEN | DATABASE | {"app.services", "app.schemas"},
}
MONEY_MODULES = [
    *sorted((APP / "services" / "finance").glob("*.py")),
    APP / "core" / "money_utils.py",
    APP / "models" / "finance.py",
    APP / "repositories" / "finance_repository.py",
    APP / "repositories" / "budget_repository.py",
    APP / "repositories" / "commitment_repository.py",
    APP / "schemas" / "finance.py",
    APP / "schemas" / "planning.py",
    APP / "schemas" / "comparison.py",
]


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), str(path))


def _imports(path: Path) -> Iterator[str]:
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"Relative import in {path}"
            assert node.module is not None
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names)


@pytest.mark.parametrize("layer", FORBIDDEN)
def test_layers_only_use_the_ones_below(layer: str) -> None:
    files = list((APP / layer).rglob("*.py"))
    assert files
    wrong = [
        f"{path.relative_to(APP)} imports {name}"
        for path in files
        for name in _imports(path)
        for banned in FORBIDDEN[layer]
        if name == banned or name.startswith(f"{banned}.")
    ]
    assert wrong == []


@pytest.mark.parametrize("path", MONEY_MODULES, ids=lambda path: path.stem)
def test_money_is_never_a_float(path: Path) -> None:
    wrong = []
    for node in ast.walk(_tree(path)):
        is_float = (isinstance(node, ast.Name) and node.id == "float") or (
            isinstance(node, ast.Constant) and isinstance(node.value, float)
        )
        # Two ints divided with "/" give a float. money_utils divides Decimals, and its own
        # tests check that.
        divides = isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
        if is_float or (divides and path.stem != "money_utils"):
            wrong.append(f"line {node.lineno}")
    assert wrong == []


def test_every_delete_asks_for_confirmation() -> None:
    found = []
    for services in (FinanceServices, HealthServices, SystemServices):
        for field, service in inspect.get_annotations(services, eval_str=True).items():
            for name, method in inspect.getmembers(service, inspect.isfunction):
                if name.startswith(("delete", "restore")) or name == "remove_contribution":
                    found.append(f"{field}.{name}")
                    confirmed = inspect.signature(method).parameters["confirmed"]
                    assert confirmed.default is False, f"{field}.{name}"
    assert len(found) >= 11


def test_no_error_is_swallowed_without_a_word() -> None:
    """``except Exception`` has to log what happened, pass it on, or hand it to a caller."""
    wrong = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(_tree(path)):
            if not isinstance(node, ast.ExceptHandler):
                continue
            assert node.type is not None, f"Bare except in {path}"
            if isinstance(node.type, ast.Name) and node.type.id == "Exception":
                body = ast.unparse(ast.Module(node.body, []))
                if not any(
                    word in body for word in ("logger.", "raise", "_startup_failed", "format_exc")
                ):
                    wrong.append(f"{path.relative_to(APP)}:{node.lineno}")
    assert wrong == []


def test_pandas_is_left_out_of_the_build_only_while_unused() -> None:
    users = [p for p in APP.rglob("*.py") if any(n.split(".")[0] == "pandas" for n in _imports(p))]
    assert users == []
