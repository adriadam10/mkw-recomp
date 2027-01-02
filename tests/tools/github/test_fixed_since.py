"""tools/github/fixed_since.py: the version an issue was seen on and the changelog's entries after it.

Usage: uv run pytest tests/tools/github/test_fixed_since.py
"""

from __future__ import annotations

from pathlib import Path

import toolmod

SOURCE = Path(__file__).resolve().parents[3] / "tools/github/fixed_since.py"
fs = toolmod.load(SOURCE)

LOG = """# Changelog
## 0.1.26
### Changes
- **#1243: in-game screens show their
  picture** (#598)
- Another thing.
## 0.1.21
- Older.
"""


def test_entries_with_their_continuation_lines() -> None:
    assert fs.sections(LOG) == {"0.1.26": ["**#1243: in-game screens show their picture** (#598)", "Another thing."], "0.1.21": ["Older."]}


def test_the_newest_known_version_counts() -> None:
    texts = ["on v0.1.13", "still in 0.1.21, game 1.0.0", "0.9.9 of something else"]
    assert fs.newest(texts, {"0.1.13", "0.1.21", "0.1.26"}) == "0.1.21"
    assert fs.newest(["no version"], {"0.1.21"}) is None


def test_entries_about_the_issue_come_first() -> None:
    wanted = fs.words("Cinema screens stay black in the game", [])
    assert wanted == ["cinema", "screens", "stay", "black"]
    hit, rest = fs.split(fs.sections(LOG)["0.1.26"], wanted)
    assert len(hit) == 1 and "picture" in hit[0] and rest == ["Another thing."]
    assert fs.words("x", ["Water"]) == ["water"]
