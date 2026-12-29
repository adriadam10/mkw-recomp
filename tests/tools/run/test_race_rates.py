"""tools/run/race_rates.py: which runs it makes, when one is over and what it says of their finish times.

- the median of the first racers of each rate and the difference from the first rate, a seed a line, then all seeds.
- racers that share the last time got it from the race's end: they are counted, or a slow rate passes for equal.
- a run is over with enough racers in, or past the limit of race seconds at its own rate.

Usage: uv run pytest tests/tools/run/test_race_rates.py
"""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "tools/run/race_rates.py"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.setenv("MKW_RUN_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("race_rates_under_test", SOURCE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def log(folder: Path, name: str, times: list[float], start: int = 2000) -> Path:
    lines = [f"[host] seq: enter IsSequenceFlag frame {start} at 40.0 s"]
    lines += [f"[host] race: finisher {n}, {t:.2f} s" for n, t in enumerate(times, 1)]
    path = folder / f"{name}.log"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_medians_and_differences(tool: ModuleType, tmp_path: Path) -> None:
    log(tmp_path, "a60-s1", [60.0, 61.0, 62.0])
    log(tmp_path, "a120-s1", [61.0, 62.22, 62.22])
    log(tmp_path, "a60-s2", [60.0, 60.0, 60.0])
    log(tmp_path, "a120-s2", [60.0])
    one, two, total = tool.summary("a", [60, 120], [1, 2], 3)
    assert "60: 61.00 s, closed 0" in one and "120: 62.22 s, closed 2, +2.0 %" in one
    assert "120: 1 of 3 in" in two
    assert total.startswith("120 against 60: median +2.0 % over 1 seeds")


def test_when_a_run_is_over(tool: ModuleType, tmp_path: Path) -> None:
    path = log(tmp_path, "b120-s1", [60.0, 61.0])
    assert tool.over(path, 2100, 120, wanted=2, limit=170)
    assert not tool.over(path, 2000 + 169 * 120, 120, wanted=20, limit=170)
    assert tool.over(path, 2001 + 170 * 120, 120, wanted=20, limit=170)
    path.write_text("")
    assert not tool.over(path, 99999, 120, wanted=20, limit=170)  # still on the way to the race


def test_the_environment_outside_wins(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MKW_LAPS", "3")
    env = tool.race_env(60, 2, [60, 144], None)
    assert (env["MKW_LAPS"], env["MKW_LOGIC_HZ"], env["MKW_FPS"], env["MKW_SEED"]) == ("3", "144", "60", "2")
    assert tool.numbers("1-3,7") == [1, 2, 3, 7]
    with pytest.raises(argparse.ArgumentTypeError):
        tool.numbers("one")
