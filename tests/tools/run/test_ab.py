"""tools/run/ab.py's A/B summary of a run log (summary, speeds) over a model log:

- the frame and replay means of each side's whole windows, the race's first window (the start's stall) and the
  windows before the race left out, and B - A.
- a switch that changes the frame rate (MKW_FPS=auto's) is judged on game speed and time at 30 fps or slower too: the
  last speed line's sums give each side's game speed and B - A (8ca3cf09, #922).

ab.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_ab.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/ab.py"


def window(interval: float, replay: float, b: int, world: str) -> str:
    return f"[host] perf: frame 60: interval avg {interval} ms max 20 ms; replay avg {replay} ms; ab {b}/60; world {world} s\n"


def speed(a: tuple[float, float, float], b: tuple[float, float, float]) -> str:
    return (f"[host] game: speed 0.99x; in races A {a[0]} s game {a[1]} s at 30 or slower {a[2]} s, "
            f"B {b[0]} s game {b[1]} s at 30 or slower {b[2]} s\n")  # fmt: skip


LOG = (
    window(50.0, 9.0, 0, "-0.0")  # before the race
    + window(40.0, 9.0, 0, "1.0")  # the start's stall
    + window(16.0, 5.0, 0, "7.0")
    + window(18.0, 6.0, 60, "13.0")
    + window(30.0, 6.0, 30, "19.0")  # mixed: neither side
    + window(14.0, 4.0, 0, "25.0")
    + window(20.0, 8.0, 60, "31.0")
    + speed((10.0, 9.0, 1.0), (10.0, 9.5, 0.5))
    + speed((60.0, 59.4, 3.0), (60.0, 59.7, 1.2))
)


@pytest.fixture
def tool() -> ModuleType:
    return toolmod.load(SOURCE)


def test_sides_and_their_difference(tool: ModuleType, tmp_path: Path) -> None:
    log = tmp_path / "abx.log"
    log.write_bytes(LOG.encode())
    text, delta, inverted = tool.summary(log)
    lines = text.splitlines()
    assert lines[0] == "abx" and not inverted
    assert lines[1] == "  A: 2 windows, frame 15.00 ms (median 15.00), replay 4.50 ms"
    assert lines[2] == "  B: 2 windows, frame 19.00 ms (median 19.00), replay 7.00 ms"
    assert delta == (4.0, 4.0)


def test_game_speed_from_the_last_speed_line(tool: ModuleType, tmp_path: Path) -> None:
    log = tmp_path / "abx.log"
    log.write_bytes(LOG.encode())
    text = tool.summary(log)[0]
    assert "  A in races: 60.0 s, game speed 0.99000x, 5.0 % of the time at 30 fps or slower" in text  # 8ca3cf09
    assert "  B in races: 60.0 s, game speed 0.99500x, 2.0 % of the time at 30 fps or slower" in text
    assert text.endswith("  B - A: game speed +0.00500x")
