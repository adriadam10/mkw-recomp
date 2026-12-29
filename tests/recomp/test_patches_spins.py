"""The job dispatcher's spin wait in recomp/patches-mkw-180.txt and recomp/patches-mkw-190.txt, which name it by hand:

- its row is in both tables, read as the generator reads it (recomp/patches.py). tools/cpu/spin_waits.py does not see
  that loop, so a table made again from its output alone would lose the row, and four threads meeting there would hold
  all of a PC's 4 processors again for a whole turn of Windows' scheduler (some 90 ms, 30/12/2026).
- the function's other branch to the same head stays out: that pass put a job back in the queue, it did not wait.

Usage: uv run pytest tests/recomp/test_patches_spins.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
import patches  # noqa: E402

# The modules the tables name, at made-up places: load() only needs room for the patch page after main.
MODS = [(name, 0x7000000000 + 0x8000000 * i, 0x4000000) for i, name in enumerate(("main", "subsdk0", "subsdk1", "sdk"))]


@pytest.mark.parametrize(
    ("table", "head", "wait", "work"),
    [
        ("patches-mkw-180.txt", 0x2B66274, 0x2B662C0, 0x2B669CC),
        ("patches-mkw-190.txt", 0x2B97494, 0x2B974E0, 0x2B97BF4),
    ],
)
def test_the_job_dispatchers_wait_is_in_the_table(table: str, head: int, wait: int, work: int) -> None:
    spins = patches.load(ROOT / "recomp" / table, MODS).spins_for("main", 0)
    assert spins.get(wait) == head
    assert work not in spins
