"""tools/shaders/retry_shas.py's rows of build/spirv/failed.tsv (update_failed, with_reason) over a model file:

- the retranslated programs' rows are replaced: one that now translates leaves its reason, one that fails another way
  moves to that reason, a reason left empty goes, and the others stay (4c410519: the pre-commit wants failed.tsv no
  older than any result, and a commit of a few retranslated programs needed a whole translate.py pass).
- --reason takes the programs of the reasons starting with each prefix.

retry_shas.py runs as if from its place in the repo (its ROOT finds translate.py), also a copy with a fix undone
(tools/tests/undo_fix.py).

Usage: uv run pytest tests/tools/shaders/test_retry_shas.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/shaders/retry_shas.py"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = toolmod.load(SOURCE, at=ROOT / "tools/shaders/retry_shas.py")
    failed = tmp_path / "failed.tsv"
    failed.write_bytes(b"Unsupported: op FOO\taaa bbb ccc\nglslc: error x\tddd\nKeyError: 7\teee\n")
    monkeypatch.setattr(mod, "FAILED", failed)
    return mod


def rows(tool: ModuleType) -> dict[str, list[str]]:
    lines = tool.FAILED.read_text().splitlines()
    return {why: shas.split() for why, _, shas in (line.partition("\t") for line in lines)}


def test_retranslated_rows_are_replaced(tool: ModuleType) -> None:
    tool.update_failed({"aaa": "ok", "bbb": "glslc: error x", "ddd": "ok", "fff": "KeyError: 7"})  # 4c410519
    assert rows(tool) == {"Unsupported: op FOO": ["ccc"], "glslc: error x": ["bbb"], "KeyError: 7": ["eee", "fff"]}


def test_programs_by_reason_prefix(tool: ModuleType) -> None:
    assert tool.with_reason(["Unsupported", "Key"]) == ["aaa", "bbb", "ccc", "eee"]
