"""A new texture takes a released one's image (runtime/gfx/vk/tex/vk_tex_recycle.c), with the released list of
vk_tex_evict.c, both cut from the source over scripted submissions and fences:

- only for the same create info, whole: size, levels, layers, format, usage, flags and whether it has a format list.
- the oldest of that shape, and only once the submissions that looked it up, and the one after, are done on the GPU:
  however far the GPU is behind, also past the submissions remembered. An older one still in use does not hide a newer
  one that is done.
- never one the GPU wrote (kept for its contents), a sparse one, one of the render targets' reserve or past the memory
  cap (another allocator's), nor, on a discrete GPU, one that ended in system memory.
- the entry leaves the cache whole: the tables, the released list and its bytes, its views and its depth twin, as
  destroying it does, with its image alive; the new one has its memory and its place.
- MKW_TEX_RECYCLE=0: none.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_recycle.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_recycle.c"
EVICT = ROOT / "runtime/gfx/vk/tex/vk_tex_evict.c"
INTERNAL = ROOT / "runtime/gfx/vk/tex/vk_tex_internal.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); exit(1); } } while (0)
enum { VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1, VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1,
       VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2 };
enum { TEX_PLACE_DEFAULT, TEX_PLACE_POOL, TEX_PLACE_RT, TEX_PLACE_YIELD, TEX_PLACE_PAST };
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint32_t format, imageType, mipLevels, arrayLayers, samples, usage, flags; VkExtent3D extent;
                 const void *pNext; } VkImageCreateInfo;
typedef struct Mem { uint64_t size; uint32_t type; } *VmaAllocation;
typedef struct { uint64_t size; uint32_t memoryType; } VmaAllocationInfo;
typedef struct { void *vma; struct { int deviceType; } props; struct { struct { uint32_t propertyFlags; } memoryTypes[2]; } mem_props; } VkCtx;
typedef int *VkImage;
typedef struct { uint64_t addr; } TexKey;
#include "shape_n.inc"
typedef struct Tex {
    TexKey key;
    struct { VkImage image; uint8_t mirrored, gpu_owned; } pub;
    VmaAllocation alloc;
    uint8_t place, yblock, gpu_dirty, sparse, shape_in;
    uint32_t seen, shape[TEX_SHAPE_N];
    int released;
    struct Tex *next_at, *rel_prev, *rel_next, *shape_prev, *shape_next;
    uint8_t *gpu_base;
    uint64_t rel_bytes, use;
} Tex;

static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint32_t submit_epoch;
static uint64_t issued, done;
static uint64_t vk_sync_issued(void) { return issued; }
static uint64_t vk_sync_fence_done(void) { return done; }
static Tex *rel_head, *rel_tail;
static int nreleased, by_key, by_addr;
static uint64_t released_bytes;
static void vmaGetAllocationInfo(void *v, VmaAllocation a, VmaAllocationInfo *vi) { (void)v; vi->size = a->size, vi->memoryType = a->type; }
static int rt_knob(const char *k, const char *d) {
    char n[64];
    snprintf(n, sizeof n, "MKW_%s", k);
    const char *v = getenv(n);
    return atoi(v ? v : d);
}
#define RT_KNOB_ON(m) (m)
static void rt_log(const char *f, ...) { (void)f; }

// what an entry's end tells the rest of the cache
static int deferred_idle;
static uint64_t deferred_use;
static unsigned told;   // one bit each
static VkImage told_image;
static void vk_mem_defer_idle(int on) { deferred_idle += on ? 1 : -1; }
static void vk_mem_defer_use(uint64_t u) { deferred_use = u; }
static void own_remove(Tex *e) { (void)e; told |= 1; }
static void tex_same_forget(Tex *e) { (void)e; told |= 2; }
static void tex_gen_bump(uint64_t a) { (void)a; told |= 4; }
static void nvn_hm_del(int *m, const void *k) { (void)k; told |= m == &by_key ? 8 : 16; }
static Tex *at_addr;
static Tex *nvn_hm_get(int *m, const void *k) { (void)m, (void)k; return at_addr; }
static void nvn_hm_put(int *m, const void *k, Tex *v) { (void)m, (void)k, (void)v; }
static void vk_exec_image_gone(VkImage i) { CHECK(deferred_idle && deferred_use == 77); told |= 32, told_image = i; }
static void vk_kart_shadow_image(const void *p, int made) { (void)p; CHECK(!made); told |= 64; }
static void tex_twin_destroy(Tex *e) { (void)e; CHECK(deferred_idle); told |= 128; }
static void vk_glyph_gone(VkImage i) { (void)i; told |= 256; }

static void tex_entry_gone(Tex *e);
static void tex_recycle_add(Tex *e);
static void tex_recycle_remove(Tex *e);
#include "recreatable.inc"
#include "recycle.inc"
#include "evict.inc"

static VkImageCreateInfo ci(uint32_t w) {
    return (VkImageCreateInfo){.format = 145, .imageType = 1, .mipLevels = 9, .arrayLayers = 1, .samples = 1, .usage = 7,
                               .flags = 8, .extent = {w, 256, 1}};
}
static Tex *made(const VkImageCreateInfo *c) {
    Tex *e = calloc(1, sizeof *e);
    e->pub.mirrored = 1, e->pub.image = calloc(1, sizeof *e->pub.image), e->seen = submit_epoch, e->use = 77;
    e->alloc = calloc(1, sizeof *e->alloc), e->alloc->size = 1000, e->place = TEX_PLACE_POOL;
    tex_shape(e, c);
    return e;
}
static Tex *release(Tex *e) { e->released = 1, nreleased++, rel_append(e); return e; }
static void submit(void) { submit_epoch++, tex_recycle_epoch(), issued++; }   // the epoch's own value: issued after it
static void idle(void) { for (int i = 0; i < 3; i++) submit(); done = issued; }
static VkImage take(const VkImageCreateInfo *c, Tex **made_on) {
    static Tex e;
    memset(&e, 0, sizeof e);
    tex_shape(&e, c);
    VkImage img = NULL;
    int r = tex_recycle_take(&ctx, &e, &img);
    CHECK(r == (img != NULL));
    if (made_on) *made_on = &e;
    return img;
}

int main(int argc, char **argv) {
    (void)argc;
    const char *t = argv[1];
    ctx.props.deviceType = VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
    ctx.mem_props.memoryTypes[0].propertyFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    submit_epoch = 1;
    VkImageCreateInfo a = ci(512);
    if (!strcmp(t, "off")) {
        release(made(&a)), idle();
        CHECK(!take(&a, NULL));
    } else if (!strcmp(t, "shape")) {
        release(made(&a)), idle();
        int x = 0;
        VkImageCreateInfo o[] = {a, a, a, a, a, a, a, a, a, a, a};
        o[0].format++, o[1].imageType++, o[2].extent.width++, o[3].extent.height++, o[4].extent.depth++, o[5].mipLevels++;
        o[6].arrayLayers++, o[7].samples++, o[8].usage++, o[9].flags++, o[10].pNext = &x;
        for (int i = 0; i < 11; i++) CHECK(!take(&o[i], NULL));
        CHECK(take(&a, NULL) && !take(&a, NULL));   // once
    } else if (!strcmp(t, "oldest")) {
        VkImageCreateInfo b = ci(1024);
        Tex *e[4] = {release(made(&a)), release(made(&b)), release(made(&a)), release(made(&a))};
        VkImage i0 = e[0]->pub.image, i2 = e[2]->pub.image, i3 = e[3]->pub.image;
        idle();
        CHECK(take(&a, NULL) == i0);
        e[2]->released = 0, nreleased--, rel_unlink(e[2]);   // the game took it back
        CHECK(take(&a, NULL) == i3 && !take(&a, NULL));
        release(e[2]), idle();
        CHECK(take(&a, NULL) == i2 && take(&b, NULL) && !rel_head && !rel_tail && !nreleased && !released_bytes);
    } else if (!strcmp(t, "gpu")) {
        // one looked up in any submission, the GPU any way behind: taken only once it did the one after, and then always
        static uint64_t value[1 << 16];   // what each submission signals
        srand(5);
        for (int i = 0, n = 0; i < 20000; i++) {
            submit(), value[submit_epoch] = issued;
            if (rand() % 4 == 0) done += (uint64_t)rand() % (issued - done + 1);
            if (!rel_head && rand() % 3 == 0) release(made(&a));
            uint32_t seen = rel_head ? rel_head->seen : 0;
            if (!seen || !take(&a, NULL)) {
                CHECK(!seen || done < issued || submit_epoch - seen < 2);
                continue;
            }
            CHECK(submit_epoch >= seen + 2 && done >= value[seen + 1]);
            CHECK(++n);
        }
        done = issued;
        CHECK(!rel_head || take(&a, NULL));
    } else if (!strcmp(t, "behind")) {   // the GPU far behind: never before its value, at it while it is remembered
        Tex *e = release(made(&a));
        VkImage i = e->pub.image;
        submit(), submit();
        uint64_t last = issued - 1;   // the submission after its own
        for (int k = 0; k < 50; k++) submit();
        done = last - 1;
        CHECK(!take(&a, NULL));
        done = last;
        CHECK(take(&a, NULL) == i);
        release(made(&a)), submit(), submit(), last = issued - 1;
        for (int k = 0; k < 500; k++) submit();
        done = last;   // forgotten: it waits for a newer one
        CHECK(!take(&a, NULL));
        done = issued;
        CHECK(take(&a, NULL));
    } else if (!strcmp(t, "busy")) {   // released first and looked up last
        Tex *e = release(made(&a)), *f = release(made(&a));
        VkImage i = f->pub.image;
        idle();
        e->seen = submit_epoch;
        CHECK(take(&a, NULL) == i && !take(&a, NULL));
        uint64_t asked, taken, busy;
        tex_recycle_counts(&asked, &taken, &busy);
        CHECK(asked == 2 && taken == 1 && busy == 1);
    } else if (!strcmp(t, "never")) {
        Tex *e[6];
        for (int i = 0; i < 6; i++) e[i] = made(&a);
        e[0]->pub.gpu_owned = 1, e[1]->gpu_dirty = 1, e[2]->sparse = 1, e[3]->place = TEX_PLACE_RT;
        e[4]->place = TEX_PLACE_PAST, e[5]->alloc = NULL;
        for (int i = 0; i < 6; i++) release(e[i]);
        idle();
        CHECK(!take(&a, NULL));
        Tex *w = release(made(&a));   // written by the GPU once in the list
        idle(), w->pub.gpu_owned = 1;
        CHECK(!take(&a, NULL));
        w->pub.gpu_owned = 0, w->alloc->type = 1;   // system memory: only an integrated GPU's is as good
        CHECK(!take(&a, NULL));
        ctx.props.deviceType = VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
        CHECK(take(&a, NULL) && nreleased == 6);
    } else if (!strcmp(t, "gone")) {
        Tex *e = made(&a), *n;
        e->place = TEX_PLACE_YIELD, e->yblock = 3, at_addr = e;
        VkImage i = e->pub.image;
        VmaAllocation m = e->alloc;
        release(e), idle();
        CHECK(released_bytes == 1000 && take(&a, &n) == i);
        CHECK(n->alloc == m && n->place == TEX_PLACE_YIELD && n->yblock == 3);
        CHECK(told == 511 && told_image == i && !deferred_idle && !deferred_use && !nreleased && !released_bytes && !rel_head);
    } else {
        printf("no test %s\n", t);
        return 2;
    }
    printf("ok\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = SOURCE.read_text(encoding="utf-8")
    cuts = {
        "shape_n.inc": srccut.between(INTERNAL, "#define TEX_SHAPE_N", "typedef struct Tex {"),
        "recreatable.inc": srccut.function(EVICT, "int tex_recreatable("),
        "recycle.inc": "\n".join(x for x in source.splitlines() if not x.startswith("#include")).replace(
            "void tex_recycle_", "static void tex_recycle_"
        ),
        "evict.inc": srccut.between(EVICT, "static Tex *rel_scan;", "void destroy_tex(").replace(
            "void tex_entry_gone", "static void tex_entry_gone"
        ),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_tex_recycle"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


def run(exe: Path, case: str, **env: str) -> None:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MKW_")}
    r = subprocess.run([str(exe), case], capture_output=True, text=True, timeout=60, env={**clean, **env})
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


@pytest.mark.parametrize("case", ["shape", "oldest", "gpu", "behind", "busy", "never", "gone"])
def test_recycle(exe: Path, case: str) -> None:
    run(exe, case)


def test_off_takes_none(exe: Path) -> None:
    run(exe, "off", MKW_TEX_RECYCLE="0")
