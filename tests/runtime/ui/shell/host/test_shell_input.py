"""The start screen's controller axes (runtime/ui/shell/host/shell_input.h AxisGate), cut from the source:

- an axis that has not been at rest since the pad was opened moves nothing: one stuck at an end pulled the page to its
  top for good, with the mouse too (#1138);
- once seen at rest it counts whole, each axis by itself.

Usage: uv run pytest tests/runtime/ui/shell/host/test_shell_input.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/ui/shell/host/shell_input.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "gate.inc"
int main(int argc, char **argv) {   // AXIS VALUE...: what each frame's reading gives
    AxisGate g;
    for (int i = 1; i + 1 < argc; i += 2) printf("%g ", g.Take(atoi(argv[i]), (float)atof(argv[i + 1])));
    return 0;
}
"""


@pytest.mark.parametrize(
    ("readings", "taken"),
    [
        ("3 -1 3 -1 3 -0.9", "0 0 0"),  # #1138: at its end from the start
        ("3 0.01 3 -1 3 1", "0.01 -1 1"),
        ("3 -1 3 0.1 3 -1", "0 0.1 -1"),  # let go once, it counts
        ("1 0 3 -1 1 0.5", "0 0 0.5"),  # another axis at rest does not open this one
    ],
)
def test_an_axis_counts_once_seen_at_rest(tmp_path: Path, readings: str, taken: str) -> None:
    cut = srccut.between(SOURCE, "struct AxisGate {", "\n};\n") + "\n};\n"
    exe = srccut.build(tmp_path, HARNESS, {"gate.inc": cut}, "gate", ("-x", "c++", "-std=c++17"))
    assert srccut.run(exe, *readings.split()).stdout.split() == taken.split()
