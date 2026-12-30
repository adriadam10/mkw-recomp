"""The search for pending GPU writes over a range (runtime/gfx/vk/mem/vk_mem_wback.c spend_next, MKW_SPEND_BOX), cut from the
real source with spend_oldest, spend_remove and spend_take_locked: over random ranges noted and written back, small ones
side by side as Rainbow Road's, large ones over them and addresses past the 512-byte steps' end, each answer is the plain
loop's: the next index whose bytes overlap, from any start. "bench" times both on ~850 ranges of 4 KiB.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_wback_next.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

WBACK = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/mem/vk_mem_wback.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
typedef struct { uint64_t lo, hi, fence, part; void *pool; uint8_t *mbase, *base; void *lazy; uint8_t merge; uint64_t pad[4]; } SRange;
static SRange *spend, *snew;
static int nspend, cspend, nsnew, csnew, n_want, n_mbase, knob = 1;
#define rt_knob(name, def) knob
#define RT_KNOB_ON(k) ((k) & 1)
static void lazy_free(void *l) { (void)l; }
static void vk_mem_grow(void **arr, int *cap, size_t elem) {
    size_t old = (size_t)*cap * elem;
    *cap = *cap ? *cap * 2 : 16;
    if (!(*arr = realloc(*arr, (size_t)*cap * elem))) abort();
    memset((uint8_t *)*arr + old, 0xa5, (size_t)*cap * elem - old);
}
int spend_next(int i, uint64_t a, uint64_t b);
#include "next.inc"
static uint64_t x = 88172645463325252ull;
static uint64_t rnd(uint64_t n) { x ^= x << 13, x ^= x >> 7, x ^= x << 17; return x % n; }
static int plain(int i, uint64_t a, uint64_t b) {
    for (; i < nspend; i++)
        if (spend[i].lo < b && spend[i].hi > a) return i;
    return nspend;
}
static void note(uint64_t lo, uint64_t n, uint64_t fence) {
    if (nsnew == csnew) vk_mem_grow((void **)&snew, &csnew, sizeof *snew);
    snew[nsnew++] = (SRange){.lo = lo, .hi = lo + n, .fence = fence, .merge = 1};
}
static uint64_t base(void) {
    static const uint64_t at[] = {0x4200000000ull, 0x7ffffff000ull, 0xfffffff0000ull, (uint64_t)INT32_MAX << 9, UINT64_MAX / 2};
    return at[rnd(5)] + rnd(1 << 20);
}
int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "tail")) {
        for (int i = 0; i <= 256; i++) {   // a partial box at first allocation and again after the table grows
            note(4096u * (uint64_t)(i + 1), 512, 1);
            spend_take_locked();
            const SBox *s = &sbox[i / 16];
            for (int k = i % 16 + 1; k < 16; k++) if (s->lo[k] || s->hi[k]) return 1;
            if (spend_next(0, 4096, 4097) != 0) return 2;   // earlier entries survive growth
        }
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "bench")) {
        for (int i = 0; i < 850; i++) note(0x4200000000ull + (uint64_t)i * 4096, 4096, 1);
        spend_take_locked();
        for (int on = 0; on < 2; on++) {
            spend_box = on;
            struct timespec s, e;
            uint64_t sum = 0;
            clock_gettime(CLOCK_MONOTONIC, &s);
            for (int r = 0; r < 200; r++)
                for (int i = 0; i < nspend; i++) {
                    int j = spend_next(0, spend[i].lo, spend[i].hi);
                    sum += (uint64_t)(j == i ? spend_next(i + 1, spend[i].lo, spend[i].hi) : j);
                }
            clock_gettime(CLOCK_MONOTONIC, &e);
            printf("box %d: %.3f ms for 850 ranges (%llu)\n", on, ((double)(e.tv_sec - s.tv_sec) * 1e3 + (double)(e.tv_nsec - s.tv_nsec) / 1e6) / 200,
                   (unsigned long long)sum);
        }
        return 0;
    }
    int checks = 0, found = 0;
    for (int round = 0; round < 3000; round++) {
        uint64_t at = base();
        for (uint64_t k = rnd(12); k; k--) {
            uint64_t n = rnd(4) ? 1 + rnd(5000) : 1 + rnd(1 << 21);
            note(at, n, (uint64_t)round);
            at += rnd(3) ? n : rnd(100000);
        }
        spend_take_locked();
        while (nspend > 70 || (nspend && !rnd(3))) {
            int i = (int)rnd((uint64_t)nspend);
            uint64_t lo = spend[i].lo, hi = spend[i].hi;
            int n = nspend;
            spend_remove(lo, hi);
            if (nspend != n - 1) return printf("removed %d\n", n - nspend), 1;
        }
        for (int q = 0; q < 20 && nspend; q++) {
            const SRange *e = &spend[rnd((uint64_t)nspend)];
            uint64_t a = rnd(3) ? e->lo + rnd(3) - 1 : base(), b = rnd(3) ? e->hi + rnd(3) - 1 : a + 1 + rnd(9000);
            int i = rnd(2) ? 0 : (int)rnd((uint64_t)nspend + 1), want = plain(i, a, b), got = spend_next(i, a, b);
            if (got != want) return printf("from %d [%#llx, %#llx): %d, not %d\n", i, (unsigned long long)a, (unsigned long long)b, got, want), 1;
            checks++, found += want < nspend;
        }
    }
    printf("checks %d, with an overlap %s\n", checks > 10000, found > 3000 && found < checks ? "some" : "too few");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(WBACK, "// The oldest pending write of [lo, hi)", "void spend_take(void) {")
    cut = cut.replace("__atomic_store_n(&nsnew, 0, __ATOMIC_RELEASE);", "nsnew = 0;")
    return srccut.build(tmp_path_factory.mktemp("next"), HARNESS, {"next.inc": cut}, flags=("-std=gnu11", "-O2", "-Wall"))


def test_every_answer_is_the_plain_loops(exe: Path) -> None:
    r = srccut.run(exe)
    assert (r.returncode, r.stdout.strip()) == (0, "checks 1, with an overlap some")


def test_unused_lanes_are_initialized_on_growth(exe: Path) -> None:
    assert srccut.run(exe, "tail").returncode == 0


def test_bench_runs(exe: Path) -> None:
    out = srccut.run(exe, "bench").stdout.splitlines()
    assert len(out) == 2 and out[0].split("(")[1] == out[1].split("(")[1]  # the same indices either way
