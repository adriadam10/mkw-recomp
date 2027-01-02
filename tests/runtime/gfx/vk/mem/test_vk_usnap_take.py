"""The submit-time take of runtime/gfx/vk/mem/vk_usnap_take.c (MKW_USNAP_AT_SUBMIT), cut from the real source over a
scripted guest memory and submissions whose handles name their uniform ranges:

- the take merges a submission's overlapping and touching ranges and keeps their bytes as the submit found them: a
  range the game rewrites afterwards still reads the old bytes, and one the take did not cover (or that spans the gap
  between two of its ranges) reads NULL, guest memory as before.
- each take travels with its own submission (9fbe69fc, #982): handed to the recording with vk_usnap_take_use, it is
  the one usnap_take_pop gives for that submission even when the queue order recorded the submissions in another
  order than they were submitted; a take that is not that submission's (another first handle or count) is left out,
  and a second pop finds nothing.
- MKW_USNAP_CMP_X: a storage range bound by many draws is copied and compared once (0.07x speed when it was not); what
  the game rewrites before the recording and between it and the fence is told apart, without the GPU's own writes.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_usnap_take.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_usnap_take.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct op_hdr op_hdr;
typedef struct { uint64_t lo, hi; } Rng;
typedef struct { Rng *r; int n, cap; } RngVec;
typedef struct UsnapTake UsnapTake;
#define MAX_RANGE (256u << 10)
#define RT_KNOB_ON(m) (m)
static int logged;
static int say;
static void rt_log(const char *f, ...) {
    logged++;
    if (!say) return;
    va_list v;
    printf("log%d ", logged);
    va_start(v, f), vprintf(f, v), va_end(v);
    puts("");
}
static struct { uint64_t frames; } gfx_counters;
static void (*fence_fn)(void *);
static void *fence_arg;
static void vk_completion_add(uint64_t f, void (*fn)(void *), void *a) { (void)f; fence_fn = fn, fence_arg = a; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static int rt_knob(const char *k, const char *d) { (void)k; (void)d; return 1; }
static const char *cfg_get(const char *k) { return strcmp(k, "MKW_USNAP_CMP_X") ? NULL : "1"; }
static int plat_inc32(volatile int32_t *p) { return ++*p; }

static uint8_t guest[0x10000];
static void mem_copy_out(void *dst, uint64_t a, uint64_t n) { memcpy(dst, guest + a, n); }

// a submission's handle h names its ranges: uniform blocks (ubo) and storage bindings (ssbo)
static const Rng ubo[3][4] = {{{0}}, {{0x100, 0x200}, {0x180, 0x300}, {0x500, 0x600}, {0x400, 0x500}},
                              {{0x800, 0x900}}};
static const Rng ssbo[3][4] = {{{0}}, {{0x2000, 0x2100}, {0x2000, 0x2100}, {0x2000, 0x2100}, {0x3000, 0x3080}},
                               {{0}}};
static const op_hdr *nvn_op_first(uint64_t h) { return (const op_hdr *)(uintptr_t)h; }
static void usnap_collect(RngVec *v, const op_hdr *h, int depth) {
    (void)depth;
    for (int i = 0; i < 4; i++) {
        Rng r = ubo[(uintptr_t)h][i];
        if (!r.hi) continue;
        if (v->n == v->cap) v->r = realloc(v->r, sizeof *v->r * (size_t)(v->cap = v->cap ? v->cap * 2 : 16));
        v->r[v->n++] = r;
    }
}
static int by_lo(const void *a, const void *b) {
    const Rng *x = a, *y = b;
    return x->lo < y->lo ? -1 : x->lo > y->lo;
}
static void usnap_sort(RngVec *v) { qsort(v->r, (size_t)v->n, sizeof *v->r, by_lo); }

#include "take.inc"

static void x_collect(XRng **v, int *n, int *cap, const op_hdr *h, int depth) {
    (void)depth;
    for (int i = 0; i < 4; i++) {
        Rng r = ssbo[(uintptr_t)h][i];
        if (r.hi) xr_add(v, n, cap, r.lo, r.hi - r.lo, 0);
    }
}

static void show(const char *k, const UsnapTake *t, uint64_t lo, uint64_t hi) {
    const uint8_t *b = t ? usnap_take_bytes(t, lo, hi) : NULL;
    printf("%s %s\n", k, b ? (const char *)b : "NULL");
}

static int gpu_wrote(uint64_t lo, uint64_t hi) { return lo < 0x3080 && hi > 0x3000; }

static void compare(void) {   // storage 0x2000 and 0x3000; the GPU writes the second one
    uint64_t a[2] = {1, 0};
    say = 1;
    for (int round = 0; round < 3; round++) {   // rewritten before the recording, after it, only by the GPU
        UsnapTake *t = vk_usnap_take(a, 2);
        if (round == 0) guest[0x2010] ^= 1;
        usnap_take_cmp_extra(t);
        usnap_take_free(t);
        usnap_take_cmp_fence(7, gpu_wrote);
        if (round == 1) guest[0x2020] ^= 1, guest[0x2021] ^= 1;
        if (round == 2) guest[0x3000] ^= 1;
        fence_fn(fence_arg);
        gfx_counters.frames++;
    }
    say = 0;
}

int main(void) {
    compare();
    logged = 0;
    strcpy((char *)guest + 0x100, "old-a");
    strcpy((char *)guest + 0x480, "old-b");
    strcpy((char *)guest + 0x800, "old-c");
    uint64_t a[2] = {1, 0}, b[1] = {2};
    UsnapTake *ta = vk_usnap_take(a, 2);
    UsnapTake *tb = vk_usnap_take(b, 1);
    strcpy((char *)guest + 0x100, "new-a");   // the game writes the next frame before the recording
    strcpy((char *)guest + 0x480, "new-b");
    strcpy((char *)guest + 0x800, "new-c");
    printf("ranges %d extra %d\n", ta->nrng, ta->nxr);
    // the queue order records b before a: each recording gets its own submission's take
    vk_usnap_take_use(tb);
    UsnapTake *pb = usnap_take_pop(b, 1);
    show("b", pb, 0x800, 0x806);
    vk_usnap_take_use(ta);
    UsnapTake *pa = usnap_take_pop(a, 2);
    show("a", pa, 0x100, 0x106);
    show("a2", pa, 0x480, 0x486);
    show("touching", pa, 0x400, 0x600);
    show("gap", pa, 0x2f0, 0x410);
    show("outside", pa, 0x700, 0x710);
    printf("again %s\n", usnap_take_pop(a, 2) ? "take" : "NULL");
    // a take handed to another submission's recording
    vk_usnap_take_use(vk_usnap_take(b, 1));
    UsnapTake *po = usnap_take_pop(a, 2);
    printf("other %s logged %d\n", po ? "take" : "NULL", logged);
    vk_usnap_take_use(vk_usnap_take(a, 2));
    printf("count %s\n", usnap_take_pop(a, 1) ? "take" : "NULL");
    usnap_take_free(pa), usnap_take_free(pb);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    cut = srccut.between(SOURCE, "typedef struct { uint64_t lo, hi, off; int kind; } XRng;", "static int mode(")
    cut += "void usnap_take_free(UsnapTake *t);\n"
    cut += "static void x_collect(XRng **v, int *n, int *cap, const op_hdr *h, int depth);\n"
    cut += srccut.between(SOURCE, "typedef struct { uint64_t at;", "// Bytes of guest memory")
    cut += srccut.between(SOURCE, "typedef struct { uint64_t nr[3]", "static void xc_add(")
    cut += srccut.between(SOURCE, "typedef struct { XRng *xr;", "void usnap_take_cmp_extra(")
    cut += "".join(
        srccut.function(SOURCE, head)
        for head in (
            "static int mode(",
            "void *vk_usnap_take(",
            "static void xr_add(",
            "static int xr_cmp(",
            "static void take_extra(UsnapTake *t, const uint64_t *handles, int n) {",
            "static uint64_t xr_diff(",
            "static void xc_add(",
            "static void xc_log(",
            "void usnap_take_cmp_extra(",
            "static void fence_cmp(",
            "void usnap_take_cmp_fence(",
            "void vk_usnap_take_use(",
            "UsnapTake *usnap_take_pop(",
            "const uint8_t *usnap_take_bytes(",
            "void usnap_take_free(",
        )  # fmt: skip
    )
    exe = srccut.build(tmp_path_factory.mktemp("take"), HARNESS, {"take.inc": cut})
    out = srccut.output(exe)
    return dict(line.split(" ", 1) for line in out.splitlines())


def test_ranges_merge_and_keep_the_submits_bytes(out: dict[str, str]) -> None:
    assert out["ranges"].startswith("2 ")  # 0x100-0x300 and 0x400-0x600
    assert out["a"] == "old-a" and out["a2"] == "old-b"
    assert out["touching"] == ""  # 0x400-0x500 and 0x500-0x600 merged: taken whole (zeros there)
    assert out["gap"] == "NULL" and out["outside"] == "NULL"


def test_each_take_goes_with_its_own_submission(out: dict[str, str]) -> None:
    assert out["b"] == "old-c"  # 9fbe69fc, #982: recorded before a, still its own bytes
    assert out["again"] == "NULL"
    assert out["other"] == "NULL logged 1"
    assert out["count"] == "NULL"


def test_a_storage_range_bound_many_times_is_copied_once(out: dict[str, str]) -> None:
    assert out["ranges"] == "2 extra 2"


def test_rewrites_before_and_after_the_recording_are_told_apart(out: dict[str, str]) -> None:
    logs = [v for k, v in out.items() if k.startswith("log")]
    assert len(logs) == 2  # the third round's only change is the GPU's own write
    assert logs[1].startswith("vk_usnap: f1 cmp x: storage 1 of 1 ranges") and "(2 bytes) between the" in logs[1]
    assert logs[0].startswith("vk_usnap: f0 cmp x: storage 1 of 2 ranges") and "(1 bytes) since the submit" in logs[0]
    assert logs[0].endswith(" s0x2000+0x100(1 @0x10 00000000>00000001)")
