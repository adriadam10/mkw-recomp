"""runtime/core/diag/fncensus.c, the census of listed functions (MKW_FN_CENSUS), cut from the source and run without
the game:

- a function called on every frame counts one frame hit per frame, however many calls a frame makes;
- one called on a few frames counts those frames and its first and last; one never called prints 0;
- a call to a function outside the list counts nothing, and the file is written by fncensus_write;
- `callers` tells apart the chains of return addresses, and with an address counts only the calls that return to it.

Usage: uv run pytest tests/runtime/core/diag/test_fncensus.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/diag/fncensus.c"

HARNESS = r"""
#include <inttypes.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { const char *name; uint64_t base, size; } RtLoaded;
static struct { uint64_t frames; } gfx_counters;
static const char *list_path;
static const char *cfg_get(const char *n) { return strcmp(n, "MKW_FN_CENSUS") ? NULL : list_path; }
static RtLoaded mainmod = {"main", 0x7000000000ull, 0x4000000};
static const RtLoaded *ldr_module(int i) { (void)i; return &mainmod; }
static void rt_fnprof_set(int on) { (void)on; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { (void)f; exit(2); }
static int plat_file_replace(const char *a, const char *b) { return rename(a, b) == 0; }
typedef struct { uint64_t x[31]; } Cpu;
static Cpu cpu;
static const Cpu *kern_cpu(void) { return &cpu; }
#define LD64(a) (*(const uint64_t *)(uintptr_t)(a))
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { ++*m; }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
#include "fncensus.inc"
#define B 0x7000000000ull

int main(int argc, char **argv) {
    (void)argc;
    list_path = argv[1];
    fncensus_init();
    for (uint64_t fr = 1; fr <= 10; fr++) {
        gfx_counters.frames = fr;
        uint64_t rec[2][2] = {{(uint64_t)(uintptr_t)rec[1], B + 0x20}, {0, B + (fr & 1 ? 0x31 : 0x30)}};
        cpu.x[29] = (uint64_t)(uintptr_t)rec[0];
        fncensus_hit(B + 0x100, B + 0x10);   // every frame, three times
        fncensus_hit(B + 0x100, B + 0x10);
        fncensus_hit(B + 0x100, B + 0x14);
        if (fr == 3 || fr == 7) fncensus_hit(B + 0x200, B + 0x10);   // an event
        fncensus_hit(B + 0x300, B + 0x10);   // not listed
    }
    fncensus_write();
    return 0;
}
"""


def census(tmp_path: Path, listed: str) -> Path:
    src = SOURCE.read_text()
    cut = src[src.index("#define HSIZE") :]
    exe = srccut.build(tmp_path, HARNESS, {"fncensus.inc": cut})
    lst = tmp_path / "list.txt"
    lst.write_text(listed)
    r = srccut.run(exe, str(lst))
    assert r.returncode == 0, r.stderr
    return lst


def test_callers(tmp_path: Path) -> None:
    lst = census(tmp_path, "main+0x100 callers main+0x10\nmain+0x200 callers\n")
    rows = [line.split("\t") for line in Path(f"{lst}.callers").read_text().splitlines()[1:]]
    assert rows == [
        ["main+0x100", "10", "5", "1", "9", "0x10 0x20 0x31"],  # two calls a frame, on the odd frames
        ["main+0x100", "10", "5", "2", "10", "0x10 0x20 0x30"],  # none of the calls that return to 0x14
        ["main+0x200", "2", "2", "3", "7", "0x10 0x20 0x31"],
    ]


def test_calls_and_frames(tmp_path: Path) -> None:
    lst = census(tmp_path, "# candidates\nmain+0x100\tper step\nmain+0x200\nmain+0x400\n")
    assert not Path(f"{lst}.callers").exists()
    rows = {
        line.split("\t")[0]: line.split("\t")[1:]
        for line in (tmp_path / "list.txt.out").read_text().splitlines()
        if not line.startswith("#")
    }
    assert rows == {
        "main+0x100": ["30", "10", "1", "10", "10"],
        "main+0x200": ["2", "2", "3", "7", "10"],
        "main+0x400": ["0", "0", "0", "0", "10"],
    }
