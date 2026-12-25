"""The slow-frame report of tools/analisis/windows/prof_win.py on a small dump, with llvm's tools faked: the game's
functions named from mkwgame.dll's symbol table (it has no debug info: the symbolizer answers ??), the threads that run
before the ones that wait, and each thread's commonest chain of the game's functions.

Usage: uv run pytest tests/tools/analisis/windows/test_prof_win_slow.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools/analisis/windows"))
import prof_win  # noqa: E402

NM = "180001000 T f_7000001000\n180001100 t f_7000001100\n180002000 D data\n180001200 T f_7000001200\n"
DUMP = r"""mkw-prof 1
frame 1403 interval_ms 219.2
main 10 render 0 replay 0
module 1000000 10000 C:\mkw\mkwgame.dll
module 7000000 10000 C:\Windows\ntdll.dll
tstack 10 0.1 7000010 1001100 1001210
tstack 11 0.1 7000010 1001210
tstack 12 0.1 1001104 1001210
tstack 12 0.2 1001104 1001210
"""


@pytest.fixture
def tools(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(argv, input="", **_):
        tool = Path(argv[0]).name
        out = {"llvm-nm": NM, "llvm-objdump": "ImageBase  0000000180000000\n"}.get(tool)
        return subprocess.CompletedProcess(argv, 0, out if out else "??\n??:0\n" * len(input.split()), "")

    monkeypatch.setattr(prof_win.subprocess, "run", run)


def test_game_functions_are_named_from_the_symbol_table(tools: None) -> None:
    names = prof_win.symbolize(Path("mkwgame.dll"), [0x180001104, 0x180001100, 0x180001210])
    # 0x180001100 follows a call that does not return: it belongs to the function before
    assert names == {0x180001104: "f_7000001100", 0x180001100: "f_7000001000", 0x180001210: "f_7000001200"}


def test_threads_that_run_come_before_those_that_wait(
    tools: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dump = tmp_path / "p.prof.f1403"
    dump.write_text(DUMP, encoding="utf-8")
    prof_win.per_thread([dump], tmp_path, 3)
    out = capsys.readouterr().out
    heads = [line for line in out.splitlines() if line.startswith("thread")]
    assert [h.split()[1] for h in heads] == ["10", "12", "11"]
    assert heads[1].endswith("2 samples (2 per dump), 2 running")
    assert heads[2].endswith("0 running")
    assert "game 100.0%  f_7000001100 < f_7000001200" in out
