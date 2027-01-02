"""Pieces of runtime/gfx/vk/mem/vk_mem_prio.c, cut from the source:

- vk_rt_reserve_min_blocks: a discrete GPU takes no render target reserve at start unless MKW_VK_RT_RESERVE sets it
  (a1264609: taken at start, 640 MiB sat idle while a 4 GB GTX 1050 Ti's terrain tiles stopped at 6633 slots and the
  ground drew black); an integrated GPU, or a size the player set, takes all its blocks.
- vk_mem_prio_hold and is_held: a texture pool block holding mirrors counts as held while any hold remains, so it
  keeps the used priority (79c6f0c2: a block of cold textures and hot mirrors went to 0.2); the list grows past 16.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_prio.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_prio.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkDeviceMemory;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void rt_fatal(const char *m) { fprintf(stderr, "%s\n", m); exit(3); }

#include "hold.inc"
#include "reserve.inc"

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "reserve")) {   // (discrete, set by the player) with 8 blocks; 0 blocks
        printf("%zu %zu %zu %zu %zu\n", vk_rt_reserve_min_blocks(1, 0, 8), vk_rt_reserve_min_blocks(1, 1, 8),
               vk_rt_reserve_min_blocks(0, 0, 8), vk_rt_reserve_min_blocks(0, 1, 8), vk_rt_reserve_min_blocks(0, 0, 0));
        return 0;
    }
    // block 5 held twice and released once; 40 other blocks held and released; then the last hold of 5
    vk_mem_prio_hold(5, 1), vk_mem_prio_hold(5, 1), vk_mem_prio_hold(5, 0);
    int once = is_held(5);
    for (VkDeviceMemory m = 100; m < 140; m++) vk_mem_prio_hold(m, 1);
    int many = is_held(139) && is_held(100) && is_held(5);
    for (VkDeviceMemory m = 100; m < 140; m++) vk_mem_prio_hold(m, 0);
    int gone = is_held(120);
    vk_mem_prio_hold(5, 0);
    vk_mem_prio_hold(7, 0);   // a release of a block never held: nothing
    printf("%d %d %d %d %u\n", once, many, gone, is_held(5), n_held);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "hold.inc": srccut.between(
            SOURCE, "typedef struct { VkDeviceMemory mem; uint32_t n; } Held;", "// Under tex_lock"
        ),
        "reserve.inc": srccut.function(SOURCE, "size_t vk_rt_reserve_min_blocks("),
    }
    return srccut.build(tmp_path_factory.mktemp("prio"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, case: str) -> list[str]:
    return srccut.output(exe, case).split()


def test_a_discrete_gpu_takes_no_reserve_at_start(exe: Path) -> None:
    assert out(exe, "reserve") == ["0", "8", "8", "8", "0"]  # a1264609


def test_a_block_stays_held_while_any_hold_remains(exe: Path) -> None:
    assert out(exe, "hold") == ["1", "1", "0", "0", "0"]
