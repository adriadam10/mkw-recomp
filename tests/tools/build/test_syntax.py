"""tools/build/syntax.py: the flags it keeps of a compile command, and which command a file takes.

Usage: uv run pytest tests/tools/build/test_syntax.py
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

import toolmod

ROOT = Path(__file__).resolve().parents[3]
syntax = toolmod.load(ROOT / "tools/build/syntax.py")


def test_flags_drop_input_and_outputs_and_move_the_includes() -> None:
    command = "ccache clang -O2 -I/m/runtime/cpu -MMD -MF a.d -c /m/runtime/a.c -o a.o".split()
    assert syntax.flags(command, "/m/runtime/a.c", Path("/m"), Path("/w")) == ["clang", "-O2", "-I/w/runtime/cpu"]


def test_the_includes_move_with_windows_paths() -> None:
    main, tree = PureWindowsPath("C:/m"), PureWindowsPath("C:/w")   # red in the CI's Windows job only (27/12/2026)
    command = ["clang", "-IC:/m/runtime/cpu", "-IC:\\m\\runtime\\cpu"]
    assert syntax.flags(command, "a.c", main, tree) == ["clang", "-IC:/w/runtime/cpu", "-IC:\\w\\runtime\\cpu"]


def test_which_command_a_file_takes(tmp_path: Path) -> None:
    for name, text in {"runtime/x/a.c": "", "runtime/y/b.c": '#include "z.h"\n'}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    known = {"runtime/x/a.c": ["A"], "runtime/y/b.c": ["B"]}
    assert syntax.unit("runtime/x/a.c", known, tmp_path) == ("runtime/x/a.c", ["A"])
    assert syntax.unit("runtime/x/new.c", known, tmp_path) == ("runtime/x/new.c", ["A"])
    assert syntax.unit("runtime/x/z.h", known, tmp_path) == ("runtime/y/b.c", ["B"])
    assert syntax.unit("runtime/x/lonely.h", known, tmp_path) is None
    assert syntax.unit("runtime/q/new.c", known, tmp_path) is None
