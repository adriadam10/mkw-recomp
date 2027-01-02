"""tools/test/skip_bisect.py's pixel count and bisection, with the replay and Pillow stubbed:

- a replay's last present is counted as pixels of the colour and other lit pixels, with Pillow 11's getdata as well as
  Pillow 12's get_flattened_data (2fdffa1e, #174: the pinned 11.3 has no get_flattened_data and the first replay
  failed); the skipped prefixes reach the replay in MKW_SKIP_PROGRAMS.
- the bisection narrows 16 prefixes a digit at a time to the 5-digit key prefix whose skip removes the artifact, and
  gives none when neither half removes it or a half blanks the rest of the picture too.

skip_bisect.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/test/test_skip_bisect.py
"""

from __future__ import annotations

from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/test/skip_bisect.py"
PIXELS = [(200, 10, 10)] * 3 + [(100, 100, 100)] * 2 + [(5, 5, 5)]  # 3 red, 2 other lit, 1 dark


class Pillow11Image:  # Pillow 11.3: getdata, no get_flattened_data
    def convert(self, mode: str) -> Pillow11Image:
        assert mode == "RGB"
        return self

    def getdata(self) -> list[tuple[int, int, int]]:
        return PIXELS


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    pil = ModuleType("PIL")
    setattr(pil, "Image", SimpleNamespace(open=lambda _path: Pillow11Image()))
    monkeypatch.setitem(sys.modules, "PIL", pil)
    return toolmod.load(SOURCE)


def test_count_with_pillow_11(tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def replay(cmd, env, **_k):
        seen.append(env.get("MKW_SKIP_PROGRAMS"))
        out = Path(cmd[cmd.index("--out") + 1])
        out.mkdir()
        (out / "f-0001.png").write_bytes(b"png")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tool.subprocess, "run", replay)
    rp = tool.Replayer(Path("mkw"), tmp_path / "cap", tmp_path, "red")
    assert rp.count([]) == (3, 2)  # 2fdffa1e, #174
    assert rp.count(["a", "b"]) == (3, 2)
    assert seen == [None, "a,b"]


class Fake:  # the artifact is drawn by the programs whose keys start with culprit; blank: a prefix that blanks all
    def __init__(self, culprit: str, blank: str = "-") -> None:
        self.culprit, self.blank = culprit, blank

    def count(self, skip: list[str]) -> tuple[int, int]:
        if any(self.blank.startswith(p) for p in skip):
            return 0, 0
        return (0 if any(self.culprit.startswith(p) for p in skip) else 1000), 5000


def test_bisect_names_the_prefix(tool: ModuleType) -> None:
    assert tool.bisect(Fake("a3f07c"), (1000, 5000), 0.6) == "a3f07"


def test_bisect_gives_none(tool: ModuleType) -> None:
    assert tool.bisect(Fake("-"), (1000, 5000), 0.6) is None  # no draw program holds it
    assert tool.bisect(Fake("a3f07c", blank="0"), (1000, 5000), 0.6) == "a3f07"  # the half that blanks is not taken
