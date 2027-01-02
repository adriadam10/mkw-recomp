"""The texel decoding of MKW_DUMP's images in runtime/gfx/vk/diag/vk_dump_img.c (decode, ufloat, sext), cut from the real
source: what the dump's PNGs and statistics say a target holds, against the values Vulkan's formats define.

- packed formats: A2B10G10R10 (red in the low bits) and A2R10G10B10, B10G11R11 unsigned floats (normal, denormal,
  infinity), E5B9G9R9 with its shared exponent, R5G6B5 (red in the high bits), D16, D24 in the low 24 bits, D32F.
- by component: UNORM, SNORM clamped at -1, UINT, SINT, half floats with their sign, BGRA swapped to RGBA.

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_dump_img.py
"""

from __future__ import annotations

from pathlib import Path
import struct

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_dump_img.c"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkFormat;
typedef struct Fmt { VkFormat vk; const char *name; uint8_t bytes, nc, bits, kind, bgr; } Fmt;

#include "img.inc"

static const char *KINDS[] = {"unorm", "snorm", "uint", "sint", "float", "rgb10a2", "bgr10a2", "rg11b10", "e5",
                              "r5g6b5", "d16", "d24", "d32f"};
int main(int argc, char **argv) {
    (void)argc;
    Fmt f = {0};
    for (int k = 0; k < 13; k++)
        if (!strcmp(argv[1], KINDS[k])) f.kind = (uint8_t)k;
    f.bits = (uint8_t)atoi(argv[2]), f.nc = (uint8_t)atoi(argv[3]), f.bgr = (uint8_t)atoi(argv[4]);
    uint8_t p[16] = {0};
    for (size_t i = 0; i < strlen(argv[5]) / 2; i++) sscanf(argv[5] + 2 * i, "%2hhx", &p[i]);
    float o[4];
    decode(&f, p, o);
    printf("%.9g %.9g %.9g %.9g\n", o[0], o[1], o[2], o[3]);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "enum { K_UNORM, K_SNORM,", "#define F(v, n, by, nc, bi, k)")
    cut += "".join(srccut.function(SOURCE, h) for h in ("static float ufloat(", "void decode("))
    cut = cut.replace("void decode(", srccut.function(SOURCE, "static int32_t sext(") + "void decode(", 1)
    return srccut.build(tmp_path_factory.mktemp("img"), HARNESS, {"img.inc": cut}, flags=("-std=gnu11",))


def decode(exe: Path, kind: str, bits: int, nc: int, raw: bytes, bgr: int = 0) -> list[float]:
    return [float(v) for v in srccut.output(exe, kind, str(bits), str(nc), str(bgr), raw.hex()).split()]


def u32(v: int) -> bytes:
    return struct.pack("<I", v)


def test_packed_formats(exe: Path) -> None:
    v = 1023 | 512 << 10 | 0 << 20 | 3 << 30
    assert decode(exe, "rgb10a2", 10, 4, u32(v)) == pytest.approx([1, 512 / 1023, 0, 1])
    assert decode(exe, "bgr10a2", 10, 4, u32(v)) == pytest.approx([0, 512 / 1023, 1, 1])
    # B10G11R11: red 1.0 (exponent 15, mantissa 0), green 0.5, blue a denormal of 1 << -19, then infinity in red
    v = (15 << 6) | (14 << 6) << 11 | 1 << 22
    assert decode(exe, "rg11b10", 11, 3, u32(v))[:3] == pytest.approx([1.0, 0.5, 2.0**-19])
    assert decode(exe, "rg11b10", 11, 3, u32(31 << 6))[0] == float("inf")
    # E5B9G9R9: exponent 16 -> scale 2^(16 - 24); mantissas 256, 128, 1
    v = 256 | 128 << 9 | 1 << 18 | 16 << 27
    assert decode(exe, "e5", 9, 3, u32(v))[:3] == pytest.approx([1.0, 0.5, 2.0**-8])
    assert decode(exe, "r5g6b5", 5, 3, struct.pack("<H", 31 << 11 | 0 << 5 | 0))[:3] == pytest.approx([1, 0, 0])
    assert decode(exe, "d16", 16, 1, struct.pack("<H", 65535))[0] == 1
    assert decode(exe, "d24", 24, 1, u32(0xFF000000 | 0x800000))[0] == pytest.approx(0x800000 / 0xFFFFFF)
    assert decode(exe, "d32f", 32, 1, struct.pack("<f", 0.25))[0] == 0.25


def test_by_component(exe: Path) -> None:
    assert decode(exe, "unorm", 8, 4, bytes([255, 0, 128, 51])) == pytest.approx([1, 0, 128 / 255, 0.2])
    assert decode(exe, "unorm", 8, 4, bytes([255, 0, 0, 255]), bgr=1) == pytest.approx([0, 0, 1, 1])
    assert decode(exe, "snorm", 8, 2, bytes([0x80, 0x7F])) == pytest.approx([-1, 1, 0, 1])  # -128 clamps to -1
    assert decode(exe, "snorm", 16, 1, struct.pack("<h", -16384))[0] == pytest.approx(-16384 / 32767)
    assert decode(exe, "uint", 16, 2, struct.pack("<HH", 65535, 7))[:2] == [65535, 7]
    assert decode(exe, "sint", 8, 1, bytes([0xFE]))[0] == -2
    assert decode(exe, "float", 16, 2, struct.pack("<ee", -2.5, 0.000061035156))[:2] == pytest.approx([-2.5, 2.0**-14])
    assert decode(exe, "float", 32, 1, struct.pack("<f", 3.5))[0] == 3.5
