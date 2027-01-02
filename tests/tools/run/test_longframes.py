"""tools/run/longframes.py: which function each long frame was waiting for, from a perf record's samples and the run's
MKW_FRAMES rows (both made up here).

- a frame counts when one guest thread filled it; not when its replay took half of it, nor when its samples are
  spread over many threads, nor under --over.
- a kernel address shows as [kernel], whatever perf calls it; threads that are not the game's do not count.
- the frame's milliseconds are shared among its thread's functions by their samples.

Usage: uv run pytest tests/tools/run/test_longframes.py
"""

from __future__ import annotations

from pathlib import Path

import toolmod

ROOT = Path(__file__).resolve().parents[3]
longframes = toolmod.load(ROOT / "tools/run/longframes.py", "longframes")

HEAD = "frame\tworld_ms\thost_ms\tab\tinterval_us\treplay_us\n"


def line(thread: str, tid: int, ms: float, symbol: str, ip: str = "e1e71af") -> str:
    return f"  {thread} {tid} {ms / 1e3:.6f}:  {ip} {symbol}\n"


def record() -> str:
    text = "".join(line("guest main", 1, ms, "f_7000200c60" if ms % 4 else "powf") for ms in range(1000, 1100))
    text += "".join(line("guest", 2, ms, "[unknown]", "ffffffffa482ba6d") for ms in range(1200, 1300))
    text += "".join(line("vk replay", 3, ms, "rec_main") for ms in range(1000, 1600))
    text += "".join(line("guest", 4 + ms % 10, ms, "f_7000000010") for ms in range(1400, 1500))
    return text + "a line of perf's own\n"


FRAMES = [(1, 1100, 100, 10), (2, 1300, 100, 60), (3, 1310, 110, 10), (4, 1500, 100, 10), (5, 1020, 20, 0)]
TSV = HEAD + "".join(f"{n}\t-1.0\t{end}.0\t0\t{ms * 1000}\t{rep * 1000}\n" for n, end, ms, rep in FRAMES)


def test_only_one_threads_work_counts() -> None:
    samples = longframes.parse_samples(record())
    # a full second of one thread is what the busiest one shows: 600 of "vk replay"'s here, so half is 0.3 a ms
    found = longframes.long_frames(samples, longframes.parse_frames(TSV), over=40, solo=0.5)
    assert [x.frame.number for x in found] == [3, 1]
    kernel, main = found
    assert dict(kernel.symbols) == {"[kernel]": 100}
    assert (main.thread, main.samples, main.second) == ("guest main", 100, 0)
    total = longframes.total_ms(found)
    assert (round(total["[kernel]"]), round(total["f_7000200c60"]), round(total["powf"])) == (110, 75, 25)
