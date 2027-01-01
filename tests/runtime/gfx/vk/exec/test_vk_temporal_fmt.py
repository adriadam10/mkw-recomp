"""The format of the temporal upscaler's own picture (runtime/gfx/vk/exec/vk_temporal.c out_format), cut from the real source with the GPU's answer scripted: FSR 3.1 writes R11G11B10F when the game's target has that format and the GPU can store to it; any other target, engine or GPU, CAS after it and MKW_TEMPORAL_R11=0 keep RGBA16F.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_temporal_fmt.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_temporal.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_temporal.h"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>

typedef enum { VK_FORMAT_R8G8B8A8_UNORM = 37, VK_FORMAT_R16G16B16A16_SFLOAT = 97, VK_FORMAT_B10G11R11_UFLOAT_PACK32 = 122 } VkFormat;
typedef struct { unsigned linearTilingFeatures, optimalTilingFeatures, bufferFeatures; } VkFormatProperties;
enum { VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT = 1, VK_FORMAT_FEATURE_STORAGE_IMAGE_BIT = 2 };
typedef struct { int phys; } VkCtx;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static int knob, storable;
static void rt_log(const char *s) { (void)s; }
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return knob; }
static void vkGetPhysicalDeviceFormatProperties(int phys, VkFormat f, VkFormatProperties *fp) {
    (void)phys;
    fp->linearTilingFeatures = fp->bufferFeatures = ~0u;
    fp->optimalTilingFeatures = VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT |
                                (f != VK_FORMAT_B10G11R11_UFLOAT_PACK32 || storable ? VK_FORMAT_FEATURE_STORAGE_IMAGE_BIT : 0);
}

#include "fmt.inc"

int main(int argc, char **argv) {   /* knob storable, then engine and target pairs */
    knob = atoi(argv[1]), storable = atoi(argv[2]);
    struct { int engine; float cas; } T = {VK_TMP_FSR3, (float)atof(argv[3])};
    for (int i = 4; i + 1 < argc; i += 2) {
        struct { VkFormat format; } target = {(VkFormat)atoi(argv[i + 1])}, *out = &target;
        T.engine = atoi(argv[i]);
#include "of.inc"
        printf("%d ", of);
    }
    return 0;
}
"""

R11, RGBA16F, RGBA8 = 122, 97, 37
FSR3, DLSS, FSR4, XESS = 2, 1, 3, 4


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "fmt.inc": srccut.between(HEADER, "enum { VK_TMP_OFF", "\n")
        + "\n"
        + srccut.function(SOURCE, "static VkFormat out_format(int engine, VkFormat target) {"),
        "of.inc": srccut.between(SOURCE, "    VkFormat of = ", "    if (!own_image(&R.outimg"),
    }
    return srccut.build(tmp_path_factory.mktemp("fmt"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("knob", "storable", "cas", "pairs", "want"),
    [
        (1, 1, -1, [(FSR3, R11), (FSR3, RGBA8), (FSR3, RGBA16F)], [R11, RGBA16F, RGBA16F]),
        (1, 1, -1, [(DLSS, R11), (FSR4, R11), (XESS, R11)], [RGBA16F] * 3),  # closed libraries
        (1, 1, 0.5, [(FSR3, R11)], [RGBA16F]),  # CAS reads and writes RGBA16F
        (1, 0, -1, [(FSR3, R11)], [RGBA16F]),  # the GPU cannot store to it
        (0, 1, -1, [(FSR3, R11)], [RGBA16F]),
    ],
)
def test_fsr3_writes_the_targets_format(exe: Path, knob: int, storable: int, cas: float, pairs, want) -> None:
    args = [str(x) for pair in pairs for x in pair]
    r = srccut.run(exe, str(knob), str(storable), str(cas), *args)
    assert r.returncode == 0, r.stderr
    assert [int(x) for x in r.stdout.split()] == want
