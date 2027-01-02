"""tools/runner/need.py, the out-of-game gate, on a scratch git repository: MKW_RUN_NEED is required and read, a
change that only touches the back end goes to a replay unless the run confirms one newer than it, and the tests that
cite a changed file run first."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/runner"))
import need  # noqa: E402

AGENT = {"CLAUDECODE": "1"}


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for f in ("runtime/gfx/vk/a.c", "runtime/core/memory/memory.c", "tests/runtime/test_mem.py"):
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text("int x;\n")
    (root / "tests/runtime/test_mem.py").write_text('SOURCE = "runtime/core/memory/memory.c"\n')
    git(root, "init", "-q")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    (root / "build/run").mkdir(parents=True)
    old = time.time() - 100
    for p in root.rglob("*"):
        if p.is_file():
            os.utime(p, (old, old))
    last = root / "build/run/before.json"  # an earlier run, after the base and before the edits
    last.write_text("{}")
    os.utime(last, (old + 50, old + 50))
    return root


def touch(root: Path, f: str) -> None:
    (root / f).write_text((root / f).read_text() + "int y;\n")


def check(root: Path, env: dict[str, str], **kw: object) -> list[str]:
    return need.refusals({**AGENT, **env}, root / "build/run", "now", root=root, **kw)


def test_nothing_asked_by_hand(repo: Path) -> None:
    assert need.refusals({}, repo / "build/run", root=repo) == []


@pytest.mark.parametrize("value", [None, "", "fast: because", "cpu:", "cpu: short"])
def test_need_is_required_and_named(repo: Path, value: str | None) -> None:
    env = {} if value is None else {"MKW_RUN_NEED": value}
    no = check(repo, env)
    assert len(no) == 1 and "MKW_RUN_NEED" in no[0] and "confirm:" in no[0]


def test_back_end_only_change_goes_to_a_replay(repo: Path) -> None:
    touch(repo, "runtime/gfx/vk/a.c")
    no = check(repo, {"MKW_RUN_NEED": "perf: the whole frame end to end"})
    assert len(no) == 1 and "replay.sh" in no[0] and "runtime/gfx/vk/a.c" in no[0]


def test_a_run_elsewhere_counts_by_its_start(repo: Path) -> None:
    """A Windows run leaves NAME.started here, no NAME.json (25/12/2026: refused after every back-end commit)."""
    touch(repo, "runtime/gfx/vk/a.c")
    (repo / "build/run/wpt4.started").touch()
    assert check(repo, {"MKW_RUN_NEED": "perf: the whole frame end to end"}) == []


def test_confirm_needs_a_replay_newer_than_the_change(repo: Path) -> None:
    touch(repo, "runtime/gfx/vk/a.c")
    env = {"MKW_RUN_NEED": "confirm: the replay of race showed the fix"}
    assert "no replay is newer" in check(repo, env)[0]
    log = repo / "build/cap/race/t1/serial.log"
    log.parent.mkdir(parents=True)
    log.write_text("ok\n")
    assert check(repo, env) == []


def test_capture_needs_mkw_capture(repo: Path) -> None:
    touch(repo, "runtime/gfx/vk/a.c")
    env = {"MKW_RUN_NEED": "capture: a new race capture for the fix"}
    assert "MKW_CAPTURE" in check(repo, env)[0]
    assert check(repo, {**env, "MKW_CAPTURE": "build/cap/x"}) == []


def test_edits_tested_by_the_last_run_are_not_new(repo: Path) -> None:
    assert need.changed(repo, time.time()) == []
    touch(repo, "runtime/gfx/vk/a.c")
    assert need.changed(repo, time.time() - 10) == ["runtime/gfx/vk/a.c"]


def test_cpu_change_runs_the_tests_citing_it(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    touch(repo, "runtime/core/memory/memory.c")
    ran: list[list[str]] = []
    monkeypatch.setattr(need, "run_tests", lambda root, tests: ran.append(tests) or "1 failed")
    no = check(repo, {"MKW_RUN_NEED": "cpu: page marks from the lifted stores"})
    assert ran == [["tests/runtime/test_mem.py"]]
    assert len(no) == 1 and "test_mem.py" in no[0] and "1 failed" in no[0]
    monkeypatch.setattr(need, "run_tests", lambda root, tests: None)
    assert check(repo, {"MKW_RUN_NEED": "cpu: page marks from the lifted stores"}) == []


def test_what_stays_after_its_block_is_not_timed_inside_a_race(repo: Path) -> None:
    timed = {"MKW_RUN_NEED": "perf: a whole frame with the game ahead"}
    said = check(repo, {**timed, "MKW_GAME_AHEAD": "ab"})
    assert len(said) == 1 and "pairs.py" in said[0]
    assert check(repo, {**timed, "MKW_GAME_AHEAD": "1"}) == []
    assert check(repo, {**timed, "MKW_LONG_PRIO": "ab"}) == []
    # its picture, side by side, is another question
    assert check(repo, {"MKW_RUN_NEED": "screen: the picture of both sides in motion", "MKW_GAME_AHEAD": "ab"}) == []


def test_fake_runtime_reads_the_need_only(repo: Path) -> None:
    touch(repo, "runtime/gfx/vk/a.c")
    assert check(repo, {"MKW_RUN_NEED": "perf: the whole frame end to end"}, checks=False) == []


def test_a_new_date_on_the_same_content_is_no_change(repo: Path) -> None:
    """A checkout or an undone edit dates the file anew (25/12/2026: a load refused for win32.c as it was)."""
    env = {"MKW_RUN_NEED": "perf: the whole frame end to end"}
    assert check(repo, env) == []  # the run whose sources are kept
    os.utime(repo / "runtime/gfx/vk/a.c")
    assert check(repo, env) == []
    touch(repo, "runtime/gfx/vk/a.c")
    assert "replay.sh" in check(repo, env)[0]
    assert "replay.sh" in check(repo, env)[0]  # a refused run keeps nothing
    assert need.last_run_time(repo / "build/run", "now") < time.time() - 40  # its note of the sources is not a run


def test_the_sources_are_the_binarys(tmp_path: Path) -> None:
    wt = tmp_path / "scratchpad/wt-a"
    for d in ("runtime", "recomp", "build"):
        (wt / d).mkdir(parents=True)
    assert need.tree_of(wt / "build/mkw") == wt.resolve()
    assert need.tree_of(tmp_path / "setup/mkw") == need.ROOT and need.tree_of(need.ROOT / "build/mkw") == need.ROOT
