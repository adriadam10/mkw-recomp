"""Default VRAM-pressure eviction policy in runtime/gfx/vk/tex/vk_tex_pressure.c, cut from the real source:

- enabled by default on discrete 6-8 GB GPUs (largest device-local heap in (4 GiB, 8 GiB]), where decoded ASTC and
  mirrors push driver usage past the live budget while the working set still fits in VRAM;
- off by default on integrated/UMA GPUs, <= 4 GB discrete cards, and >= 12 GB discrete cards.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_pressure.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_pressure.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum {
    VK_MAX_MEMORY_HEAPS = 16,
    VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1,
    VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2,
    VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1,
};

typedef struct { uint64_t size; uint32_t flags; } VkMemoryHeap;
typedef struct { uint32_t deviceType; } VkPhysicalDeviceProperties;
typedef struct { uint32_t memoryHeapCount; VkMemoryHeap memoryHeaps[VK_MAX_MEMORY_HEAPS]; } VkPhysicalDeviceMemoryProperties;
typedef struct { VkPhysicalDeviceProperties props; VkPhysicalDeviceMemoryProperties mem_props; } VkCtx;

#include "pressure.inc"

int main(int argc, char **argv) {   // DISCRETE HEAP0_MIB [HEAP2_MIB] | null
    if (argc == 2 && argv[1][0] == 'n') {
        printf("%d\n", default_tex_pressure(NULL));
        return 0;
    }
    VkCtx c = {0};
    c.props.deviceType = atoi(argv[1]) ? VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU : VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
    c.mem_props.memoryHeapCount = 2;
    c.mem_props.memoryHeaps[0].size = strtoull(argv[2], NULL, 10) << 20;
    c.mem_props.memoryHeaps[0].flags = VK_MEMORY_HEAP_DEVICE_LOCAL_BIT;
    c.mem_props.memoryHeaps[1].size = 16384ull << 20;
    c.mem_props.memoryHeaps[1].flags = 0;
    if (argc > 3) {
        c.mem_props.memoryHeapCount = 3;
        c.mem_props.memoryHeaps[2].size = strtoull(argv[3], NULL, 10) << 20;
        c.mem_props.memoryHeaps[2].flags = VK_MEMORY_HEAP_DEVICE_LOCAL_BIT;
    }
    printf("%d\n", default_tex_pressure(&c));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int default_tex_pressure(")
    return srccut.build(tmp_path_factory.mktemp("pressure"), HARNESS, {"pressure.inc": cut})


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["null"], "0"),
        (["0", "7765"], "0"),        # Iris Xe / UMA 16 GB
        (["1", "4035"], "0"),        # GTX 1050 Ti 4 GB
        (["1", "4096"], "0"),        # 4 GiB boundary
        (["1", "6144"], "1"),        # RTX 2060 6 GB
        (["1", "7168"], "1"),        # RX 580 8 GB
        (["1", "7910", "214"], "1"), # RTX 5050 8 GB + BAR heap
        (["1", "7989", "256"], "1"), # RTX 2070 SUPER 8 GB + 256 MiB BAR heap
        (["1", "8192"], "1"),        # 8 GiB boundary
        (["1", "12011"], "0"),       # RTX 4070 SUPER 12 GB
        (["1", "16304"], "0"),       # RX 9070 XT 16 GB
    ],
)
def test_default_tex_pressure_by_gpu(exe: Path, args: list[str], expected: str) -> None:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == expected
