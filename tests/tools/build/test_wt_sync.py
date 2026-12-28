"""`wt.py sync` (tools/build/wt.py) leaves a worktree with the main checkout's files as they are now: uncommitted changes,
new files and deletions, and its mkw.ini; what git ignores stays behind.

Usage: uv run pytest tests/tools/build/test_wt_sync.py
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "tools/build/wt.py"


def git(where: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=where, check=True, capture_output=True)


def test_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main = tmp_path / "main"
    (main / "build").mkdir(parents=True)
    git(main, "init", "-q")
    for name in ("same", "changed", "removed"):
        (main / name).write_text("old")
    (main / ".gitignore").write_text("scratchpad/\nbuild/\n")
    git(main, "add", ".")
    git(main, "commit", "-qm", "x")
    git(main, "worktree", "add", "-q", "--detach", "scratchpad/wt-a", "HEAD")
    (main / "changed").write_text("new")
    (main / "removed").unlink()
    (main / "tests").mkdir()
    (main / "tests/test_new.py").write_text("t")
    (main / "build/mkw.ini").write_text("fps = 60")
    (main / "build/big").write_text("ignored")

    spec = importlib.util.spec_from_file_location("wt_py", SOURCE)
    assert spec and spec.loader
    wt_py = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "wt_py", wt_py)
    spec.loader.exec_module(wt_py)
    monkeypatch.setattr(wt_py, "ROOT", main)
    monkeypatch.chdir(main)
    monkeypatch.setattr(wt_py, "out", lambda *c, cwd=main, **_: subprocess.run(c, cwd=cwd, check=True, capture_output=True, text=True).stdout)

    assert wt_py.sync("a") == 0
    wt = main / "scratchpad/wt-a"
    assert (wt / "changed").read_text() == "new" and (wt / "same").read_text() == "old"
    assert not (wt / "removed").exists()
    assert (wt / "tests/test_new.py").exists() and (wt / "build/mkw.ini").read_text() == "fps = 60"
    assert not (wt / "build/big").exists()


def test_a_worktrees_copy_finds_the_main_checkout(tmp_path: Path) -> None:
    main, copy = tmp_path / "main", tmp_path / "main/scratchpad/wt-a/tools/build/wt.py"
    main.mkdir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "x")
    git(main, "worktree", "add", "-q", "--detach", "scratchpad/wt-a", "HEAD")
    copy.parent.mkdir(parents=True)
    copy.write_text(SOURCE.read_text(encoding="utf-8"), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("wt_copy", copy)
    assert spec and spec.loader
    wt_copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wt_copy)
    assert wt_copy.ROOT == main.resolve()
