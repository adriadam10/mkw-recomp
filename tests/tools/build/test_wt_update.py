"""`wt.py update` (tools/build/wt.py) brings a worktree that stays to origin/main with its build/ kept, and moves nothing when
the tree holds a change that is nowhere else or a commit that was not pushed.

Usage: uv run pytest tests/tools/build/test_wt_update.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "tools/build/wt.py"


def git(where: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=where, check=True,
                          capture_output=True, text=True).stdout  # fmt: skip


@pytest.fixture
def trees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """A main checkout one pushed commit ahead of its worktree, and wt.py for it."""
    main, origin = tmp_path / "main", tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(main))
    git(main, "remote", "add", "origin", str(origin))
    (main / ".gitignore").write_text("scratchpad/\nbuild/\n")
    (main / "a.c").write_text("one")
    git(main, "add", ".")
    git(main, "commit", "-qm", "x")
    git(main, "worktree", "add", "-q", "--detach", "scratchpad/wt-a", "HEAD")
    (main / "a.c").write_text("two")
    git(main, "commit", "-qam", "y")
    git(main, "push", "-q", "origin", "main")
    spec = importlib.util.spec_from_file_location("wt_py", SOURCE)
    assert spec and spec.loader
    wt_py = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wt_py)
    monkeypatch.setattr(wt_py, "ROOT", main)
    wt = main / "scratchpad/wt-a"
    (wt / "build").mkdir()
    (wt / "build/mkw").write_text("built")
    return wt_py, main, wt


def test_a_clean_tree_moves_and_keeps_its_build(trees) -> None:  # noqa: ANN001
    wt_py, _, wt = trees
    assert wt_py.update("a") == 0
    assert (wt / "a.c").read_text() == "two" and (wt / "build/mkw").read_text() == "built"


def test_what_sync_brought_goes(trees) -> None:  # noqa: ANN001
    wt_py, main, wt = trees
    (main / "b.c").write_text("new")
    (wt / "b.c").write_text("new")
    (wt / "a.c").write_text("two")
    assert wt_py.update("a") == 0
    assert (wt / "a.c").read_text() == "two" and not (wt / "b.c").exists() and (main / "b.c").exists()


@pytest.mark.parametrize("rel", ["a.c", "only-here.c"])
def test_a_change_of_its_own_stops_it(trees, rel: str) -> None:  # noqa: ANN001
    wt_py, _, wt = trees
    (wt / rel).write_text("mine")
    with pytest.raises(SystemExit, match=rel):
        wt_py.update("a")
    assert (wt / rel).read_text() == "mine" and (rel == "a.c" or (wt / "a.c").read_text() == "one")


def test_a_commit_not_pushed_stops_it(trees) -> None:  # noqa: ANN001
    wt_py, _, wt = trees
    (wt / "a.c").write_text("mine")
    git(wt, "commit", "-qam", "local work")
    with pytest.raises(SystemExit, match="local work"):
        wt_py.update("a")
    assert (wt / "a.c").read_text() == "mine"
