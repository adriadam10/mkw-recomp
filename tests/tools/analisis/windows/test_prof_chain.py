"""tools/analisis/windows/prof_chain.py on a small dump, with llvm's tools faked: only the threads inside the function
asked for, the running ones first, and main+0x addresses taken as the game's function names.

Usage: uv run pytest tests/tools/analisis/windows/test_prof_chain.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from test_prof_win_slow import DUMP, tools  # noqa: F401

import prof_chain  # noqa: E402  (test_prof_win_slow puts tools/analisis/windows in sys.path)


def report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    dump = tmp_path / "p.prof.f1403"
    dump.write_text(DUMP, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["prof_chain.py", str(dump), "--bin-dir", str(tmp_path), *args])
    prof_chain.main()


@pytest.mark.usefixtures("tools")
def test_only_the_threads_inside_the_function(tmp_path, monkeypatch, capsys) -> None:
    report(tmp_path, monkeypatch, "--in", "main+0x1100")
    out = capsys.readouterr().out.splitlines()
    assert out == ["thread 12: 2 of 2 samples, 2 running", "     2 f_7000001100 < f_7000001200"]
    report(tmp_path, monkeypatch, "--in", "f_7000001200")
    heads = [line.split(":")[0] for line in capsys.readouterr().out.splitlines() if line.startswith("thread")]
    assert heads == ["thread 12", "thread 11", "thread 10"]


@pytest.mark.usefixtures("tools")
def test_a_function_nobody_is_in(tmp_path, monkeypatch) -> None:
    with pytest.raises(SystemExit, match="f_7000009999"):
        report(tmp_path, monkeypatch, "--in", "main+0x9999")
