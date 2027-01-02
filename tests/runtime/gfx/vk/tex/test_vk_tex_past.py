"""An image that finds no room under an integrated GPU's memory cap (runtime/gfx/vk/tex/vk_tex_past.c and image_after_oom
of vk_tex_image.c), cut from the source with VMA stubbed: it goes past the cap, into an allocator with a limit of its
own, before a released render target is dropped and before the GPU is waited for; with that allocator full, off, or on
a GPU without our cap, the wait is still there; and its memory goes back to the allocator that made it. A render target
that finds that allocator full has one apart before the wait, which could end without an image for it: a race's shadow
map (127 MiB) was left out of its draws.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_past.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

TEX = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/tex"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkResult;
typedef uint64_t VkDeviceSize;
typedef void *VkImage, *VmaAllocation;
typedef struct { uint64_t limit, used; int live; } *VmaAllocator;
enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, VK_API_VERSION_1_3 = 13, VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE = 1,
       VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1, VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1, VK_MAX_MEMORY_HEAPS = 2,
       TEX_PLACE_DEFAULT = 0, TEX_PLACE_PAST = 4, TEX_PLACE_PAST_RT = 5 };
typedef struct { uint64_t bytes; } VkImageCreateInfo;
typedef struct { int usage, requiredFlags; } VmaAllocationCreateInfo;
typedef struct { int physicalDevice, device, instance, vulkanApiVersion; const VkDeviceSize *pHeapSizeLimit; } VmaAllocatorCreateInfo;
typedef struct { struct { struct { uint64_t allocationBytes, blockBytes; } statistics; } total; } VmaTotalStatistics;
typedef struct { int phys, device, instance; uint64_t mem_cap_mib; struct { int deviceType; } props; } VkCtx;
typedef struct { struct { VkImage image; } pub; VmaAllocation alloc; uint8_t place; } Tex;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static int32_t plat_inc32(volatile int32_t *v) { return ++*v; }
#define rt_log(...) ((void)0)
static const char *cfg_get(const char *n) { return getenv(n); }

static char events[64];
static void ev(char c) { size_t n = strlen(events); events[n] = c, events[n + 1] = 0; }

static VkResult vmaCreateAllocator(const VmaAllocatorCreateInfo *ai, VmaAllocator *v) {
    *v = calloc(1, sizeof **v);
    (*v)->limit = ai->pHeapSizeLimit[1];
    return VK_SUCCESS;
}
static void vmaDestroyAllocator(VmaAllocator v) { if (v->live) puts("destroyed with images in it"); free(v); }
static VkResult vmaCreateImage(VmaAllocator v, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *ai, VkImage *img,
                               VmaAllocation *alloc, void *info) {
    (void)info;
    ev('P');
    if (ai->requiredFlags != VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) puts("not device-local");
    if (v->used + ci->bytes > v->limit) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
    v->used += ci->bytes, v->live++;
    uint64_t *a = malloc(sizeof *a);
    *a = ci->bytes, *img = *alloc = a;
    return VK_SUCCESS;
}
static void vmaCalculateStatistics(VmaAllocator v, VmaTotalStatistics *s) { (void)v; memset(s, 0, sizeof *s); }
static void vk_defer_image_in(VmaAllocator v, VkImage i, VmaAllocation a) {
    (void)i;
    v->used -= *(uint64_t *)a, v->live--;
    free(a);
}
static void vk_defer_image(VkImage i, VmaAllocation a) { (void)i, (void)a; ev('m'); }

static uint32_t submit_epoch = 7;
static _Thread_local int tl_place, tl_rt;
static int room_after_wait = 1, room_idle;
static VkResult vma_image(VkCtx *c, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *ai, VkImage *img, VmaAllocation *a) {
    (void)c, (void)ci, (void)ai, (void)img, (void)a;
    tl_place = TEX_PLACE_DEFAULT;
    return room_after_wait ? VK_SUCCESS : VK_ERROR_OUT_OF_DEVICE_MEMORY;
}
static VkResult evict_released(VkCtx *c, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *ai, VkImage *img,
                               VmaAllocation *a, uint64_t bytes, int last) {
    (void)c, (void)ci, (void)ai, (void)img, (void)a, (void)bytes;
    ev(last ? 'T' : 'r');
    return VK_ERROR_OUT_OF_DEVICE_MEMORY;
}
static VkResult evict_idle(VkCtx *c, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *ai, VkImage *img, VmaAllocation *a) {
    (void)c, (void)ci, (void)ai, (void)img, (void)a;
    ev('i');
    return room_idle ? VK_SUCCESS : VK_ERROR_OUT_OF_DEVICE_MEMORY;
}
static void vk_mem_relieve(uint64_t b, const char *w) { (void)b, (void)w; ev('W'); }
#include "past.inc"
#include "oom.inc"

// CAP_MIB INTEGRATED, then image sizes in MiB ("t127": a render target): one line each, what was tried and the result;
// then all of them go.
int main(int argc, char **argv) {
    VkCtx c = {.mem_cap_mib = strtoull(argv[1], 0, 10), .props = {atoi(argv[2])}};
    static Tex t[16];
    VmaAllocationCreateInfo ai = {0};
    room_idle = getenv("ROOM_IDLE") != NULL;
    room_after_wait = getenv("NO_ROOM") == NULL;
    for (int i = 3; i < argc; i++) {
        tl_rt = argv[i][0] == 't';
        VkImageCreateInfo ci = {strtoull(argv[i] + tl_rt, 0, 10) << 20};
        events[0] = 0;
        if (!ci.bytes) { submit_epoch++; continue; }   // 0: the next submission
        VkResult r = image_after_oom(&c, &ci, &ai, ci.bytes, &t[i].pub.image, &t[i].alloc);
        t[i].place = (uint8_t)tl_place;
        printf("%s %d%s\n", events, r, tl_place == TEX_PLACE_PAST ? " past" : tl_place == TEX_PLACE_PAST_RT ? " target" : "");
    }
    events[0] = 0;
    for (int i = 3; i < argc; i++)
        if (t[i].alloc || t[i].place < TEX_PLACE_PAST) tex_defer_image(&t[i]);
    printf("main allocator %d\n", (int)strlen(events));
    tex_past_stop();
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = (TEX / "vk_tex_past.c").read_text(encoding="utf-8")
    cuts = {
        "past.inc": text[text.index("#define PAST_MIB") :],
        "oom.inc": srccut.between(TEX / "vk_tex_image.c", "#define OOM_SPARE", "static Tex *create_tex_("),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_tex_past"), HARNESS, cuts)


@pytest.mark.parametrize(
    ("args", "env", "expected"),
    [
        # past the cap at once: no render target dropped (T), no wait for the GPU (W); full, both as before
        (["4096", "1", "200", "50", "20"], {}, ["riP 0 past", "riP 0 past", "riPTW 0", "main allocator 1"]),
        # what went for the first is enough for small ones of the same submission, up to 16 MiB of them
        (
            ["4096", "1", "1", "6", "10", "1"],
            {},
            ["riP 0 past", "P 0 past", "P 0 past", "riP 0 past", "main allocator 0"],
        ),
        (["4096", "1", "1", "0", "1"], {}, ["riP 0 past", "riP 0 past", "main allocator 1"]),
        (["4096", "1", "50", "20"], {"MKW_TEX_PAST_MIB": "64"}, ["riP 0 past", "riPTW 0", "main allocator 1"]),
        (["4096", "1", "1"], {"MKW_TEX_PAST_MIB": "0"}, ["riTW 0", "main allocator 1"]),
        (["0", "1", "1"], {}, ["riTW 0", "main allocator 1"]),  # no cap of ours: the driver is really out of memory
        (["4096", "2", "1"], {}, ["riTW 0", "main allocator 1"]),  # a discrete GPU
        (["4096", "1", "1"], {"ROOM_IDLE": "1"}, ["ri 0", "main allocator 1"]),  # the evictions were enough
        # the shadow map with the textures' allocator full: in its own, where the wait would have found nothing either
        (
            ["4096", "1", "200", "t127", "t127", "127"],
            {"NO_ROOM": "1"},
            ["riP 0 past", "riPTP 0 target", "riPTP 0 target", "riPTW -2", "main allocator 1"],
        ),
        (["4096", "1", "200", "t500", "t127"], {}, ["riP 0 past", "riPTP 0 target", "riPTPW 0", "main allocator 1"]),
        (["4096", "1", "t127"], {}, ["riP 0 past", "main allocator 0"]),  # room among the textures: there
        (["4096", "2", "t127"], {}, ["riTW 0", "main allocator 1"]),
        (["4096", "1", "t127"], {"MKW_TEX_PAST_MIB": "0"}, ["riTW 0", "main allocator 1"]),
    ],
)
def test_an_image_without_room_goes_past_the_cap(
    exe: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], env: dict[str, str], expected: list[str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == expected
