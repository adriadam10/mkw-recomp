"""tools/shaders/glsl_hash.py's census (main) over a model build/shaders/index.csv, with the translation of each
program and the worker pool stubbed:

- one line per program, sorted, written to OUT.
- a translator edited while the census runs writes nothing and says so (4c410519, 12/11/2026: two censuses of the
  subroutine change mixed the old and the new translator).

glsl_hash.py runs as if from its place in the repo (its ROOT finds the translator), also a copy with a fix undone
(tools/tests/undo_fix.py).

Usage: uv run pytest tests/tools/shaders/test_glsl_hash.py
"""

from __future__ import annotations

from pathlib import Path
import sys
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/shaders/glsl_hash.py"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = toolmod.load(SOURCE, at=ROOT / "tools/shaders/glsl_hash.py")
    (tmp_path / "build/shaders").mkdir(parents=True)
    (tmp_path / "build/shaders/index.csv").write_bytes(b"sha1,stage\nbbb,fs\naaa,vs\n")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "ProcessPoolExecutor", toolmod.SerialPool)
    monkeypatch.setattr(mod, "one", lambda row: (row[0], f"h-{row[1]}"))
    return mod


def census(tool: ModuleType, monkeypatch: pytest.MonkeyPatch, out: Path, hashes: list[str]) -> None:
    it = iter(hashes)
    monkeypatch.setattr(tool, "translator_hash", lambda: next(it))
    monkeypatch.setattr(sys, "argv", ["glsl_hash.py", str(out)])
    tool.main()


def test_one_line_per_program(tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    census(tool, monkeypatch, tmp_path / "out.tsv", ["t1", "t1"])
    assert (tmp_path / "out.tsv").read_text() == "aaa\th-vs\nbbb\th-fs\n"


def test_a_translator_edited_meanwhile(tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit, match="the translator changed during the census"):  # 4c410519
        census(tool, monkeypatch, tmp_path / "out.tsv", ["t1", "t2"])
    assert not (tmp_path / "out.tsv").exists()
