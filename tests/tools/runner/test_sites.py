"""tools/runner/sites.py: a run of a tree with a code patch that origin/main does not have counts who calls the patched
function, and says so at its end: how often and from where, or that it never ran.

Usage: uv run pytest tests/tools/runner/test_sites.py
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import subprocess

import pytest

import report
import sites
from paths import Run

BASE = 0x7000004000
OLD = "site lan main 1010 391e127f 391e1274   # as it was\n"


def git(where: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=where, check=True, capture_output=True)


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tree of 1.9.0 with a pushed patch and two that are not; functions at 0x1000, 0x2000, 0x3000 and 0x9000 (sdk)."""
    t = tmp_path / "tree"
    (t / "recomp").mkdir(parents=True)
    (tmp_path / "1.9.0").mkdir()
    (t / "game").symlink_to(tmp_path / "1.9.0")
    (t / ".gitignore").write_text("game\n")
    patches = t / "recomp/patches-mkw-190.txt"
    patches.write_text(OLD)
    git(tmp_path, "init", "-q", "-b", "main", str(t))
    git(t, "add", ".")
    git(t, "commit", "-qm", "x")
    git(t, "update-ref", "refs/remotes/origin/main", "HEAD")
    patches.write_text(OLD + "site keepinfo main 2014 94000001 94000002\n")
    git(t, "commit", "-qam", "not pushed")
    patches.write_text(patches.read_text() + "site keepinfo main 3018 94000001 94000002\nset keepinfo on\n")
    db = tmp_path / "bindb.sqlite"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE module (name TEXT, base INT, size INT)")
        c.execute("CREATE TABLE func (addr INT)")
        c.executemany("INSERT INTO module VALUES (?, ?, ?)", [("main", BASE, 0x8000), ("sdk", BASE + 0x8000, 0x8000)])
        c.executemany("INSERT INTO func VALUES (?)", [(BASE + a,) for a in (0x1000, 0x2000, 0x3000, 0x9000)])
    c.close()
    monkeypatch.setattr(sites, "version_files", lambda _n: (db, t / "game"))
    monkeypatch.delenv("MKW_GAME", raising=False)
    return t


def test_only_the_sites_main_lacks(tree: Path) -> None:
    assert sites.version_of(tree, {}) == 190
    assert sites.new_sites(tree, 190) == [("keepinfo", 0x2014), ("keepinfo", 0x3018)]
    assert sites.new_sites(tree, 100) == []


def test_the_run_says_who_called_them(tree: Path, tmp_path: Path) -> None:
    run, env = Run("r", tmp_path), {}
    found = sites.prepare(run, tree, env)
    lst = Path(env["MKW_FN_CENSUS"])
    assert lst.read_text() == "main+0x2000 callers\nmain+0x3000 callers\n"
    assert "no census came out" in sites.calls(run, found)[0]
    Path(f"{lst}.out").write_text("# function\nmain+0x2000\t7\t5\t1\t9\t600\nmain+0x3000\t0\t0\t0\t0\t600\n")
    Path(f"{lst}.callers").write_text("# function\nmain+0x2000\t4\t4\t1\t9\t0x1010 0x3004\nmain+0x2000\t1\t1\t1\t9\t0x1020\n"
                                      "main+0x2000\t2\t2\t1\t9\t0x9010\n")  # fmt: skip
    first, second = sites.calls(run, found)
    assert first == "new patch keepinfo main+0x2014, in main+0x2000: 7 calls on 5 frames, from main+0x1000 (5), sdk+0x1000 (2)"
    assert "main+0x3018" in second and "NEVER CALLED" in second
    run.log.write_text("")
    doc = report.write(run, {"name": "r", "sites": found}, outcome="exit")
    assert doc["site_calls"] == [first, second] and f"  {first}" in report.lines(doc)


@pytest.mark.parametrize("env", [{"MKW_FN_CENSUS": "mine"}, {"MKW_AB": "10"}, {"MKW_RUN_SITES": "0"}])
def test_a_run_with_its_own_question_is_left_alone(tree: Path, tmp_path: Path, env: dict[str, str]) -> None:
    before = dict(env)
    assert sites.prepare(Run("r", tmp_path), tree, env) == [] and env == before
