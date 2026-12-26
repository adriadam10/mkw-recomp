"""A spill leaves no write mark (runtime/core/memory/memory_spill.c, built with the real write watch of
runtime/platform/linux_mem.c).

Why: dropping a page takes its write protection with it, and a resetting scan that asks for the protection alone
(MKW_WW_FAST, Linux 6.10+) reported every spilled page as written. The texture checks then read the textures in use back
from the file, and the next sweep spilled them again: ~50 MiB every 5 s in the players' logs of 0.1.26 and 0.1.27.
Linux only.

Usage: uv run pytest tests/runtime/core/memory/test_memory_spill.py
"""

import subprocess
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/memory/memory_spill.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "cfg.h"
#include "host.h"
#include "memory_int.h"

#define PG 0x1000ull
#define BASE 0x100000000ull
#define NP 512ull

struct PlatFile { FILE *f; };
void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
void alt_stack(void) {}
uint64_t plat_now_ns(void) { return 0; }
PlatMutex frz_lock;
uint8_t *trapped;
int watched(uint64_t a, uint64_t n) { (void)a, (void)n; return 1; }
int mem_trap_init(void) { return trapped || (trapped = calloc(RT_ADDRESS_LIMIT / PG, 1)); }
void mem_thaw_regions_locked(uint64_t a, uint64_t n) { (void)a, (void)n; }
int mem_marks_pending(uint64_t a, uint64_t n) { uint64_t p; return plat_mem_written(a, n, &p, 1, 0) != 0; }
const RtGuestLayout *mem_layout(void) { static RtGuestLayout l; l.heap.base = BASE; return &l; }
const char *cfg_get(const char *k) { (void)k; return NULL; }
int rt_knob(const char *k, const char *d) { (void)k; return atoi(d); }
void rt_log(const char *f, ...) { (void)f; }
void rt_fatal(const char *f, ...) { va_list a; va_start(a, f); vprintf(f, a); exit(3); }
int plat_exe_path(char *b, size_t n) { snprintf(b, n, "/tmp/x"); return 1; }
PlatFile *plat_file_scratch(const char *d) { (void)d; static PlatFile f; f.f = tmpfile(); return f.f ? &f : NULL; }
int64_t plat_file_fs_free(PlatFile *f) { (void)f; return 1ll << 50; }
int64_t plat_file_pread(PlatFile *f, void *b, uint32_t n, uint64_t o) { return pread(fileno(f->f), b, n, (off_t)o); }
int64_t plat_file_pwrite(PlatFile *f, const void *b, uint32_t n, uint64_t o) { return pwrite(fileno(f->f), b, n, (off_t)o); }

static uint64_t pages[NP];
int main(void) {
    if (!plat_mem_reserve(BASE, NP * PG, 1) || !plat_mem_commit(BASE, NP * PG)) return puts("no reservation here"), 1;
    if (plat_mem_written(BASE, PG, pages, 1, 0) == UINT64_MAX) return puts("skip"), 0;
    uint8_t *b = (uint8_t *)(uintptr_t)BASE;
    for (uint64_t i = 0; i < NP; i++) b[i * PG + 9] = (uint8_t)(i % 5);   // one in five stays all zero
    for (int round = 0; round < 2; round++) {
        plat_mem_written(BASE, NP * PG, pages, NP, 1);
        printf("spilled %llu", (unsigned long long)(mem_spill(BASE, BASE + NP * PG) / PG));
        printf(" marked %llu", (unsigned long long)plat_mem_written(BASE, NP * PG, pages, NP, 1));
        for (uint64_t i = 0; i < NP; i++)
            if (trapped[(BASE + i * PG) / PG] == 4) mem_spill_fill_locked(BASE + i * PG, 1);
        printf(" after the fill %llu", (unsigned long long)plat_mem_written(BASE, NP * PG, pages, NP, 1));
        uint64_t bad = 0;
        for (uint64_t i = 0; i < NP; i++) bad += b[i * PG + 9] != i % 5;
        b[7 * PG] = (uint8_t)(round + 1);   // a write after it is still seen
        printf(" bad %llu then written %llu\n", (unsigned long long)bad,
               (unsigned long long)plat_mem_written(BASE, NP * PG, pages, NP, 1));
    }
    return 0;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the spill is Linux only")
@pytest.mark.parametrize("fast", ["1", "0"])
def test_a_spill_leaves_no_write_mark(tmp_path: Path, fast: str) -> None:
    (tmp_path / "t.c").write_text(HARNESS, encoding="utf-8")
    dirs = ("runtime", "runtime/core/base", "runtime/core/memory", "runtime/cpu", "runtime/platform")
    inc = [f"-I{ROOT / d}" for d in dirs]
    subprocess.run(
        [srccut.project_clang(tmp_path), "-O1", "-std=gnu11", *inc, str(tmp_path / "t.c"), str(SOURCE),
         str(ROOT / "runtime/platform/linux_mem.c"), str(ROOT / "runtime/platform/linux_share.c"),
         "-lm", "-o", str(tmp_path / "t")],
        check=True,
    )  # fmt: skip
    r = subprocess.run([str(tmp_path / "t")], capture_output=True, text=True, timeout=60, env={"MKW_WW_FAST": fast})
    assert r.returncode == 0, r.stdout + r.stderr
    if r.stdout.strip() == "skip":
        pytest.skip("no write watch on this kernel")
    line = "spilled 512 marked 0 after the fill 0 bad 0 then written 1"
    assert r.stdout.splitlines() == [line, line]
