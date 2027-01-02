"""The private-memory census of runtime/platform/win32_census.c (MKW_PRIV_LOG), cut from the real source and built
against the real Win32 (natively in the Windows CI, with llvm-mingw and Wine on Linux). It found the 1.8.0 leak of
recordings without control memory (57151073, #961 #967 #467) by saying where private memory grows:

- an allocation committed between two walks is "new", at its own base and with its size, among the largest;
- one that commits more pages is "grown" by what it added, and a released one counts as gone;
- of what is committed, what nothing touched is out of RAM, allocation by allocation;
- the busy blocks of the process heap are binned by size, with their change since the last walk;
- a buffer too small for the line still ends in a NUL and the length is cap - 1.

Usage: uv run pytest tests/runtime/platform/test_win32_census.py
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import pytest

import srccut
import winenv

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32_census.c"
MINGW = ROOT / "build/win/llvm-mingw/bin/x86_64-w64-mingw32-clang"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <psapi.h>
#undef small   // the Windows SDK's rpcndr.h makes it char; llvm-mingw's headers, which the game builds with, do not

static uint64_t plat_now_ns(void) { return 0; }
#include "census.inc"

static char line[1 << 16];

int main(void) {
    plat_private_census(line, sizeof line);
    char *a = VirtualAlloc(NULL, 64u << 20, MEM_RESERVE, PAGE_READWRITE);
    VirtualAlloc(a, 8u << 20, MEM_COMMIT, PAGE_READWRITE);
    memset(a, 1, 2u << 20);
    void *blk = HeapAlloc(GetProcessHeap(), 0, 3u << 20);
    plat_private_census(line, sizeof line);
    printf("base %#llx\nA %s\n", (unsigned long long)(uintptr_t)a, line);
    VirtualAlloc(a + (8u << 20), 4u << 20, MEM_COMMIT, PAGE_READWRITE);
    plat_private_census(line, sizeof line);
    printf("B %s\n", line);
    VirtualFree(a, 0, MEM_RELEASE);
    HeapFree(GetProcessHeap(), 0, blk);
    plat_private_census(line, sizeof line);
    printf("C %s\n", line);
    char tiny[24];
    memset(tiny, 'x', sizeof tiny);
    size_t n = plat_private_census(tiny, sizeof tiny);
    printf("tiny %zu %d\n", n, (int)strlen(tiny));
    return 0;
}
"""


@pytest.fixture(scope="module")
def runner() -> list[str]:
    if os.name == "nt":
        return []
    if not (MINGW.exists() and shutil.which("wine")):
        pytest.skip("Win32 calls: Windows, or llvm-mingw (tools/build/windeps.py) and Wine")
    return [shutil.which("wine") or "wine"]


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory, runner: list[str]) -> dict[str, str]:
    cut = "".join(
        srccut.function(SOURCE, head)
        for head in (
            "void plat_heap_stats(",
            "static void heap_blocks(",
            "static int by_base(",
            "static int by_bytes_desc(",
            "static int by_out_desc(",
            "static uint64_t region_ram(",
            "static Alloc *walk(",
            "static int put(",
            "size_t plat_private_census(",
        )  # fmt: skip
    )
    decls = srccut.between(SOURCE, "#define HB_N", "static void heap_blocks(")
    types = srccut.between(SOURCE, "typedef struct { uintptr_t base;", "static int by_base(")
    cut = decls + types + cut
    exe = srccut.build(tmp_path_factory.mktemp("census"), HARNESS, {"census.inc": cut},
                       cc=None if runner == [] else str(MINGW))  # fmt: skip
    env = dict(os.environ)
    if runner:
        env.update(winenv.wine_env())
    # Wine's first process can start services that inherit a capture pipe: a file does not wait for them
    with tempfile.TemporaryFile() as f:
        p = subprocess.run([*runner, str(exe)], env=env, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
        f.seek(0)
        assert p.returncode == 0
        text = f.read().decode().replace("\r\n", "\n")
    return dict(line.split(" ", 1) for line in text.splitlines())


def kib(text: str, pattern: str) -> int:
    m = re.search(pattern, text)
    assert m, f"{pattern!r} not in {text!r}"
    return int(m.group(1))


def test_a_new_allocation_is_named_with_its_base(out: dict[str, str]) -> None:
    a = out["A"]
    assert f"8192 KiB at {out['base']} (new, protect 0x4)" in a
    assert kib(a, r"(\d+) new allocations") >= 1 and kib(a, r"new allocations \+(\d+) KiB") >= 8192


def test_a_grown_one_counts_what_it_added_and_a_released_one_is_gone(out: dict[str, str]) -> None:
    assert f"+4096 KiB at {out['base']} (grown, protect 0x4)" in out["B"]
    assert kib(out["B"], r"grown \+(\d+) KiB") >= 4096
    assert kib(out["C"], r"gone or shrunk (\d+) KiB") >= 12288


def test_what_nothing_touched_is_out_of_ram(out: dict[str, str]) -> None:
    # 2 MiB touched; under Wine a transparent huge page may bring in up to 2 more, by where the allocation fell
    assert 4096 <= kib(out["A"], rf" (\d+) of 8192 KiB at {out['base']}") <= 6144
    assert 8192 <= kib(out["B"], rf" (\d+) of 12288 KiB at {out['base']}") <= 10240
    assert out["base"] not in out["C"].split("most out of RAM:")[1]


def test_heap_blocks_by_size_and_their_change(out: dict[str, str]) -> None:
    assert re.search(r"heap blocks \(0 ms\): <64K \d+ \d+ MiB \(", out["A"])  # a change: a walk came before
    assert kib(out["A"], r" 2-4M (\d+) ") >= 1
    assert kib(out["C"], r" 2-4M \d+ \d+ MiB \((-?\d+),") <= -1


def test_a_short_buffer_is_cut_with_its_nul(out: dict[str, str]) -> None:
    assert out["tiny"] == "23 23"
