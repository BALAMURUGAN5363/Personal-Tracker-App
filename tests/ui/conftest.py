from __future__ import annotations

import sys
from collections.abc import Iterator
from types import TracebackType

import pytest


@pytest.fixture(autouse=True)
def no_hidden_errors(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail a test when a click, a redraw or a timer raised.

    Qt calls Python from C++, which cannot pass an exception on. It is only printed, so the
    test would pass.
    """
    errors: list[BaseException] = []

    def remember(
        _kind: type[BaseException], error: BaseException, _trace: TracebackType | None
    ) -> None:
        errors.append(error)

    monkeypatch.setattr(sys, "excepthook", remember)
    yield
    if errors:
        raise errors[0]
