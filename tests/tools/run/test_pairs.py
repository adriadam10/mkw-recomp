"""tools/run/pairs.py against the fake runtime, whose log tells its switch: MKW_FIX=0 a wait of 200 ms, any other value that
the fix is on.

- a series plays A B, B A and prints each side's numbers and their difference.
- what a frame spends is compared over the race frames that both runs reached, from the race's own start.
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
sys.path.insert(0, str(ROOT / "tools/run"))
from runenv import runenv  # noqa: E402, F401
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


def test_the_same_race_frames_of_both_runs(short: Path) -> None:
    def run(name: str, start: int, frames: int, us: int) -> dict[int, dict[str, float]]:
        r = pairs.Run(name)
        r.dir.mkdir(parents=True, exist_ok=True)
        r.log.write_text(f"[host] seq: enter ReadyRace frame 2 at 1.0 s\n[host] seq: enter IsSequenceFlag frame {start} at 9.0 s\n"
                         f"[host] perf: frame {start + 400} submissions (x): 0.4+0.0/0 28.0+10.6/2709* 0.1+0.0/5*\n")  # fmt: skip
        # slower past the frames the other run reached: a whole-run mean would say so
        rows = (f"{start + n}\t{n}\t{us if n <= 500 else 90000}\t5000" for n in range(frames + 1))
        r.frames.write_text("frame\tworld_ms\tinterval_us\tgpu_us\n" + "\n".join(rows) + "\n")
        return pairs.race_rows(r)

    got = pairs.same_frames({"a1": run("a", 100, 500, 25000), "b1": run("b", 130, 900, 20000), "b2": {}}, along=150)
    assert got["a1"] == {"interval ms": 25, "gpu ms": 5, "draws": 2709, "interval ms from +300": 25, "interval ms from +450": 25}
    assert got["b1"]["interval ms"] == 20 and got["b2"] == {}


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
