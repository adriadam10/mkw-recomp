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

pytest_plugins = ["pytester"]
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
    monkeypatch.setattr(buildcache, "TEMP", "\0")  # the folders here stand for the repo's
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


def test_a_command_of_several_sources_sees_a_change_in_any_header(tmp_path: Path, compiled: list[int]) -> None:
    """The compiler's own list has only the last source's headers."""
    (tmp_path / "a.c").write_text('#include "a.h"\nint a(void) { return A; }\n')
    (tmp_path / "a.h").write_text("#define A 1\n")

    def made(name: str) -> str:
        (top := tmp_path / name).mkdir()
        (top / "main.c").write_text('#include <stdio.h>\nint a(void);\nint main(void) { printf("%d", a()); return 0; }\n')
        return srccut.run(buildcache.build([srccut.compiler(), tmp_path / "a.c", top / "main.c"], top / "t.exe")).stdout

    assert made("1") == made("2") == "1"
    assert len(compiled) == 1
    (tmp_path / "a.h").write_text("#define A 7\n")
    assert made("3") == "7"
    assert len(compiled) == 2


def test_an_object_and_a_warning_are_part_of_what_is_kept(tmp_path: Path, compiled: list[int]) -> None:
    for name, value in (("1", 1), ("2", 1), ("3", 5)):
        (top := tmp_path / name).mkdir()
        (top / "a.c").write_text(f"int a(void) {{ return {value}; int unused; }}\n")
        r = buildcache.compiled([srccut.compiler(), "-Wunused-variable", "-c", top / "a.c"], top / "a.o", top)
        assert r.returncode == 0 and "unused" in r.stderr
        (top / "main.c").write_text("int a(void);\nint main(void) { return a(); }\n")
        buildcache.build([srccut.compiler(), "-c", top / "main.c"], top / "main.o")
        assert srccut.run(buildcache.build([srccut.compiler(), top / "main.o", top / "a.o"], top / "t.exe")).returncode == value
    assert len(compiled) == 5  # three of the first, one more a.o and its link


def test_a_command_with_a_folder_of_another_run_keeps_nothing(tmp_path: Path, compiled: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(buildcache, "TEMP", str(tmp_path))
    (top := tmp_path / "t").mkdir()
    (top / "main.c").write_text("int main(void) { return 0; }\n")
    buildcache.build([srccut.compiler(), f"-I{tmp_path / 'stubs'}", top / "main.c"], top / "t.exe")
    assert not (tmp_path / "programs").exists()


def test_the_compiler_says_its_version_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []
    monkeypatch.setattr(buildcache.subprocess, "run", lambda cmd, **_: asked.append(cmd) or subprocess.CompletedProcess(cmd, 0, b"9"))
    for test in "ab":
        monkeypatch.setenv("PYTEST_CURRENT_TEST", test)
        assert buildcache.version(["a compiler of this test"]) == b"9"
    assert len(asked) == 1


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


@pytest.mark.parametrize("workers", ["0", "2"])
def test_the_run_says_what_it_took_and_what_it_compiled(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, workers: str) -> None:
    """From pytest-xdist's workers too; in the CI, with the slowest builds by name."""
    monkeypatch.setenv("PYTHONPATH", str(Path(buildcache.__file__).parent))
    monkeypatch.setenv("CI", "1")
    pytester.makepyfile(
        "import buildcache\ndef test_a():\n    buildcache.note('taken', 0)\ndef test_b():\n    buildcache.note('built', 0)\n")
    out = pytester.runpytest_subprocess("-p", "buildcache", "-p", "no:cacheprovider", "-n", workers).stdout.str()
    assert "what the tests compile: 1 taken (" in out and ", 1 built (" in out and ", 0 not kept (0 s)" in out
    assert "s built: test_the_run_says_what_it_took_and_what_it_compiled.py::test_b" in out
    assert "::test_a\n" not in out


def test_what_cannot_be_checked_is_not_kept_and_is_said(tmp_path: Path, compiled: list[int], monkeypatch: pytest.MonkeyPatch) -> None:
    """A header that cannot be read had no digest, equal to no digest the next time: an old program was taken for ever."""
    (tmp_path / "value.h").write_text("#define VALUE 10\n")
    read, done = buildcache.deps, []
    monkeypatch.setattr(buildcache, "deps", lambda f: [*read(f), "gone.h"])
    monkeypatch.setattr(buildcache, "DONE", done)
    assert _build(tmp_path, "a") == "11"
    (tmp_path / "value.h").write_text("#define VALUE 20\n")
    assert _build(tmp_path, "b") == "21"
    assert [how for how, _, _ in done] == ["not kept"] * 2 and done[0][2].endswith("cannot read gone.h")


def test_several_sources_with_a_library_and_strict_warnings_are_kept(tmp_path: Path, compiled: list[int]) -> None:
    """clang refuses -lm with -Werror where nothing is linked: test_fma_vec.py's program was compiled every run."""
    (tmp_path / "a.c").write_text("int a(void) { return 3; }\n")
    for name in "xy":
        (top := tmp_path / name).mkdir()
        (top / "main.c").write_text("int a(void);\nint main(void) { return a(); }\n")
        lib = [] if os.name == "nt" else ["-lm"]
        buildcache.build([srccut.clang(), "-Wall", "-Werror", tmp_path / "a.c", top / "main.c", *lib], top / "t.exe")
    assert len(compiled) == 1
