"""What an update set up beside the version played leaves checked of the game copy for its swap run
(tools/prepare/gamesource.py note_checked and checked_beside): the same copy, once, and only while it is there.

Usage: uv run pytest tests/tools/prepare/test_gamesource.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tools/prepare"), str(ROOT / "recomp")]
import gamesource  # noqa: E402
from versions import VERSIONS  # noqa: E402


def noted(src: Path) -> dict:
    """The record as the swap run reads it: through the state's JSON."""
    state = {"done": {}}
    gamesource.note_checked(state, src, src / "exefs", src / "romfs", VERSIONS[-1])
    return json.loads(json.dumps(state))


def copy(top: Path) -> Path:
    for part in ("exefs", "romfs"):
        (top / part).mkdir(parents=True)
    return top


def test_the_same_copy_once(tmp_path: Path) -> None:
    src = copy(tmp_path / "dump")
    state = noted(src)
    assert gamesource.checked_beside(state, src) == (src / "exefs", src / "romfs", VERSIONS[-1])
    assert gamesource.checked_beside(state, src) is None
    assert state == {"done": {}}


def test_what_has_to_be_checked(tmp_path: Path) -> None:
    src = copy(tmp_path / "dump")
    assert gamesource.checked_beside({"done": {}}, src) is None
    assert gamesource.checked_beside(noted(src), copy(tmp_path / "another")) is None
    assert gamesource.checked_beside({"checked": [str(src), str(src), str(src), "9.9.9"]}, src) is None, "a version not known"
    assert gamesource.checked_beside({"checked": "1.9.0"}, src) is None
    state = noted(src)
    (src / "romfs").rmdir()
    assert gamesource.checked_beside(state, src) is None, "the copy is gone"
