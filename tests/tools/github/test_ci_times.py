"""tools/github/ci_times.py reads a job's log and compares two runs: on lines and answers as GitHub gives them.

Usage: uv run pytest tests/tools/github/test_ci_times.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "tools/github/ci_times.py"
spec = importlib.util.spec_from_file_location("ci_times", SOURCE)
assert spec and spec.loader
ci_times = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_times)

LOG = """\
2027-01-02T09:01:50.1234567Z Cache hit for restore-key: ccache-linux-abc
2027-01-02T09:01:50.1234567Z Cache restored from key: ccache-linux-abc
2027-01-02T09:02:00.0000000Z 3.10s call     tests/a/test_one.py::test_x[1 2]
2027-01-02T09:02:00.0000000Z \x1b[32m12.50s setup    tests/a/test_two.py::test_y\x1b[0m
2027-01-02T09:02:01.0000000Z what the tests compile: 10 taken (1.0 s), 2 built (3.0 s), 0 not kept (0.0 s)
2027-01-02T09:02:01.0000000Z \x1b[32m=== 2400 passed, 30 skipped in 48.20s ===\x1b[0m
2027-01-02T09:02:02.0000000Z 7 files were passed on to the next step
"""


def row(name: str, start: str, end: str | None, steps: list[dict] | None = None) -> dict:
    day = "2027-01-02T09:"
    return {"name": name, "started_at": f"{day}{start}Z", "completed_at": end and f"{day}{end}Z", "steps": steps or []}


def test_a_log_gives_its_notes_and_its_slowest_tests() -> None:
    notes, tests = ci_times.read_log(LOG)
    assert notes == [
        "Cache hit for restore-key: ccache-linux-abc",
        "what the tests compile: 10 taken (1.0 s), 2 built (3.0 s), 0 not kept (0.0 s)",
        "2400 passed, 30 skipped in 48.20s",
    ]
    assert tests == [(12.5, "tests/a/test_two.py::test_y (setup)"), (3.1, "tests/a/test_one.py::test_x[1 2] (call)")]


def test_a_step_still_running_takes_nothing() -> None:
    assert ci_times.seconds(row("a", "01:00", "02:05")) == 65
    assert ci_times.seconds(row("a", "01:00", None)) == 0


def test_two_runs_by_the_size_of_the_change() -> None:
    old = [row("linux", "00:00", "03:00", [row("pytest", "00:10", "02:40"), row("setup", "00:00", "00:03")])]
    new = [row("linux", "00:00", "01:20", [row("pytest", "00:10", "00:58")]), row("docs", "00:00", "00:09")]
    assert ci_times.changes(old, new, 5) == [(150, 48, "linux / pytest"), (180, 80, "linux"), (0, 9, "docs")]
