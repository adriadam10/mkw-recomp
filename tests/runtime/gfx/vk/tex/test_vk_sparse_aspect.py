"""The aspect of a sparse image's tiles (sparse_aspect of runtime/gfx/vk/tex/vk_sparse.c), cut out of the source: depth
for a depth format whatever the driver reports, the driver's for the rest.

Why: lavapipe reports COLOR for D16, and with it every bind of and copy into the shadow array was invalid (26/12/2026).

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_aspect.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/tex/vk_sparse.c"

HARNESS = r"""
#include <stdio.h>
// vulkan_core.h's values: the CI's machines have no Vulkan headers
typedef unsigned VkImageAspectFlags;
typedef enum { VK_FORMAT_D16_UNORM = 124, VK_FORMAT_X8_D24_UNORM_PACK32 = 125, VK_FORMAT_D32_SFLOAT = 126,
               VK_FORMAT_D24_UNORM_S8_UINT = 129, VK_FORMAT_BC7_UNORM_BLOCK = 145 } VkFormat;
enum { VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_ASPECT_STENCIL_BIT = 4 };
#include "aspect.inc"
int main(void) {
    printf("%u %u %u %u %u\n", sparse_aspect(VK_FORMAT_D16_UNORM, VK_IMAGE_ASPECT_COLOR_BIT),
           sparse_aspect(VK_FORMAT_X8_D24_UNORM_PACK32, 0), sparse_aspect(VK_FORMAT_D32_SFLOAT, VK_IMAGE_ASPECT_DEPTH_BIT),
           sparse_aspect(VK_FORMAT_BC7_UNORM_BLOCK, VK_IMAGE_ASPECT_COLOR_BIT),
           sparse_aspect(VK_FORMAT_D24_UNORM_S8_UINT, VK_IMAGE_ASPECT_STENCIL_BIT));
    return 0;
}
"""


def test_the_format_decides_for_depth(tmp_path: Path) -> None:
    body = srccut.function(SOURCE, "static VkImageAspectFlags sparse_aspect(VkFormat f, VkImageAspectFlags driver) {")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"aspect.inc": body}))
    assert r.returncode == 0, r.stderr
    color, depth, stencil = 1, 2, 4
    assert [int(x) for x in r.stdout.split()] == [depth, depth, depth, color, stencil]
