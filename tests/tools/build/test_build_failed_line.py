"""A failed build's last line says so with its first error (tools/build/build.py run_ninja), whatever cuts the output.

Usage: uv run pytest tests/tools/build/test_build_failed_line.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
build = toolmod.load(ROOT / "tools/build/build.py", "build_py")


def ninja(body: str) -> list[str]:
    return [sys.executable, "-c", body]


def test_the_first_error_is_the_last_line(capsys: pytest.CaptureFixture[str]) -> None:
    code = build.run_ninja(ninja("print('FAILED: a.o'); print('a.c:3:1: error: no x'); print('b.c:9:1: error: y'); exit(1)"))
    lines = capsys.readouterr().out.splitlines()
    assert code == 1 and lines[-1] == "BUILD FAILED (1): a.c:3:1: error: no x"
    assert "FAILED: a.o" in lines


def test_a_good_build_adds_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    assert build.run_ninja(ninja("print('[1/1] link mkw')")) == 0
    assert capsys.readouterr().out == "[1/1] link mkw\n"
