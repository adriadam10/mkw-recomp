"""What a pass without a barrier remembers of the textures it samples (runtime/gfx/vk/exec/vk_exec_passhz.c,
MKW_PASS_HAZARDS), cut from the source.
- ph_sample: over random draws, barriers and full lists it answers and leaves the same lists as the plain scan of every
  range sampled since the barrier, which it only makes for a range it has not placed yet.
- ph_period: over random passes, clears, barriers and stores, a replay that does not ask again about a texture noted in
  the same period decides and lists as one that asks at every draw. That holds because a texture the open pass renders
  itself is not noted: the next pass may begin without a barrier.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_passhz.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_passhz.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct Img *VkImage;
typedef struct VkExec VkExec;
typedef int VkCommandBuffer;
typedef struct { VkImage image; uint32_t l0, l1, a0, a1, bound; } PhRange;
#include "state.inc"
static uint64_t ph_period = 1;
static int meets(const PhRange *a, const PhRange *b) {
    return a->image == b->image && a->l0 < b->l1 && b->l0 < a->l1 && a->a0 < b->a1 && b->a0 < a->a1;
}
#include "sample.inc"

static PhRange w[PH_W], r[PH_R];   // the reference: the same lists, always scanned
static int nr, dirty, bound_r;
static int plain(const PhRange *s) {
    if (!s->image) return 0;
    for (int i = 0; i < P->w0; i++) if (meets(s, &w[i])) return 1;
    if (s->bound && P->bound_w)
        for (int i = 0; i < P->w0; i++) if (w[i].bound && w[i].image != s->image) return 1;
    if (dirty) return 0;   // the list is full: the next pass gets its barrier unread, so nothing more is kept
    for (int i = nr; i--;)
        if (r[i].image == s->image && r[i].l0 <= s->l0 && r[i].l1 >= s->l1 && r[i].a0 <= s->a0 && r[i].a1 >= s->a1) return 0;
    if (nr == PH_R) dirty = 1;
    else r[nr++] = *s;
    bound_r |= s->bound;
    return 0;
}
static uint64_t x = 88172645463325252ull;
static unsigned rnd(unsigned n) { return x ^= x << 13, x ^= x >> 7, x ^= x << 17, (unsigned)(x >> 20) % n; }

int main(int argc, char **argv) {
    (void)argc;
    unsigned images = (unsigned)atoi(argv[1]);
    P = calloc(1, sizeof *P);
    int hits = 0, fulls = 0;
    for (int n = 0; n < 400000; n++) {
        if (!rnd(3000)) {   // a barrier, then the targets of a pass: seen keeps its places from before
            fulls += dirty;
            P->nr = nr = 0, P->dirty = 0, dirty = 0, P->bound_r = 0, bound_r = 0, P->bound_w = 0;
            P->w0 = (int)rnd(4);
            for (int i = 0; i < P->w0; i++) {
                w[i] = P->w[i] = (PhRange){(VkImage)(uintptr_t)(0x1000 + 0x40 * rnd(images)), 0, 1, 0, 1, !rnd(8)};
                P->bound_w |= (uint8_t)w[i].bound;
            }
        }
        unsigned l = rnd(3), a = rnd(3);
        PhRange s = {rnd(200) ? (VkImage)(uintptr_t)(0x1000 + 0x40 * rnd(images)) : NULL, l, l + 1 + rnd(3), a, a + 1 + rnd(2), !rnd(50)};
        uint64_t noted;
        int g = ph_sample(&s, &noted), e = plain(&s);
        hits += g;
        if (g != e || P->nr != nr || P->dirty != dirty || P->bound_r != bound_r || memcmp(P->r, r, sizeof *r * (size_t)nr))
            return printf("differs at %d\n", n), 1;
    }
    printf("same hits %d fulls %d\n", hits > 0, fulls > 0);
    return 0;
}
"""


@pytest.mark.parametrize(("images", "want"), [(5, "same hits 1 fulls 0"), (900, "same hits 1 fulls 1")])
def test_the_answers_and_lists_are_the_plain_scans(tmp_path: Path, images: int, want: str) -> None:
    cuts = {
        "state.inc": srccut.between(SOURCE, "#define PH_W 48", "_Thread_local uint32_t ph_gen"),
        "sample.inc": "".join(srccut.function(SOURCE, f"{f}(") for f in ("static int covers", "static int written", "int ph_sample")),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts), str(images))
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stderr


FRAMES_HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct Img *VkImage;
typedef int VkCommandBuffer;
#define VK_NULL_HANDLE 0
typedef struct { VkImage image; uint32_t l0, l1, a0, a1, bound; } PhRange;
typedef struct { int bound; } VkTexImage;
typedef struct { VkImage image; uint32_t level, base_layer, layers; int is3d; const VkTexImage *img; } VkExecTarget;
typedef struct { VkCommandBuffer cb; int recorded, barrier_at, in_pass; uint32_t pass_ncolor; VkExecTarget color[8], depth; } VkExec;
static const char *mode;
static int block = 1;   // MKW_PASS_HAZARDS=ab: whether this is a B block
static const char *cfg_get(const char *name) { (void)name; return mode; }
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return !strcmp(mode, "ab") ? 2 : 1; }
#define RT_KNOB_SPECIAL 6
#define RT_KNOB_ON(m) ((m) == 2 ? block : (m))
#define rt_log(...) ((void)0)
#define rt_fatal(...) abort()
#include "passhz.inc"

#define IMAGES 14
#define TEXTURES 40
static VkTexImage image[IMAGES];
static PhRange tex[TEXTURES];
static uint64_t noted[TEXTURES];
static uint64_t x = 88172645463325252ull;
static unsigned rnd(unsigned n) { return x ^= x << 13, x ^= x >> 7, x ^= x << 17, (unsigned)(x >> 20) % n; }

static struct Side { typeof(P) p; uint64_t period; VkExec ex; } side[2];   // 0 remembers what it noted, 1 asks at every draw
static uint64_t asks[2];
static int s;
#define EX (&side[s].ex)
static void turn(int to) { side[s].p = P, side[s].period = ph_period, s = to, P = side[s].p, ph_period = side[s].period; }

// What vk_exec.c does with the answers.
static void barrier(void) { if (EX->barrier_at != EX->recorded) EX->barrier_at = ++EX->recorded, ph_barrier(EX); }
static int pass_begin(void) {
    int fresh = EX->barrier_at == EX->recorded, out = ph_pass_begin(EX, fresh);
    if (!fresh && !out) EX->barrier_at = ++EX->recorded;
    EX->recorded++, EX->in_pass = 1;
    return out;
}
static void pass_end(void) { if (EX->in_pass) EX->recorded++, EX->in_pass = 0, ph_pass_end(EX); }
static int clear(const VkExecTarget *t) {
    int out = ph_clear(EX, t->image, t->level, t->base_layer, t->layers, t->img->bound);
    if (out != 1) barrier();
    EX->recorded++, ph_cleared(EX, t->image, t->level, t->base_layer, t->layers, t->img->bound);
    return out;
}
// ph_draw's loop (vk_exec_draw.c) over a draw's textures
static int draw(const int *t, int n, int store) {
    int restarts = 0;
    for (int round = 0; round < 2; round++) {
        int hit = 0;
        for (int i = 0; i < n; i++) {
            uint64_t none;
            if (s == 0 && noted[t[i]] == ph_period) continue;
            asks[s]++, hit |= ph_sample(&tex[t[i]], s ? &none : &noted[t[i]]);
        }
        if (store) hit |= ph_stores();
        if (!hit || !ph_conflict()) break;
        pass_end(), pass_begin(), restarts++;
    }
    ph_drew();
    return restarts;
}
#define BOTH(what) do { long r_[2]; for (int k_ = 0; k_ < 2; k_++) turn(k_), r_[k_] = (what); \
    if (r_[0] != r_[1] || differ()) return printf("%s differs at step %d: %ld and %ld\n", #what, step, r_[0], r_[1]), 1; } while (0)
// Field by field: a PhRange ends in 4 bytes of padding, which gcc leaves as they were.
static int ranges_differ(const PhRange *a, const PhRange *b, int n) {
    for (int i = 0; i < n; i++)
        if (a[i].image != b[i].image || a[i].l0 != b[i].l0 || a[i].l1 != b[i].l1 || a[i].a0 != b[i].a0 || a[i].a1 != b[i].a1 ||
            a[i].bound != b[i].bound)
            return 1;
    return 0;
}
static int differ(void) {
    turn(0), turn(1);
    typeof(P) a = side[0].p, b = side[1].p;
    return a->nw != b->nw || a->nr != b->nr || a->w0 != b->w0 || a->dirty != b->dirty || a->force != b->force ||
           a->elided != b->elided || a->bound_w != b->bound_w || a->bound_r != b->bound_r || a->key != b->key ||
           a->at != b->at || ranges_differ(a->w, b->w, a->nw) || ranges_differ(a->r, b->r, a->nr) ||
           side[0].ex.recorded != side[1].ex.recorded || side[0].ex.barrier_at != side[1].ex.barrier_at;
}
static VkExecTarget some_target(void) {
    unsigned i = rnd(IMAGES);
    return (VkExecTarget){(VkImage)(uintptr_t)(0x1000 + 0x40 * i), rnd(3), rnd(3), 1 + rnd(2), !rnd(20), &image[i]};
}

int main(int argc, char **argv) {
    (void)argc, mode = argv[1];
    for (int i = 0; i < IMAGES; i++) image[i].bound = i < 3;   // three images over a physical pool
    for (int i = 0; i < TEXTURES; i++) {
        unsigned im = rnd(IMAGES), l = rnd(3), a = rnd(3);
        tex[i] = (PhRange){i ? (VkImage)(uintptr_t)(0x1000 + 0x40 * im) : NULL, l, l + 1 + rnd(2), a, a + 1 + rnd(2), (uint32_t)image[im].bound};
    }
    int step = 0;
    long restarts = 0, left_out = 0;
    for (int k = 0; k < 2; k++) turn(k), ph_period = 1, side[k].ex = (VkExec){.cb = 1, .barrier_at = -1}, barrier();
    for (; step < 60000; step++) {
        if (!rnd(40)) block = !block;
        unsigned what = rnd(20);
        if (what < 2) {   // a clear or two
            VkExecTarget t = some_target();
            BOTH(clear(&t));
        } else if (what == 2) {
            BOTH((barrier(), 0));
        } else if (what == 3) {   // a dispatch, a copy: nothing the passes follow
            BOTH((EX->recorded++, 0));
        } else if (what == 4 && !rnd(20)) {
            BOTH((ph_new_cb(), EX->cb++, EX->recorded = 0, EX->barrier_at = -1, 0));
        } else {
            uint32_t n = 1 + rnd(3);
            for (uint32_t i = 0; i < n; i++) side[0].ex.color[i] = side[1].ex.color[i] = some_target();
            side[0].ex.pass_ncolor = side[1].ex.pass_ncolor = n;
            BOTH(pass_begin());
            left_out += P->elided;
            for (int d = (int)rnd(30); d--;) {
                int t[4], nt = 1 + (int)rnd(4), store = !rnd(60);
                unsigned few = rnd(3) ? 8 : TEXTURES;   // mostly the same textures again
                for (int i = 0; i < nt; i++) t[i] = (int)rnd(few);
                long r = 0;
                BOTH(r = draw(t, nt, store));
                restarts += r;
            }
            BOTH((pass_end(), 0));
        }
    }
    fprintf(stderr, "%ld passes without a barrier, %ld restarts, asked %llu and %llu times\n", left_out, restarts,
            (unsigned long long)asks[0], (unsigned long long)asks[1]);
    printf("same; passes without a barrier %d, restarts %d, asked half as often %d\n", left_out > 0, restarts > 0,
           asks[0] * 2 < asks[1]);
    return 0;
}
"""


@pytest.mark.parametrize("mode", ["1", "census", "ab"])
def test_a_texture_noted_in_a_period_need_not_be_asked_again(tmp_path: Path, mode: str) -> None:
    cut = srccut.between(SOURCE, "#define PH_W 48", "void ph_log(void) {")
    cut += srccut.between(SOURCE, "static int meets(", "void ph_cleared(") + srccut.function(SOURCE, "void ph_cleared(")
    r = srccut.run(srccut.build(tmp_path, FRAMES_HARNESS, {"passhz.inc": cut}), mode)
    restarts = int(mode != "census")
    want = f"same; passes without a barrier 1, restarts {restarts}, asked half as often 1"
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stdout + r.stderr
