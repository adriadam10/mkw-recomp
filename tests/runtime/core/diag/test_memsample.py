"""runtime/core/diag/memsample.c, the game's values followed over a run (MKW_MEM_SAMPLE), cut from the source and run
without the game:

- a value through a chain of pointers gives its mean, least, most and number of changes over 60 frames;
- a chain not built yet (a null pointer) says so instead of reading it, and is read once it is there;
- an entry that is not NAME=ADDR:TYPE stops the run with its text.

Usage: uv run pytest tests/runtime/core/diag/test_memsample.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/diag/memsample.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { const char *name; uint64_t base, size; } RtLoaded;
static uint64_t image[4];
static RtLoaded mainmod = {"main", 0, sizeof image};
static const RtLoaded *ldr_module(int i) { (void)i; return &mainmod; }
static const char *spec;
static const char *cfg_get(const char *n) { return strcmp(n, "MKW_MEM_SAMPLE") ? NULL : spec; }
static void rt_log(const char *f, ...) { va_list a; va_start(a, f); vprintf(f, a); va_end(a); putchar('\n'); }
static void rt_fatal(const char *f, ...) { va_list a; va_start(a, f); vprintf(f, a); va_end(a); exit(2); }
static int plat_mem_readable(uint64_t a, uint64_t n) { (void)n; return a >= 0x10000; }
#include "memsample.inc"

int main(int argc, char **argv) {
    (void)argc;
    spec = argv[1];
    mainmod.base = (uint64_t)(uintptr_t)image;
    static struct { float pad, load; int32_t mode; } obj;
    for (uint64_t fr = 1; fr <= 120; fr++) {
        if (fr == 61) image[1] = (uint64_t)(uintptr_t)&obj;
        obj.load = fr <= 90 ? 80.0f : 100.0f, obj.mode = -2;
        memsample_frame(fr);
    }
    return 0;
}
"""


def run(tmp_path: Path, spec: str) -> subprocess.CompletedProcess[str]:
    src = SOURCE.read_text()
    exe = srccut.build(tmp_path, HARNESS, {"memsample.inc": src[src.index("#define VALUES") :]})
    return subprocess.run([str(exe), spec], capture_output=True, text=True, check=False)


def test_values_through_pointers(tmp_path: Path) -> None:
    out = run(tmp_path, "load=main+0x8->0x4:f32;mode=main+0x8->0x8:i32").stdout.splitlines()
    assert out == [
        "memsample: frame 60: load not there; mode not there",
        "memsample: frame 120: load 90 (80 to 100, 2 changes); mode -2 (-2 to -2, 1 changes)",
    ]


def test_wrong_entry_stops(tmp_path: Path) -> None:
    r = run(tmp_path, "load=main+0x8->0x4")
    assert r.returncode == 2 and "load=main+0x8->0x4" in r.stdout
