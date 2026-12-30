"""plat_process_above in runtime/platform/win32.c, cut from the real source and run on Windows itself:

- one step up is the above-normal class, level with other programs the normal one, asked for twice or not;
- a class the player chose for the process (Task Manager) stays: high, below normal, and above normal too, which is
  taken down only when plat_process_above itself had raised it.

Usage: uv run pytest tests/runtime/platform/test_win32_above.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32.c"

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows' priority classes")

# The arguments: the class the process starts with, then the calls to make; it prints the class after each.
HARNESS = r"""
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include "above.inc"
int main(int argc, char **argv) {
    SetPriorityClass(GetCurrentProcess(), strtoul(argv[1], NULL, 0));
    for (int i = 2; i < argc; i++) {
        plat_process_above(atoi(argv[i]));
        printf("%#lx ", GetPriorityClass(GetCurrentProcess()));
    }
    return 0;
}
"""

NORMAL, ABOVE, HIGH, BELOW = "0x20", "0x8000", "0x80", "0x4000"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"above.inc": srccut.function(SOURCE, "void plat_process_above(int on) {")}
    return srccut.build(tmp_path_factory.mktemp("above"), HARNESS, cuts)


@pytest.mark.parametrize(("start", "after"), [
    (NORMAL, [ABOVE, ABOVE, NORMAL, NORMAL, ABOVE]),
    (ABOVE, [ABOVE] * 5),
    (HIGH, [HIGH] * 5),
    (BELOW, [BELOW] * 5),
])  # fmt: skip
def test_one_step_up_and_back_but_never_over_the_players_choice(exe: Path, start: str, after: list[str]) -> None:
    r = srccut.run(exe, start, "1", "1", "0", "0", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split() == after
