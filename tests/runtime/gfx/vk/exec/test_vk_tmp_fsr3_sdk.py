"""The shaders the built-in FSR 3.1 (runtime/gfx/vk/exec/vk_tmp_fsr3_sdk.cpp) hands the FidelityFX SDK, cut from the real source with
stand-ins for the generated header's tables: with the SDK's HDR option the two accumulate passes, the only ones that differ,
come from the HDR table, the others from the common one; an unknown pass is refused.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_tmp_fsr3_sdk.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_tmp_fsr3_sdk.cpp"
SDK = ROOT / "third_party/FidelityFX/sdk"
BLOBS = ROOT / "third_party/FidelityFX/spirv/ffx_fsr3upscaler_vk.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) ((void)0)
typedef int FfxErrorCode, FfxEffect, FfxPass, FfxBindStage;
typedef struct { const char *data; } FfxShaderBlob;
enum { FFX_OK = 0, FFX_ERROR_INVALID_ARGUMENT = 1, FFX_EFFECT_FSR3UPSCALER = 5, FFX_FSR3UPSCALER_PASS_ACCUMULATE = 6,
       FFX_FSR3UPSCALER_PASS_ACCUMULATE_SHARPEN = 7, FFX_FSR3UPSCALER_PASS_COUNT = 12 };
static const FfxShaderBlob ffx_fu_blobs[2][12] = {{{"0"}, {"1"}, {"2"}, {"3"}, {"4"}, {"5"}, {"6"}, {"7"}, {"8"}, {"9"}, {"10"}, {0}}};
static const FfxShaderBlob ffx_fu_hdr_blobs[2] = {{"6 hdr"}, {"7 hdr"}};
#include "blob.inc"
int main(int argc, char **argv) {   /* the SDK's options, then passes */
    for (int i = 2; i < argc; i++) {
        FfxShaderBlob b = {0};
        int e = ffxGetPermutationBlobByIndex(FFX_EFFECT_FSR3UPSCALER, atoi(argv[i]), 0, (uint32_t)atoi(argv[1]), &b);
        printf("%s\n", e == FFX_OK ? b.data : "refused");
    }
}
"""


@pytest.fixture(scope="module")
def blob(tmp_path_factory: pytest.TempPathFactory):
    cut = srccut.function(SOURCE, 'extern "C" FfxErrorCode ffxGetPermutationBlobByIndex(').replace('extern "C" ', "static ")
    cut = cut.replace("FfxBindStage,", "FfxBindStage stage,")
    exe = srccut.build(tmp_path_factory.mktemp("blob"), HARNESS, {"blob.inc": cut}, flags=("-std=gnu11", "-Wall"))
    return lambda *a: srccut.run(exe, *map(str, a)).stdout.splitlines()


def hdr_option() -> int:
    text = (SDK / "src/components/fsr3upscaler/ffx_fsr3upscaler_private.h").read_text(encoding="utf-8")
    m = re.search(r"PERMUTATION_HDR_COLOR_INPUT\s*=\s*\(1 << (\d+)\)", text)
    assert m
    return 1 << int(m[1])


def test_the_accumulate_passes_have_their_hdr_shaders(blob) -> None:
    assert blob(hdr_option(), 0, 6, 7, 8, 11) == ["0", "6 hdr", "7 hdr", "8", "refused"]
    assert blob(0, 6, 7) == ["6", "7"]


def test_only_the_accumulate_passes_read_the_option() -> None:
    """A pass that began to read it would need its HDR shader in the generated header too."""
    readers = {p.name for p in (SDK / "include/FidelityFX/gpu/fsr3upscaler").glob("*.h") if "OPTION_HDR_COLOR_INPUT" in p.read_text("utf-8")}
    assert readers == {"ffx_fsr3upscaler_accumulate.h", "ffx_fsr3upscaler_upsample.h"}
    assert "ffx_fu_hdr_blobs[2]" in BLOBS.read_text(encoding="utf-8")
