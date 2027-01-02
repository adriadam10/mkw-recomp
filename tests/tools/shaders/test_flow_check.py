"""tools/shaders/flow_check.py's run (main) over a model index.csv, with each program's check and the worker pool
stubbed:

- the outcomes are counted by their first word and a DIFF or an error is printed with its program; --only checks the
  sha1s given.
- a translator edited while the check runs makes the counts invalid and says so (4c410519).

flow_check.py runs as if from its place in the repo (its ROOT finds the translator), also a copy with a fix undone
(tools/tests/undo_fix.py).

Usage: uv run pytest tests/tools/shaders/test_flow_check.py
"""

from __future__ import annotations

from pathlib import Path
import sys
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/shaders/flow_check.py"
OUTCOME = {"aaa": "ok", "bbb": "DIFF seed 3 line 12", "ccc": "ok", "ddd": "switch"}


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = toolmod.load(SOURCE, at=ROOT / "tools/shaders/flow_check.py")
    (tmp_path / "index.csv").write_bytes(b"sha1,stage\naaa,fs\nbbb,fs\nccc,vs\nddd,cs\n")
    monkeypatch.setattr(mod, "ProcessPoolExecutor", toolmod.SerialPool)
    monkeypatch.setattr(mod, "check", lambda job: (job[0], OUTCOME[job[0]]))
    return mod


def check(tool: ModuleType, monkeypatch: pytest.MonkeyPatch, shaders: Path, hashes: list[str], *args: str) -> None:
    it = iter(hashes)
    monkeypatch.setattr(tool, "translator_hash", lambda: next(it))
    monkeypatch.setattr(sys, "argv", ["flow_check.py", "--shaders", str(shaders), *args])
    tool.main()


def test_counts_and_diffs(tool, tmp_path, monkeypatch, capsys) -> None:
    check(tool, monkeypatch, tmp_path, ["t1", "t1"])
    assert capsys.readouterr().out.splitlines() == ["bbb DIFF seed 3 line 12", "DIFF 1 ok 2 switch 1"]
    check(tool, monkeypatch, tmp_path, ["t1", "t1"], "--only", "aaa", "ddd")
    assert capsys.readouterr().out.splitlines() == ["ok 1 switch 1"]


def test_a_translator_edited_meanwhile(tool, tmp_path, monkeypatch) -> None:
    with pytest.raises(SystemExit, match="the translator changed during the check"):  # 4c410519
        check(tool, monkeypatch, tmp_path, ["t1", "t2"])
