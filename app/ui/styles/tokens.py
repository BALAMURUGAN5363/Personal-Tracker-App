"""Colours used outside the style sheets. Keep in step with ``dark.qss`` and ``light.qss``."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Tokens:
    window: str
    surface: str
    border: str
    text: str
    text_muted: str
    accent: str
    selection: str
    # The chart pair was checked for colour-blind separation on each surface.
    income: str
    spending: str


DARK = Tokens(
    window="#14171c",
    surface="#1e232b",
    border="#2d343f",
    text="#e8ebf0",
    text_muted="#a3adba",
    accent="#3fb8a9",
    selection="#17393a",
    income="#338ced",
    spending="#e76624",
)

LIGHT = Tokens(
    window="#f5f7f9",
    surface="#ffffff",
    border="#dce1e7",
    text="#1b2027",
    text_muted="#56616f",
    accent="#0f7f73",
    selection="#dcf1ee",
    income="#257de0",
    spending="#f47230",
)
