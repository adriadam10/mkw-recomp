"""The sparse binds a driver refuses (runtime/gfx/vk/tex/vk_sparse.c bind_apart, #606 and #953: NVIDIA's Windows driver
on Maxwell answers VK_ERROR_VALIDATION_FAILED_EXT): each image is bound on its own, each call waits for the last value
that was signalled and signals the next, a refused one signals nothing (a wait for it would never end) and is named in
the log, and any other error still stops the game.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_refused.py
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

typedef int VkResult;
typedef uint64_t VkImage, VkSemaphore;
typedef struct { int gfx_queue; } VkCtx;
enum { VK_SUCCESS = 0, VK_ERROR_DEVICE_LOST = -4, VK_ERROR_VALIDATION_FAILED_EXT = -1000011001, VK_NULL_HANDLE = 0 };
enum { VK_STRUCTURE_TYPE_TIMELINE_SEMAPHORE_SUBMIT_INFO, VK_STRUCTURE_TYPE_BIND_SPARSE_INFO };
typedef struct { VkImage image; uint32_t bindCount; const void *pBinds; } VkSparseImageMemoryBindInfo;
typedef VkSparseImageMemoryBindInfo VkSparseImageOpaqueMemoryBindInfo;
typedef struct {
    int sType; const void *pNext;
    uint32_t waitSemaphoreValueCount; const uint64_t *pWaitSemaphoreValues;
    uint32_t signalSemaphoreValueCount; const uint64_t *pSignalSemaphoreValues;
} VkTimelineSemaphoreSubmitInfo;
typedef struct {
    int sType; const void *pNext;
    uint32_t waitSemaphoreCount; const VkSemaphore *pWaitSemaphores;
    uint32_t imageOpaqueBindCount; const VkSparseImageOpaqueMemoryBindInfo *pImageOpaqueBinds;
    uint32_t imageBindCount; const VkSparseImageMemoryBindInfo *pImageBinds;
    uint32_t signalSemaphoreCount; const VkSemaphore *pSignalSemaphores;
} VkBindSparseInfo;
typedef struct SparseImg {
    VkImage img; int fmt; uint32_t w, h, layers, gw, gh, type_bits; struct SparseImg *next;
} SparseImg;
static SparseImg depth = {.img = 2, .fmt = 124, .w = 512, .h = 512, .layers = 101}, *images = &depth;
static VkSemaphore order_tl = 7;
static void rt_log(const char *f, ...) {
    char s[512];
    va_list ap;
    va_start(ap, f);
    vsnprintf(s, sizeof s, f, ap);
    va_end(ap);
    printf("log: %.75s\n", s);
}
static void rt_fatal(const char *f, ...) { printf("fatal: %s\n", f); exit(3); }
static VkImage bad;
static VkResult error;
static void vk_hold_all(const char *who) { (void)who; }   // MKW_CAP_LATE, off
static VkResult vkQueueBindSparse(int q, uint32_t n, const VkBindSparseInfo *b, int fence) {
    (void)q, (void)n, (void)fence;
    const VkTimelineSemaphoreSubmitInfo *t = b->pNext;
    VkImage img = b->imageBindCount ? b->pImageBinds->image : b->pImageOpaqueBinds->image;
    if (img == bad) return error;
    printf("%s %llu", b->imageBindCount ? "tiles" : "tail", (unsigned long long)img);
    if (b->waitSemaphoreCount) printf(" wait %llu", (unsigned long long)*t->pWaitSemaphoreValues);
    printf(" signal %llu\n", (unsigned long long)*t->pSignalSemaphoreValues);
    return VK_SUCCESS;
}
#include "cut.c"
int main(int argc, char **argv) {
    (void)argc;
    bad = (VkImage)atoi(argv[1]), error = atoi(argv[2]);
    VkCtx c = {0};
    VkSparseImageMemoryBindInfo ib[] = {{1, 16, NULL}, {2, 617, NULL}, {3, 4, NULL}};
    VkSparseImageOpaqueMemoryBindInfo ob[] = {{4, 1, NULL}};
    printf("last %llu\n", (unsigned long long)bind_apart(&c, ib, 3, ob, 1, (uint64_t)atoi(argv[3])));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static uint64_t bind_apart(")
    return srccut.build(tmp_path_factory.mktemp("sparse_refused"), HARNESS, {"cut.c": cut})


def test_a_refused_image_is_named_and_the_others_go_in(exe: Path) -> None:
    assert srccut.run(exe, "2", "-1000011001", "10").stdout.splitlines() == [
        "tail 4 wait 10 signal 11",
        "tiles 1 wait 11 signal 12",
        "log: vk: sparse: the driver refuses the tiles of 512x512 layers 101 VkFormat 124",
        "tiles 3 wait 12 signal 13",
        "last 13",
    ]


def test_the_first_bind_of_the_run_waits_for_nothing(exe: Path) -> None:
    assert srccut.run(exe, "4", "-1000011001", "0").stdout.splitlines()[1:] == [
        "tiles 1 signal 1",
        "tiles 2 wait 1 signal 2",
        "tiles 3 wait 2 signal 3",
        "last 3",
    ]


def test_another_error_still_stops_the_game(exe: Path) -> None:
    assert srccut.run(exe, "1", "-4", "5").stdout.splitlines()[-1].startswith("fatal: vk: vkQueueBindSparse of one image")
