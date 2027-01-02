"""tools/github/drift.py: a long run's log by minute, and its numbers ranked by how they move with the fps.

- each minute's row takes the lines before its `frametime: 60 s` line and the worst frame after it; `hostcall` is the
  minute's part of a running total.
- the `cpu:` line of runtime/core/diag/cpuload.c is read (its format is cut from the source: a change there fails
  here), and a log without it leaves the columns empty.
- the number that rises as the fps fall comes first, with its own place marked in the line.

Usage: uv run pytest tests/tools/github/test_drift.py
"""

from __future__ import annotations

from pathlib import Path
import re

import toolmod

ROOT = Path(__file__).resolve().parents[3]
drift = toolmod.load(ROOT / "tools/github/drift.py")


def minute(fps: float, decode: float, calls: int, cpu: str = "") -> str:
    return (
        f"[host] codec: decode {decode} ms a frame, worst {decode * 4} ms (256 frames)\n"
        f"[host] kernel: frame 9: asynchronous preemption: 5 interrupted, 5 cores given up there; refused: {calls} in a "
        f"host call, 3 outside game code\n[host] mem: walk 0.5 ms\n{cpu}"
        f"[host] frametime: 60 s: 3600 frames in 60.0 s, mean {fps} fps, 1% low {fps / 2} fps, over 25 ms 1\n"
        f"[host] frametime:   worst frame 7: 50.0 ms; pipeline build 0.0, texture upload 0.0 (astc 0.0), replay 4.5, x\n"
        f"[host] frametime:   worst frame 8: 40.0 ms; pipeline build 0.0, texture upload 0.0 (astc 0.0), replay 9.9, x\n"
    )


LOG = "".join(minute(60 - 5 * i, 0.25 + i, 100 * (i + 1) ** 2) for i in range(6))


def cpu_line() -> str:
    source = (ROOT / "runtime/core/diag/cpuload.c").read_text(encoding="utf-8")
    m = re.search(r'rt_log\("(cpu: %.0f s.*?)",', source, re.S)
    assert m
    fmt = re.sub(r'"\s*"', "", m[1]).replace("%u", "%d")
    return "[host] " + fmt % (60, 71, 30, 41, 16, 4.9, 97, "guest main 88%") + "\n"


def test_rows_by_minute() -> None:
    rows = drift.minutes(LOG)
    assert len(rows) == 6
    assert (rows[1]["fps"], rows[1]["decode"], rows[1]["dworst"], rows[1]["hostcall"]) == ("55", "1.25", "5.0", "300")
    assert (rows[1]["worst"], rows[1]["replay"], rows[1]["machine"]) == ("50.0", "4.5", "")


def test_the_runtimes_cpu_line_is_read() -> None:
    r = drift.minutes(minute(60, 0.25, 1, cpu_line()))[0]
    assert (r["machine"], r["game"], r["others"], r["ghz"]) == ("71", "30", "41", "4.90")


def test_rank_puts_what_rises_as_the_fps_fall_first() -> None:
    out = drift.ranked(LOG)
    assert out[0][0] == -1
    assert any("decode [@] ms a frame" in label for c, _, _, label in out if c == -1)
    assert [c for c, _, _, label in out if "walk [@] ms" in label] == [0]
