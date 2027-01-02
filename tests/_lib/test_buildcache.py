"""buildcache.py, what the tests compile kept between runs: an equal build is taken instead of compiled, and a changed
header, flag, cut or harness, or a file the test wrote on its own, is always compiled again; the unused go after a week.

Usage: uv run pytest tests/_lib/test_buildcache.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time

import buildcache
import pytest
import srccut

HARNESS = '#include <stdio.h>\n#include "cut.inc"\n#include "value.h"\nint main(void) { printf("%d", cut() + VALUE); return 0; }\n'


@pytest.fixture
def compiled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[int]:
    """One entry a compile, with the cache in a folder of the test's own."""
    calls, run = [], subprocess.run

    def counted(cmd, *args, **kw):
        if "-o" in cmd:
            calls.append(1)
        return run(cmd, *args, **kw)

    monkeypatch.setattr(buildcache, "PROGRAMS", tmp_path / "programs")
    monkeypatch.setattr(buildcache.subprocess, "run", counted)
    return calls


def _build(top: Path, name: str, harness: str = HARNESS, cut: int = 1, flags: tuple[str, ...] = ()) -> str:
    """What the program prints, built in a folder of its own with value.h from top."""
    tmp = top / name
    tmp.mkdir()
    cuts = {"cut.inc": f"static int cut(void) {{ return {cut}; }}\n"}
    return srccut.run(srccut.build(tmp, harness, cuts, flags=("-std=gnu11", "-I", str(top), *flags))).stdout


def test_an_equal_build_is_taken_and_any_change_compiles(tmp_path: Path, compiled: list[int]) -> None:
    (tmp_path / "value.h").write_text("#define VALUE 10\n")
    assert _build(tmp_path, "a") == _build(tmp_path, "b") == "11"
    assert len(compiled) == 1
    assert _build(tmp_path, "cut", cut=2) == "12"
    assert _build(tmp_path, "harness", harness=HARNESS.replace("+ VALUE", "- VALUE")) == "-9"
    assert _build(tmp_path, "flag", flags=("-DVALUE2",)) == "11"
    assert len(compiled) == 4
    (tmp_path / "value.h").write_text("#define VALUE 200\n")
    assert _build(tmp_path, "header") == "201"
    assert len(compiled) == 5


def test_a_file_the_test_wrote_itself_is_never_taken_from_the_cache(tmp_path: Path, compiled: list[int]) -> None:
    for name, value in (("a", 10), ("b", 20)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "value.h").write_text(f"#define VALUE {value}\n")
        exe = srccut.build(tmp_path / name, HARNESS, {"cut.inc": "static int cut(void) { return 1; }\n"})
        assert srccut.run(exe).stdout == str(value + 1)
    assert len(compiled) == 2


def test_a_build_that_fails_fails_again(tmp_path: Path, compiled: list[int]) -> None:
    (tmp_path / "value.h").write_text("#error no\n")
    for name in ("a", "b"):
        with pytest.raises(AssertionError, match="build failed"):
            _build(tmp_path, name)
    assert len(compiled) == 2


def test_the_unused_go_after_a_week(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(buildcache, "PROGRAMS", tmp_path)
    monkeypatch.setattr(buildcache, "CACHE", tmp_path / "none")
    now = time.time()
    for name, days in (("old.exe", 8), ("old.json", 8), ("new.exe", 6)):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (now - days * 86400,) * 2)
    assert buildcache._prune(now) == 2
    assert [f.name for f in tmp_path.iterdir()] == ["new.exe"]
