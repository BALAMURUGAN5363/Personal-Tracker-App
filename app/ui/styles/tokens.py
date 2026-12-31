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
    # Needs, wants and savings side by side, checked in the same way.
    needs: str
    wants: str
    savings: str
    # Text tones, always next to words that say the same.
    good: str
    info: str
    warn: str
    bad: str

    @property
    def tones(self) -> dict[str, str]:
        return {"good": self.good, "info": self.info, "warn": self.warn, "bad": self.bad}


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
    needs="#338ced",
    wants="#e76624",
    savings="#199e70",
    good="#6fd3a0",
    info="#7ab8f5",
    warn="#f0bd5a",
    bad="#ff8a8a",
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
    needs="#257de0",
    wants="#f47230",
    savings="#1baf7a",
    good="#0b6b41",
    info="#1a5fae",
    warn="#855400",
    bad="#b3261e",
)
