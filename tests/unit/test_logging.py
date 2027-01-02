from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.core.logging_config import configure_logging


@pytest.fixture(autouse=True)
def restore_handlers() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in set(root.handlers) - set(handlers):
        handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def _ours() -> list[logging.Handler]:
    return [
        handler
        for handler in logging.getLogger().handlers
        if (handler.get_name() or "").startswith("personalpulse-")
    ]


def test_messages_reach_the_file_once(tmp_path: Path) -> None:
    configure_logging(tmp_path / "first")
    path = configure_logging(tmp_path / "logs")  # As when switching to demo mode.
    logging.getLogger("app.test").warning("Paid ₹ 5")
    assert path.read_text(encoding="utf-8").count("WARNING  app.test: Paid ₹ 5") == 1
    assert len(_ours()) == 2


def test_works_without_a_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stderr", None)  # As in the packaged program.
    path = configure_logging(tmp_path)
    logging.getLogger("app.test").error("Still written")
    assert "Still written" in path.read_text(encoding="utf-8")
    assert len(_ours()) == 1
