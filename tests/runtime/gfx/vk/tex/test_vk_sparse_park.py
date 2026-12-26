"""The tiles kept while no texture maps them (runtime/gfx/vk/tex/vk_sparse.c slot_get, slot_unref, slot_reap, park), cut
from the real source with the memory blocks, the fences and the cap scripted: MKW fills a terrain page through a small
texture, unmaps it and maps the page into the course's large one, and a fence in between must not empty it (#986).

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_park.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_sparse.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t VkBuffer, VkDeviceSize, VkDeviceMemory;
typedef void *VmaAllocation;
typedef struct { int none; } VkCtx;
typedef struct { uint64_t size; int fmt; uint32_t type_bits; VkDeviceSize slot_size; } SparseImg;
#define SMALL_SPARSE (4u << 20)
#include "types.c"

typedef struct { uint32_t klen; } nvn_hmap;   // a table of the few slots a script makes
static nvn_hmap slots = {sizeof(SlotKey)};
static struct { int n; } cap_pending;
#define HM 4096
static SlotKey hk[HM];
static Slot *hv[HM];
static int find(const SlotKey *k) {
    for (int i = 0; i < HM; i++)
        if (hv[i] && hk[i].pa == k->pa && hk[i].sub == k->sub && hk[i].fmt == k->fmt) return i;
    return -1;
}
static void *hm_get(const SlotKey *k) { int i = find(k); return i < 0 ? NULL : hv[i]; }
#define nvn_hm_get(m, k) ((void)(m), hm_get(k))
static void hm_put(const SlotKey *k, Slot *v) {
    for (int i = 0; i < HM; i++) if (!hv[i]) { hk[i] = *k, hv[i] = v; return; }
    exit(4);
}
#define nvn_hm_put(m, k, v) ((void)(m), hm_put(k, v))
#define nvn_hm_del(m, k) ((void)(m), hv[find(k)] = NULL)

typedef struct { VkBuffer buf; VkDeviceSize off, size; uint8_t *texels; } SlotFill;
static SlotFill *fills;
static int nfills, cfills, ndying, cdying, zeroed, keep, vram_full;
static SlotBlock *blocks;
static Slot **dying;
static int64_t n_slots, n_failed, n_blocks, n_over, n_written, n_free_vma, n_free_pool;
static uint64_t cap;
typedef struct { SlotBlock *b; uint32_t next, end; } Lane;
static int merge_on(void) { return 0; }
static uint64_t budget(void) { return cap; }
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return keep; }
#define RT_KNOB_ON(v) (v)
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static int sp_lock;
static void plat_mutex_lock(int *m) { ++*m; }
static void plat_mutex_unlock(int *m) { --*m; }
static void grow(void **a, int *c, size_t e) { *c = *c ? *c * 2 : 256, *a = realloc(*a, (size_t)*c * e); }
static SlotBlock *new_block(VkCtx *c, uint32_t types, VkDeviceSize size) {
    (void)c;
    if (vram_full) return NULL;
    SlotBlock *b = calloc(1, sizeof *b);
    b->buf = 1, b->type_bits = types, b->slot_size = size, b->next = blocks, blocks = b, n_blocks++;
    return b;
}
#include "cut.c"

static const SparseImg small = {1u << 20, 70, 1, 65536}, large = {1u << 27, 70, 1, 65536};
static Slot *map(const SparseImg *s, uint64_t page) {
    Slot *sl = slot_get(NULL, s, page << 16, 0, NULL, 0);
    if (sl) sl->refs++;
    return sl;
}
static void fence(void) {
    int n = ndying;
    ndying = 0;
    for (int i = 0; i < n; i++) slot_reap(dying[i]);
}
static void fill(uint64_t page) {   // through the small texture, then unmapped there
    Slot *sl = map(&small, page);
    if (!sl->written) sl->written = 1, n_written++;
    slot_unref(sl);
}
static const char *state(const Slot *sl) { return !sl ? "refused" : sl->written ? "texels" : "empty"; }

int main(int argc, char **argv) {
    (void)argc;
    const char *t = argv[1];
    keep = atoi(argv[2]), cap = (uint64_t)atoi(argv[3]) << 20;
    int n = atoi(argv[4]);
    if (!strcmp(t, "handover")) {   // n other pages go in the gap
        fill(1), fence();
        for (int i = 0; i < n; i++) fill(100 + (uint64_t)i);
        fence();
        printf("%s\n", state(map(&large, 1)));
    } else if (!strcmp(t, "unwritten")) {
        slot_unref(map(&small, 1)), fence();
        const Slot *a = map(&large, 1);   // first: the order printf's arguments are evaluated in is the compiler's
        printf("%s live %d written %d\n", state(a), (int)n_slots, (int)n_written);
    } else if (!strcmp(t, "blocks")) {   // n pages written and let go, one after the other
        for (int i = 0; i < n; i++) fill((uint64_t)i), fence();
        printf("blocks %d live %d written %d\n", (int)n_blocks, (int)n_slots, (int)n_written);
    } else if (!strcmp(t, "cap")) {   // the cap's one block is full of tiles let go: a large texture still gets a tile
        for (int i = 0; i < 256; i++) fill((uint64_t)i);
        fence();
        Slot *a = map(&large, 1000);
        printf("%s zeroed %d", state(a), nfills);
        for (int i = 1; i < n; i++) a = map(&large, 1000 + (uint64_t)i);
        printf(", last %s blocks %d live %d\n", state(a), (int)n_blocks, (int)n_slots);
    } else if (!strcmp(t, "cap_back")) {   // n pages, each filled, let go and mapped into the large texture
        Slot *a = NULL;
        for (int i = 0; i < n; i++) fill((uint64_t)i), fence(), a = map(&large, (uint64_t)i);
        printf("last %s blocks %d live %d", state(a), (int)n_blocks, (int)n_slots);
        printf(", small %s", state(map(&small, (uint64_t)n - 1)));
        slot_unref(map(&large, 0)), slot_unref(hm_get(&(SlotKey){0, 0, 70})), fence();   // the large one lets page 0 go
        printf(", other large %s\n", state(map(&large, 0)));
    } else {   // no memory for another block: the oldest tile let go gives its place, the newest stays
        for (int i = 0; i < 256; i++) fill((uint64_t)i), fence();
        vram_full = 1;
        printf("%s", state(map(&small, 1000)));
        printf(" newest %s", state(map(&large, 255)));
        printf(" oldest in table %d failed %d\n", find(&(SlotKey){0, 0, 70}) >= 0, (int)n_failed);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "types.c": srccut.between(SOURCE, "#define BLOCK_SLOTS", "typedef struct SparseImg").replace(
            "#define SMALL_SPARSE", "#undef SMALL_SPARSE\n#define SMALL_SPARSE"
        ),
        "cut.c": srccut.between(SOURCE, "#define PARK_MIN", "// The slot of a physical page's block")
        + srccut.function(SOURCE, "static void fill_queue(")
        + srccut.function(SOURCE, "static Slot *over_cap(")
        + srccut.function(SOURCE, "static Slot *slot_get(")
        + srccut.function(SOURCE, "static void slot_unref(")
        + srccut.function(SOURCE, "static void slot_reap("),
    }
    return srccut.build(tmp_path_factory.mktemp("sparse_park"), HARNESS, cuts)


def play(exe: Path, script: str, keep: int = 1, cap: int = 1280, n: int = 0) -> str:
    r = srccut.run(exe, script, str(keep), str(cap), str(n))
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_a_page_keeps_its_texels_between_two_textures(exe: Path) -> None:
    assert play(exe, "handover") == "texels"
    assert play(exe, "handover", keep=0) == "empty"  # the tile freed at the fence: the course without its grass


def test_443_pages_let_go_in_between_do_not_take_its_place(exe: Path) -> None:
    assert play(exe, "handover", n=443) == "texels"


def test_a_page_nothing_wrote_is_freed(exe: Path) -> None:
    assert play(exe, "unwritten") == "empty live 1 written 0"


def test_the_tiles_kept_take_two_blocks_at_most(exe: Path) -> None:
    assert play(exe, "blocks", n=3000) == "blocks 2 live 0 written 512"


def test_the_cap_counts_only_tiles_a_texture_maps(exe: Path) -> None:
    assert play(exe, "cap", cap=16, n=256) == "empty zeroed 1, last empty blocks 1 live 256"
    assert play(exe, "cap", cap=16, n=257) == "empty zeroed 1, last refused blocks 1 live 256"


def test_kept_tiles_go_back_to_a_large_texture_a_fixed_number_past_the_cap(exe: Path) -> None:
    # 16 MiB are 256 tiles, and 2048 more may be taken back: the terrain maps when the arrays have filled the cap
    assert play(exe, "cap_back", cap=16, n=2304).startswith("last texels blocks 9 live 2304,")
    # then the large texture is refused; the tile stays, and a small texture still gets it
    assert (
        play(exe, "cap_back", cap=16, n=2305) == "last refused blocks 10 live 2304, small texels, other large refused"
    )
    # however many pages go through: the 9 blocks and the 512 tiles kept, not a block more for every 256 pages
    assert play(exe, "cap_back", cap=16, n=3000).startswith("last refused blocks 11 live 2304, small texels")
    assert play(exe, "cap_back", cap=16, n=9000).startswith("last refused blocks 11 live 2304, small texels")
    assert play(exe, "cap_back", cap=1280, n=3000).startswith("last texels blocks 12 live 3000,")


def test_with_the_memory_full_the_oldest_tile_gives_its_place(exe: Path) -> None:
    assert play(exe, "full") == "empty newest texels oldest in table 0 failed 0"
