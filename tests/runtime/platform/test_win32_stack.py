"""A thread's stack that cannot grow for lack of memory (runtime/platform/win32_stack.c), against the real Win32: a job
limits what the process may commit and the rest is taken first, so the stack's next page is refused as with a full page
file. Memory that comes back lets the thread go on; memory that does not ends in the crash report after 5 s, with a line
saying why; a stack really used up goes to the report at once; and without the handler the first case ends the process.
Each runs with the stack ending at several places of its last page: with little of it left some machines could not even
report the exception (setup-windows of c4e7219f), which SetThreadStackGuarantee makes room for.

Usage: uv run pytest tests/runtime/platform/test_win32_stack.py
"""

from __future__ import annotations

import os
from pathlib import Path
import platform
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Wine does not keep a job's memory limit")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = (ROOT / "tests/runtime/platform/test_win32_stack.c").read_text(encoding="utf-8")
    flags = ("-O1", "-std=gnu11", f"-I{ROOT / 'runtime/platform'}")
    return srccut.build(tmp_path_factory.mktemp("win32_stack"), source, {}, flags=flags)


HOST = platform.processor()  # in a failure's message: the exception's record of the registers depends on it


def run(exe: Path, mode: str, offset: int = 16) -> tuple[int, list[str]]:
    r = subprocess.run([str(exe), mode, str(offset)], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout.splitlines()


def test_without_the_handler_the_process_ends(exe: Path) -> None:
    code, out = run(exe, "without")
    assert code != 0 and "done" not in out, (code, out, HOST)


@pytest.mark.parametrize("offset", [16, 1200, 2400, 3600])
def test_the_thread_goes_on_when_memory_comes_back(exe: Path, offset: int) -> None:
    code, out = run(exe, "gives", offset)
    assert code == 0 and out[-1] == "done", (hex(code), out, HOST)
    assert "out of memory for a thread's stack for" in out[1]


def test_no_memory_for_5_s_is_said_before_the_report(exe: Path) -> None:
    code, out = run(exe, "never")
    assert code == 71 and out[-1] == "report stack overflow", (hex(code), out, HOST)
    assert "out of memory for 5000 ms" in out[1] and "KiB of it unused" in out[1]


@pytest.mark.parametrize("offset", [16, 2400])
def test_a_stack_used_up_is_reported_at_once(exe: Path, offset: int) -> None:
    code, out = run(exe, "endless", offset)
    assert (code, out) == (71, ["start", "report stack overflow"]), (hex(code), HOST)
