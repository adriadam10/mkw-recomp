"""tools/runner/doomed.py: a run that can no longer answer its question is refused or stopped at once, and said aloud
(fgfit1-3, 22/12/2026: three race runs of no use, each found out by hand at its end).

- no menus' node table beside the binary nor in build/: refused, for a run that follows the menus only.
- the log lines, the wait without a screen and the first start's movie (an empty profile) that settle it, each only for a run
  that asked for it.
- a race against the fake mkw stops within seconds, exits 1 and has the reason in NAME.json.

Usage: uv run pytest tests/tools/runner/test_doomed.py
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import doomed
import run as runpy
from paths import Run

RACE = {"MKW_SEQ_UNTIL": "IsSequenceFlag", "MKW_FRAMEGEN": "auto"}
NO_NODES = "[host] seq: no /x/build/seq_nodes-100.tsv nor build/seq_nodes.tsv (Set up again, or uv run y): watch off"
NO_MEMORY = "[host] vk: frame generation: no memory for its 1920x1080 images; off until the size changes"
FIRST_START = "[host] seq: enter FirstBootEventSeq frame 674 at 16.3 s"


def test_no_node_table_is_refused(tmp_path: Path) -> None:
    binary = tmp_path / "wt/build/mkw"
    binary.parent.mkdir(parents=True)
    assert "seq_nodes" in doomed.before(RACE, binary, tmp_path)[0]
    assert doomed.before({}, binary, tmp_path) == []
    (binary.parent / "seq_nodes.tsv").touch()
    assert doomed.before(RACE, binary, tmp_path) == []


@pytest.mark.parametrize(("line", "env", "hit"), [
    (NO_NODES, RACE, True), (NO_NODES, {}, False),
    (NO_MEMORY, RACE, True), (NO_MEMORY, {"MKW_FRAMEGEN": "off"}, False),
    ("[host] vk: frame generation 2x: game frame every 33.3 ms", RACE, False),
])  # fmt: skip
def test_lines(line: str, env: dict[str, str], hit: bool) -> None:
    assert bool(doomed.Doomed(env).line(line)) == hit


def test_the_first_starts_movie() -> None:
    """ptr190a, vr180a (26/12/2026): a worktree without a profile; with one the node lasts a frame."""
    d = doomed.Doomed({"MKW_QUICK_RACE": "gp"})
    d.line(FIRST_START)
    assert d.waited(17) is None and "empty profile" in (d.waited(33) or "")
    d.line(FIRST_START.replace("enter", "leave"))
    assert d.waited(60) is None
    d = doomed.Doomed({"MKW_SEQ_WATCH": "1"})
    d.line(FIRST_START)
    assert d.waited(17) is None and d.waited(33) is None


def test_no_screen_in_time() -> None:
    d = doomed.Doomed(RACE)
    assert d.waited(59) is None and d.waited(61)
    d.line("[host] seq: enter WaitStable frame 0 at 5.1 s")
    assert d.waited(61) is None
    assert doomed.Doomed({}).waited(1000) is None


def test_a_race_stops_and_says_so(
    runenv: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("FAKE_MKW", json.dumps({"say_at": 5, "say": NO_MEMORY.removeprefix("[host] ")}))
    monkeypatch.setenv("MKW_FRAMEGEN", "auto")
    monkeypatch.setenv("RACE_SECS", "60")
    t0 = time.monotonic()
    assert runpy.main(["race", "u1"]) == 1
    assert time.monotonic() - t0 < 20
    assert "no memory" in json.loads(Run("u1").json.read_text())["useless"]
    assert "run: USELESS: u1" in capsys.readouterr().out
