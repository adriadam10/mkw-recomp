"""plat_thread_affinity in runtime/platform/win32.c, cut from the real source and run with Win32's own calls (Windows,
or llvm-mingw and Wine): a thread goes to some processors, says where it was, and goes back.

- the previous mask is the process's processors for a thread that had selected none, else its last selection.
- under Wine the game gets past its first call: GetThreadSelectedCpuSets is not in Wine's kernel32, and the package
  ended there with exception 0x80000100 from 0.1.22 to 0.1.29 (#1473). There the last selection is not known, and the
  process's processors stand for it.

Usage: uv run pytest tests/runtime/platform/test_win32_affinity.py
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

import srccut
import winenv

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32.c"
MINGW = ROOT / "build/win/llvm-mingw/bin/x86_64-w64-mingw32-clang"

HARNESS = r"""
#define _WIN32_WINNT 0x0A00
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <windows.h>

typedef struct { HANDLE h; } PlatThread;

#include "affinity.inc"

int main(void) {
    uint64_t proc = process_mask(), one = proc & -proc;
    int known = GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetThreadSelectedCpuSets") != NULL;
    printf("first %d\n", plat_thread_affinity(NULL, one) == proc);
    printf("last %d\n", plat_thread_affinity(NULL, proc) == (known ? one : proc));
    printf("back %d\n", plat_thread_affinity(NULL, proc) == proc);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    wine = shutil.which("wine")
    if os.name != "nt" and not (MINGW.exists() and wine):
        pytest.skip("Win32 calls: Windows, or llvm-mingw (tools/build/windeps.py) and Wine")
    heads = (
        "static SYSTEM_CPU_SET_INFORMATION *cpu_sets_read(",
        "static ULONG cpu_set_ids(",
        "static uint64_t thread_set_mask(",
        "static uint64_t process_mask(",
        "uint64_t plat_thread_affinity(",
    )
    exe = srccut.build(tmp_path_factory.mktemp("affinity"), HARNESS,
                       {"affinity.inc": "".join(srccut.function(SOURCE, h) for h in heads)},
                       cc=None if os.name == "nt" else str(MINGW))  # fmt: skip
    env = dict(os.environ) if os.name == "nt" else {**os.environ, **winenv.wine_env()}
    cmd = [str(exe)] if os.name == "nt" else [str(wine), str(exe)]
    # Wine's first process can start services that inherit a capture pipe: a file does not wait for them
    with tempfile.TemporaryFile() as f:
        p = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
        f.seek(0)
        text = f.read().decode().replace("\r\n", "\n")
    assert p.returncode == 0, text
    return dict(line.split(" ", 1) for line in text.splitlines())


def test_a_thread_says_where_it_was(out: dict[str, str]) -> None:
    assert out == {"first": "1", "last": "1", "back": "1"}
