"""tools/github/stalls.py: the frames of over a second no counter explains, and the `stop:` lines that do.

- the runtime's own formats are read: the lines are cut from perf.c and kernel_stop.c, so a change there fails here.
- a frame its counters explain, a short one and one of the boot do not count; a frame said twice counts once.
- the cause is the last thread of the chain of waits, without its handle; and each thing the system said, once a line.

Usage: uv run pytest tests/tools/github/test_stalls.py
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("stalls", ROOT / "tools/github/stalls.py")
assert SPEC and SPEC.loader
stalls = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stalls)


def line(source: str, start: str, *values: object) -> str:
    text = (ROOT / "runtime/core" / source).read_text(encoding="utf-8")
    m = re.search(rf'rt_log\("({re.escape(start)}.*?)",\s', text, re.S)
    assert m
    return "[host] " + re.sub(r'"\s*"', "", m[1]).replace("%llu", "%d").replace("%u", "%d") % values + "\n"


def worst(frame: int, ms: float, replay: float = 4.0) -> str:
    return line("diag/perf.c", "frametime:   worst frame", frame, ms, 0.0, 0.0, 0.0, replay, 0.0, 15.5)


def test_the_frames_no_counter_explains() -> None:
    log = "[host] log: C:\\mkw/logs/mkw.log (MKW Recomp 0.1.31)\n" + worst(73605, 2261.3) + worst(73107, 2133.7, 1900.0)
    log += worst(900, 4000.0) + worst(80000, 300.0) + worst(73605, 2261.3)
    version, frames, causes = stalls.read(log)
    assert (version, frames, causes) == ("0.1.31", {73605: 2261.3}, {})


def test_the_causes_the_log_names() -> None:
    chain = "0x10 waits for an event at main+0x1000, last woken by 0x20; 0x20 in a host call at main+0x1010<main+0x2020"
    log = line("kernel/kernel_stop.c", "stop: frame %u has", 7, 701, chain, "0x40 waits for a core")
    log += line("kernel/kernel_stop.c", "stop: frame %u: by", 7, "vk submit waits (7); guest runs; guest runs")
    log += line(
        "kernel/kernel_late.c", "stop: frame", 9, 3050, "in which this watch did not run either: the system held"
    )
    assert stalls.read(log)[2] == {
        "in a host call at main+0x1010<main+0x2020": 1,
        "system: vk submit waits (7)": 1,
        "system: guest runs": 1,
        "in which this watch did not run": 1,
    }
