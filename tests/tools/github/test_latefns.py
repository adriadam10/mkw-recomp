"""tools/github/latefns.py: the `late:` lines of many logs added up by function and game version.

- the runtime's own format is read: the line is cut from runtime/core/kernel/kernel_late.c, so a change there fails here.
- every line of a log counts (one each 5 minutes), a log without any gives nothing, and the version comes from main's size.

Usage: uv run pytest tests/tools/github/test_latefns.py
"""

from __future__ import annotations

import re
from pathlib import Path

import toolmod

ROOT = Path(__file__).resolve().parents[3]
latefns = toolmod.load(ROOT / "tools/github/latefns.py")


def line(frames: int, alone: int, several: int, none: int, functions: str) -> str:
    source = (ROOT / "runtime/core/kernel/kernel_late.c").read_text(encoding="utf-8")
    m = re.search(r'rt_log\("(late: .*?)",', source, re.S)
    assert m
    fmt = re.sub(r'"\s*"', "", m[1]).replace("%llu", "%d")
    return "[host] " + fmt % (frames, alone, several, none, functions, "") + "\n"


def test_the_runtimes_lines_add_up() -> None:
    log = "[host] loaded main     at 0x7000000000 size 0x3820000: 1 relocations, 2 imports\n"
    log += line(3, 90, 4, 6, "main+0x513500 80 (3, 40 at 900), sdk+0x75d4a0 9 (1, 9 at 7)")
    log += line(1, 20, 0, 1, "main+0x513500 20 (1, 20 at 5000)")
    got = latefns.read(log)
    assert got
    game, kinds, functions, most = got
    assert game == "1.9.0"
    assert (kinds["frames"], kinds["alone"], kinds["several"], kinds["none"]) == (4, 110, 4, 7)
    assert functions == {"main+0x513500": 100, "sdk+0x75d4a0": 9}
    assert most == {"main+0x513500": 40, "sdk+0x75d4a0": 9}


def test_a_log_without_the_line() -> None:
    assert latefns.read("[host] loaded main at 0x7000000000 size 0x3820000: x\n") is None
