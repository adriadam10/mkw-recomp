"""The texture blocks that go back to the driver when the VRAM budget falls (runtime/gfx/vk/tex/vk_tex_yield.c), cut from
the real source with the driver's budget, VMA's pools, the clock and the texture table scripted:

- past the budget, out of a race, the blocks with the fewest bytes used lately close first, only as many as needed; a
  block with a texture that cannot be made again stays.
- a closed block takes no new image, and its memory is freed only once the GPU let go of its textures.
- in a race nothing is freed; with room in the budget nothing is either, and with 512 MiB free one block comes back.
- a new block is refused when it would pass the budget, counting what was granted since the driver last answered.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_yield.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_yield.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
#define rt_log(...) ((void)0)

typedef struct { int count, live; } *VmaPool;
typedef struct { void *vma; } VkCtx;
typedef enum { VK_SUCCESS = 0 } VkResult;
typedef struct { uint32_t allocationCount; } VmaStatistics;
typedef struct { uint64_t size; } VmaAllocationInfo;
typedef struct Tex *VmaAllocation;
enum { TEX_PLACE_POOL = 1, TEX_PLACE_YIELD = 3 };
typedef struct Tex {
    VmaAllocation alloc;
    uint8_t place, yblock;
    int released, fixed;
    uint32_t seen;
    uint64_t size;
} Tex;

static struct { uint32_t cap, n; Tex **vals; } by_key;
static Tex *slots[32];
static uint32_t submit_epoch = 1000;
static uint64_t now_ms, usage_mib, budget_mib;
static int racing;
static uint64_t plat_now_ms(void) { return now_ms; }
static int race_scene_on(void) { return racing; }
static int vk_vram_live(uint64_t *u, uint64_t *b) { *u = usage_mib << 20, *b = budget_mib << 20; return budget_mib != 0; }
static int tex_recreatable(const Tex *e) { return !e->fixed; }
static void vmaGetPoolStatistics(void *v, VmaPool p, VmaStatistics *s) { (void)v; s->allocationCount = (uint32_t)p->count; }
static void vmaGetAllocationInfo(void *v, VmaAllocation a, VmaAllocationInfo *vi) { (void)v; vi->size = a->size; }
static void vmaDestroyPool(void *v, VmaPool p) { (void)v; p->live = 0; usage_mib -= 64; printf("freed "); }

#include "defs.inc"
static int yb_made = 1;
static int tex_yield_on(void) { return yb_made; }
static VkResult yb_new(VkCtx *c, VmaPool *p) { (void)c; *p = calloc(1, sizeof **p); (*p)->live = 1; usage_mib += 64; printf("made "); return VK_SUCCESS; }
static void destroy_idle(Tex *e) {   // the image goes later: gpu_done
    for (uint32_t i = 0; i < by_key.cap; i++) if (slots[i] == e) slots[i] = NULL, printf("out%u ", i);
}
#include "cut.inc"

static void tex(int id, int block, uint64_t mib, uint32_t seen, int fixed) {
    Tex *e = calloc(1, sizeof *e);
    *e = (Tex){.alloc = e, .place = TEX_PLACE_YIELD, .yblock = (uint8_t)block, .seen = seen, .size = mib << 20, .fixed = fixed};
    slots[id] = e, by_key.n++, yb[block].pool->count++;
}
static void gpu_done(int block) { yb[block].pool->count = 0; }
static void pass(VkCtx *c) { now_ms += 2000; tex_yield_pass(c); printf("| "); }

int main(int argc, char **argv) {
    (void)argc;
    VkCtx c = {0};
    by_key.cap = 32, by_key.vals = slots;
    for (int i = 0; i < YB_COUNT; i++) yb_new(&c, &yb[i].pool);
    printf("| ");
    tex(0, 0, 40, 1000, 0);          // block 0: used now
    tex(1, 1, 30, 10, 0);            // block 1: idle
    tex(2, 2, 20, 10, 1);            // block 2: idle, one texture cannot be made again
    tex(3, 3, 10, 990, 0);           // block 3: a little used lately
    for (int b = 4; b < YB_COUNT; b++) tex(b, b, 60, 1000, 0);
    usage_mib = 3000;
    if (!strcmp(argv[1], "one")) budget_mib = 3000, pass(&c);             // 32 MiB short: one block
    if (!strcmp(argv[1], "two")) budget_mib = 2950, pass(&c);             // 82 MiB short: two
    if (!strcmp(argv[1], "race")) budget_mib = 2000, racing = 1, pass(&c);
    if (!strcmp(argv[1], "room")) budget_mib = 3100, pass(&c);
    if (!strcmp(argv[1], "life")) {
        budget_mib = 3000, pass(&c), pass(&c);                            // closed, the GPU still has its images: no other goes
        printf("closing %d | ", yb[1].closing);
        gpu_done(1), pass(&c);                                            // empty: freed
        printf("pool %d | ", yb[1].pool != NULL);
        budget_mib = 3300, pass(&c);                                      // room, but not 512 MiB
        budget_mib = 3600, pass(&c), pass(&c);                            // one block comes back, once
        printf("pool %d open %d", yb[1].pool != NULL, !yb[1].closing);
    }
    if (!strcmp(argv[1], "grant")) {
        budget_mib = 3000 + 32 + 600, now_ms = 1000;
        int a = tex_yield_room(256ull << 20), b = tex_yield_room(256ull << 20), d = tex_yield_room(256ull << 20);
        now_ms += 100;
        printf("%d%d%d%d ", a, b, d, tex_yield_room(256ull << 20));
        now_ms += 100, budget_mib = 0;
        printf("%d", tex_yield_room(256ull << 20));                       // no budget known: no limit
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    defines = "".join(m.group(0) + "\n" for m in re.finditer(r"^#define YB_[^\n]*", text, re.M))
    heads = ("int tex_yield_room(", "static int yb_choose(", "static uint64_t yb_free_empty(", "static int yb_reopen(")
    use = srccut.between(SOURCE, "typedef struct { uint64_t all, hot;", "// The open block with")
    cuts = {
        "defs.inc": defines + srccut.between(SOURCE, "typedef struct {\n    VmaPool pool;", "static uint32_t yb_type;"),
        "cut.inc": use + "".join(srccut.function(SOURCE, h) for h in (*heads, "void tex_yield_pass(")),
    }
    return srccut.build(
        tmp_path_factory.mktemp("yield"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror")
    )


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("one", "out1 |"),  # the idle block; not block 2, whose texture cannot be made again
        ("two", "out1 out3 |"),  # then the one with the fewest bytes used lately
        ("race", "|"),
        ("room", "|"),
        ("life", "out1 | | closing 1 | freed | pool 0 | | made | | pool 1 open 1"),
        ("grant", "1101 1"),
    ],
)
def test_blocks_go_back(exe: Path, case: str, expected: str) -> None:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split("| ", 1)[1].strip() == expected
