"""tools/tests/layout.py refuses two test_*.py with the same name in different mirror folders: pytest imports each
by its bare name and the second failed to collect on the CI ("import file mismatch", 10/12/2026).

Usage: uv run pytest tests/tools/tests/test_layout_unique.py
"""

from __future__ import annotations

from pathlib import Path

import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/tests/layout.py"


def test_two_tests_with_one_name_are_refused(tmp_path: Path) -> None:
    layout = toolmod.load(SOURCE)
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "fncensus.py").write_text("")
    files = ["tests/a/test_fncensus.py", "tests/b/test_fncensus.py"]
    got = layout.problems(files, tmp_path)
    assert got == ["tests/b/test_fncensus.py: tests/a/test_fncensus.py has the same name; pytest imports both as one "
                   "module: add an _aspect"]  # fmt: skip
    assert layout.problems(files[:1] + ["tests/b/test_fncensus_classes.py"], tmp_path) == []
