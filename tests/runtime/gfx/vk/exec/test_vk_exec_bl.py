"""The global texture set of MKW_BINDLESS level 2 in runtime/gfx/vk/exec/vk_exec_bl.c (vk_bl_tex_entry,
vk_bl_view_gone), cut from the real source with Vulkan's descriptor writes and the deferred call recorded:

- a texture's row entry is (view index, sampler index): a view or sampler is written into its array once and keeps its
  index; the view's type picks the array (2D, 2D array, 3D, cube, cube array), the samplers have their own.
- a destroyed view leaves the table at once (the next use writes it again, at another index) and its index is reused
  only after the deferred call, once the GPU is done with what could read it; another view found past its slot (a
  collision) is still found.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_bl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_bl.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t VkImageView, VkSampler, VkDescriptorSetLayout, VkDescriptorPool, VkDescriptorSet, VkDevice;
#define VK_NULL_HANDLE 0
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
typedef struct { VkSampler sampler; VkImageView imageView; int imageLayout; } VkDescriptorImageInfo;
enum { VK_IMAGE_LAYOUT_GENERAL = 1, VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET = 35, VK_DESCRIPTOR_TYPE_SAMPLER = 0,
       VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE = 2 };
typedef struct {
    int sType; VkDescriptorSet dstSet; uint32_t dstBinding, dstArrayElement, descriptorCount; int descriptorType;
    const VkDescriptorImageInfo *pImageInfo;
} VkWriteDescriptorSet;
static struct { VkDevice device; } ctx;
#define vk_ctx() (&ctx)
static int writes;
static void vkUpdateDescriptorSets(VkDevice d, int n, const VkWriteDescriptorSet *w, int nc, const void *c) {
    (void)d, (void)n, (void)nc, (void)c;
    writes++;
    printf("write binding %u element %u\n", w->dstBinding, w->dstArrayElement);
}
static void (*deferred)(void *);
static void *deferred_arg;
static void vk_defer_call(void (*fn)(void *), void *arg) { deferred = fn, deferred_arg = arg; }

#include "bl.inc"

static void entry(const char *what, uint16_t t, VkImageView v, VkSampler s) {
    VkDescriptorImageInfo ii = {s, v, 0};
    uint32_t e[4];
    vk_bl_tex_entry(t, &ii, e);
    printf("%s %u %u\n", what, e[0], e[1]);
}

int main(void) {
    T.layout = 1;   // the set exists (bl_set_init_locked)
    entry("a", 3, 0x1000, 0x50);           // 2D
    entry("a-again", 3, 0x1000, 0x50);
    entry("b", 0x105, 0x2000, 0x50);       // cube array
    entry("c", 4, 0x3000, 0x60);           // 3D, another sampler
    // a view that collides with a's slot goes past it
    uint64_t k = 0x1000;
    uint32_t want = slot_of(k);
    uint64_t other = 0x4000;
    while (slot_of(other) != want) other += 0x10;
    entry("collide", 3, other, 0x50);
    vk_bl_view_gone(0x1000);
    entry("collide-after", 3, other, 0x50);
    entry("a-new", 3, 0x1000, 0x50);       // written again, at a fresh index: a's is not free yet
    deferred(deferred_arg);                // the GPU is done: a's old index is free
    entry("d", 3, 0x5000, 0x50);
    printf("writes %d\n", writes);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    cut = srccut.between(SOURCE, "enum { BL_T2D, BL_T2DA,", "static void bl_set_init_locked(")
    cut += srccut.between(SOURCE, "static uint32_t slot_of(", "VkDescriptorSet vk_bl_set(")
    exe = srccut.build(tmp_path_factory.mktemp("bl"), HARNESS, {"bl.inc": cut})
    return srccut.output(exe).splitlines()


def test_each_view_and_sampler_once_in_its_array(out: list[str]) -> None:
    assert out[:6] == ["write binding 0 element 0", "write binding 5 element 0", "a 0 0", "a-again 0 0",
                       "write binding 4 element 1", "b 1 0"]  # fmt: skip
    assert out[6:9] == ["write binding 2 element 2", "write binding 5 element 1", "c 2 1"]


def test_a_gone_view_and_its_index(out: list[str]) -> None:
    assert out[9:11] == ["write binding 0 element 3", "collide 3 0"]
    assert out[11] == "collide-after 3 0"
    assert out[12:14] == ["write binding 0 element 4", "a-new 4 0"]
    assert out[14:16] == ["write binding 0 element 0", "d 0 0"]
    assert out[16] == "writes 8"
