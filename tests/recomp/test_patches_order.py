"""The patch sets of the last release keep their place in the three tables: a new set goes after them.

- a set's position is the number the generated C reads (`rt_patch_on[<n>]`), and a player's update compiles again only
  the chunks whose C changed: a set added in the middle renumbers the later ones, and their chunks compile for nothing
  (26 of 358 for 1.0.0's uiproj, 26/12/2026).

Skipped without the release tags (a shallow clone, as in CI).

Usage: uv run pytest tests/recomp/test_patches_order.py
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout


def sets(text: str) -> list[str]:
    return re.findall(r"^set (\w+) ", text, re.MULTILINE)


@pytest.mark.parametrize("table", ["patches-mkw.txt", "patches-mkw-180.txt", "patches-mkw-190.txt"])
def test_new_sets_go_after_the_released_ones(table):
    tag = git("describe", "--tags", "--abbrev=0", "--match", "v*").strip()
    released = sets(git("show", f"{tag}:recomp/{table}")) if tag else []
    if not released:
        pytest.skip("no release tag here")
    now = sets((ROOT / "recomp" / table).read_text())
    assert now[: len(released)] == released, f"recomp/{table}: move the new set to the end ({tag} had {released})"
