"""tools/tests/undo_fix.py: the undo blocks replace text found exactly once, and the test's copy takes its folder's
conftest.py with ROOT at the repo (a copy in a temporary folder cannot count parents of its own path).

Usage: uv run pytest tests/tools/tests/test_undo_fix.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/tests/undo_fix.py"


@pytest.fixture(scope="module")
def uf() -> ModuleType:
    return toolmod.load(SOURCE)


def test_undo_replaces_each_block_once(uf: ModuleType) -> None:
    assert uf.undo("a b c", "<<<<\nb\n====\nB\n>>>>\n") == "a B c"
    with pytest.raises(ValueError, match="2 times"):
        uf.undo("b b", "<<<<\nb\n====\nB\n>>>>\n")


def test_a_windows_path_goes_as_written(uf: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uf, "ROOT", Path(r"D:\games\work"))  # \g, \w: escapes to re.sub's replacement text
    test = 'ROOT = Path(__file__)\nSOURCE = ROOT / "runtime/a.c"\n'
    out = uf.point_test(test, "runtime/a.c", Path(r"D:\tmp\new\a.c"))
    assert out == f'ROOT = Path(r"{Path(r"D:\games\work")}")\nSOURCE = Path(r"{Path(r"D:\tmp\new\a.c")}")\n'


def test_the_conftest_beside_the_test_goes_with_root_at_the_repo(uf: ModuleType, tmp_path: Path) -> None:
    test = tmp_path / "test_x.py"
    assert uf.conftest(test) is None
    (tmp_path / "conftest.py").write_text("ROOT = Path(__file__).resolve().parents[5]\nX = ROOT / 'a'\n")
    assert uf.conftest(test) == f"ROOT = Path(r\"{uf.ROOT}\")\nX = ROOT / 'a'\n"
