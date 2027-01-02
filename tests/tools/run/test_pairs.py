"""tools/run/pairs.py against the fake runtime, whose log tells its switch: MKW_FIX=0 a wait of 200 ms, any other value that
the fix is on.

- a series plays A B, B A and prints each side's numbers and their difference.
- it stops after the first run when A does not show the problem, and after B's first when nothing shows the change on.

Usage: uv run pytest tests/tools/run/test_pairs.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

if os.name == "nt":
    pytest.skip("FIFOs and /proc: the run layer is Linux's", allow_module_level=True)
ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tools/run"), str(ROOT / "tests/tools/runner")]
from conftest import runenv  # noqa: E402, F401
import pairs  # noqa: E402

FIX = ["--a", "MKW_FIX=0", "--b", "MKW_FIX=1", "--kind", "race"]


@pytest.fixture(autouse=True)
def short(runenv: Path, monkeypatch: pytest.MonkeyPatch) -> Path:  # noqa: F811
    monkeypatch.setenv("RACE_SECS", "1")
    return runenv


def runs(folder: Path) -> list[str]:
    return sorted(p.stem for p in folder.glob("*.json"))


def test_the_order_does_not_favour_a_side() -> None:
    assert pairs.order(3) == ["a1", "b1", "b2", "a2", "a3", "b3"]


def test_a_series(short: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["s", *FIX, "--sign", "waited .* ms", "--acts", "fix: on", "--read", r"wait:sum:waited (\d+) ms", "--pairs", "2"]
    assert pairs.main(args) == 0
    out = capsys.readouterr().out
    assert "wait: A 200 200 | B 0 0 | B - A median -200 (-200 to -200, 2 pairs)" in out and "median_ms: A " in out
    assert runs(short) == ["s-a1", "s-a2", "s-b1", "s-b2"]
    assert pairs.main([*args, "--summary"]) == 0 and "wait: A 200 200" in capsys.readouterr().out


def test_no_problem_without_the_fix_stops_it(short: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert pairs.main(["n", *FIX, "--sign", "waited .* ms>=2"]) == 3
    assert "NO SIGN: n-a1" in capsys.readouterr().out and runs(short) == ["n-a1"]


def test_a_change_that_is_not_on_stops_it(short: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert pairs.main(["o", *FIX, "--sign", "waited", "--acts", "fix: on .2."]) == 3
    assert "the change was not on" in capsys.readouterr().out and runs(short) == ["o-a1", "o-b1"]


def test_two_equal_sides_or_no_sign_are_refused() -> None:
    with pytest.raises(SystemExit):
        pairs.main(["e", "--a", "MKW_FIX=1", "--b", "MKW_FIX=1", "--sign", "x"])
    with pytest.raises(SystemExit):
        pairs.main(["e", *FIX])
    with pytest.raises(SystemExit):
        pairs.main(["e", *FIX, "--sign", "none:because"])
