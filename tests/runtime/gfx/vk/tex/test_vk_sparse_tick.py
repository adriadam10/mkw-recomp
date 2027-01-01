"""The terrain arrays kept under the tile cap while the game runs (runtime/gfx/vk/tex/vk_sparse.c vk_sparse_tick), cut
from the real source with the submissions and the slots scripted: near the cap the views start a level below at once,
that level's tiles go once nothing in flight samples it, and the tiles refused meanwhile are asked for again.

Why: two players in a rally filled the 1280 MiB of a 6 GB card, and the road, trees and grass came out black (#1535).

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_tick.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_sparse.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define PAGE 65536
typedef struct { int none; } VkCtx;
typedef struct { int none; } Slot;
typedef struct SparseImg {
    uint64_t addr, size;
    uint32_t w, h, layers, nlev, nblk, blk0[4];
    Slot **bound;
    int refused;
    struct SparseImg *next;
} SparseImg;
static const char *knob;
static const char *cfg_get(const char *key) { (void)key; return knob; }
static uint64_t budget(void) { return 64ull * PAGE; }   // 64 tiles
static uint32_t vk_default_sparse_drop(uint64_t mib) { (void)mib; return 0; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
typedef int PlatMutex;
static PlatMutex sp_lock;
static void plat_mutex_lock(PlatMutex *m) { if ((*m)++) exit(5); }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static VkCtx *vk_ctx(void) { return NULL; }
static uint64_t issued;
static uint64_t vk_sync_issued(void) { return issued; }
static int64_t n_slots;
static int nfills, n_refused, dying, walks, no_memory;
static void fills_drain(void) {}
static void mark_dirty(SparseImg *s, size_t i) { (void)s, (void)i; }
static void slot_unref(Slot *sl) { (void)sl; dying++; }

// Two layers of a level of 16 x 4 blocks, one of 16, one of 4
static Slot one, *blocks[2 * 84];
static SparseImg img = {.size = PAGE, .w = 8192, .h = 8192, .layers = 2, .nlev = 3, .nblk = 84,
                        .blk0 = {0, 64, 80}, .bound = blocks};
static SparseImg *images = &img;
static uint32_t vk_sparse_drop(uint32_t w, uint32_t h, uint32_t levels);
static void bind_range(VkCtx *c, SparseImg *s, uint64_t lo, uint64_t hi) {   // the game maps every block
    (void)c, (void)lo, (void)hi;
    walks++;
    for (uint32_t i = 0; i < s->layers * s->nblk; i++) {
        if (s->bound[i] || i % s->nblk < s->blk0[vk_sparse_drop(s->w, s->h, s->nlev)]) continue;
        if (n_slots < 64 && !no_memory) s->bound[i] = &one, n_slots++;
        else if (!s->refused) s->refused = 1, n_refused++;
    }
}
#include "tick.c"

static int level(int l) {   // tiles of a level
    static const int first[4] = {0, 64, 80, 84};
    int n = 0;
    for (int i = 0; i < 168; i++) n += img.bound[i] && i % 84 >= first[l] && i % 84 < first[l + 1];
    return n;
}
static void show(const char *when) {
    printf("%s: from level %u, tiles %d %d %d;", when, (unsigned)vk_sparse_drop(8192, 8192, 3), level(0), level(1), level(2));
}
static void run(int n) {   // submissions: the GPU is past an unbind by the next
    while (n--) n_slots -= dying, dying = 0, issued++, vk_sparse_tick();
}

int main(int argc, char **argv) {
    (void)argc;
    knob = argv[2][0] ? argv[2] : NULL;
    if (argv[1][0] == 'u') {   // under the line
        for (int i = 0; i < 20; i++) img.bound[64 + i] = &one, n_slots++;
        run(100), show("under");
    } else if (argv[1][0] == 'e') {   // other textures' tiles fill the cap before any view asked for the levels
        n_slots = 64, run(1), printf("given up %d;", (int)more_drop);
    } else if (argv[1][0] == 'm') {   // refused with room under the cap: the memory itself is full
        for (int i = 0; i < 168; i++) if (i % 84 >= 80) img.bound[i] = &one, n_slots++;
        no_memory = 1, img.refused = n_refused = 1;
        run(4000), printf("walks %s;", walks < 12 ? "few" : "many");
        no_memory = 0, run(8000), show("room");
    } else {
        bind_range(NULL, &img, 0, 0), show("full");
        run(1), show("at once"), run(200), show("later");
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = srccut.between(SOURCE, "#define DROP_SIDE", "\n") + "\n"
    body += srccut.between(SOURCE, "#define DROP_MAX", "static uint32_t drop_levels(void) {")
    body += srccut.function(SOURCE, "static uint32_t drop_levels(void) {")
    body += "static " + srccut.function(SOURCE, "uint32_t vk_sparse_drop(uint32_t w, uint32_t h, uint32_t levels) {")
    body += srccut.between(SOURCE, "#define DROP_WAIT", "void vk_sparse_tick(void) {")
    body += srccut.function(SOURCE, "void vk_sparse_tick(void) {")
    return srccut.build(tmp_path_factory.mktemp("sparse_tick"), HARNESS, {"tick.c": body})


def play(exe: Path, script: str, knob: str = "") -> str:
    r = srccut.run(exe, script, knob)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_under_the_line_nothing_goes(exe: Path) -> None:
    assert play(exe, "under") == "under: from level 0, tiles 0 16 4;"


def test_a_full_cap_gives_up_the_top_level_and_binds_what_was_refused(exe: Path) -> None:
    assert play(exe, "full") == (
        "full: from level 0, tiles 64 0 0;"  # the coarser levels found no room: black at any distance
        "at once: from level 1, tiles 64 0 0;"  # still sampled by what the GPU is running
        "later: from level 1, tiles 0 32 8;"
    )


def test_a_level_count_set_by_hand_stays(exe: Path) -> None:
    assert play(exe, "full", "0").endswith("later: from level 0, tiles 64 0 0;")


@pytest.mark.parametrize(("knob", "given_up"), [("", 1), ("0", 0), ("1", 0), ("2", 0)])
def test_a_count_set_by_hand_stays_when_the_cap_fills_before_it_is_read(exe: Path, knob: str, given_up: int) -> None:
    assert play(exe, "early", knob) == f"given up {given_up};"


def test_with_no_memory_left_the_tries_grow_apart(exe: Path) -> None:
    assert play(exe, "memory") == "walks few;room: from level 1, tiles 0 32 8;"
