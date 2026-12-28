"""The credits set (MKW_SHOW_CREDITS) in the tables of 1.8.0 and 1.9.0: off by default, and its one site turns the compare
of the cup played with the Special Cup into one of the cup with itself.

Usage: uv run pytest tests/recomp/test_patches_credits.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

RECOMP = Path(__file__).resolve().parents[2] / "recomp"


@pytest.mark.parametrize("version", ["180", "190"])
def test_any_cup_is_the_special_one(version: str) -> None:
    text = (RECOMP / f"patches-mkw-{version}.txt").read_text(encoding="utf-8")
    assert re.search(r"^set credits MKW_SHOW_CREDITS 0$", text, re.M)
    rows = re.findall(r"^site credits main (\w+) (\w+) (\w+)\s", text, re.M)
    assert len(rows) == 1
    _, original, patched = (int(x, 16) for x in rows[0])
    assert original >> 21 == patched >> 21 == 0x6B000000 >> 21   # cmp wN, wM (subs wzr)
    register = lambda w: (w >> 5 & 31, w >> 16 & 31)  # noqa: E731
    assert original & 31 == patched & 31 == 31
    assert len(set(register(original))) == 2 and set(register(patched)) == {register(original)[0]}
