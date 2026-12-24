"""The block-linear copies of runtime/gfx/nvn/tex/tex_deswizzle.c (nvn_bl_offset, tex_bl_copy), cut from the real source
and checked byte by byte against a reference written here from the layout's description:

- a GOB is 64 bytes x 8 rows; inside it Switch 2 puts x bits 0-3 at offset bits 0-3, y bit 0 at 4, y bit 1 at 5, x bit
  4 at 6, y bit 2 at 7 and x bit 5 at 8 (bits 5 and 6 swapped against the Tegra X1: its order gave MKW's textures in
  interleaved 16-byte strips); blocks are 1 GOB wide, 2^th GOBs high and 2^td deep, y then z inside a block, and fill
  the level x, then y, then z.
- the copy to linear and back gives every byte of rows that are not a whole number of GOBs wide (the partial GOB at
  a row's end) and of levels whose height or depth is not a whole number of blocks; so does the copy of a part of a
  level (nvn_texels_box) from any byte and row, which leaves the rest of the storage alone.
- all of it again with the four rows at a time of runtime/platform/avx512.h, on a CPU with AVX-512.

Usage: uv run pytest tests/runtime/gfx/nvn/tex/test_tex_deswizzle.py
"""

from __future__ import annotations

import platform
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/tex/tex_deswizzle.c"
AVX512 = ROOT / "runtime/platform/avx512.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "avx512.h"
#ifdef __x86_64__
int rt_avx512;
#endif
#include "bl.inc"

// what nvn_texels_box asks of the texture: one block-linear level of argv's shape
typedef struct { int samples, target, width, height, format; } nvn_texdesc;
static uint32_t G_row, G_rows, G_slices;
static unsigned G_th, G_td;
static int nvn_tex_is_linear(const nvn_texdesc *d) { return (void)d, 0; }
static int nvn_fmt_bpb(int f, int *bw, int *bh) { return (void)f, *bw = *bh = 1, 1; }
static uint32_t nvn_tex_linear_stride(const nvn_texdesc *d) { return (void)d, 0; }
static int nvn_deswizzle_geom(const nvn_texdesc *d, unsigned level, unsigned layer, uint32_t *row_bytes, uint32_t *rows,
                              uint32_t *slices, uint64_t *base, unsigned *th, unsigned *td, uint32_t *bpb) {
    (void)d, (void)level, (void)layer;
    *row_bytes = G_row, *rows = G_rows, *slices = G_slices, *base = 0, *th = G_th, *td = G_td, *bpb = 1;
    return 0;
}
#include "box.inc"

// every box from a few corners, both ways, against nvn_bl_offset byte by byte; the bytes that came out wrong
static size_t boxes(uint8_t *bl, size_t size) {
    static const uint32_t xs[] = {0, 3, 16, 50, 64, 100}, ys[] = {0, 1, 4, 6}, ws[] = {1, 16, 64, 90, 192, 500}, hs[] = {1, 4, 7, 30};
    nvn_texdesc d = {1, 1, 0, 0, 0};
    uint8_t *want = malloc(size), *got = malloc(size), *q = malloc(600 * 40);
    size_t bad = 0;
    for (int i = 0; i < 6 * 4 * 6 * 4; i++) {
        uint32_t x = xs[i % 6], y = ys[i / 6 % 4], w = ws[i / 24 % 6], h = hs[i / 144], z = (uint32_t)i % G_slices;
        if (x >= G_row || y >= G_rows) continue;
        if (w > G_row - x) w = G_row - x;
        if (h > G_rows - y) h = G_rows - y;
        size_t pitch = w + (size_t)(i % 3);
        memset(q, 0xEE, 600 * 40);
        bad += nvn_texels_box(&d, 0, 0, x, y, z, w, h, bl, q, pitch, 1) != 0;
        for (uint32_t r = 0; r < h; r++)
            for (size_t c = 0; c < pitch; c++)
                bad += q[r * pitch + c] != (c < w ? bl[nvn_bl_offset(x + (uint32_t)c, y + r, z, G_row, G_rows, G_th, G_td)] : 0xEE);
        for (size_t k = 0; k < pitch * h; k++) q[k] = (uint8_t)(k * 31 + 7);
        memcpy(want, bl, size), memcpy(got, bl, size);
        for (uint32_t r = 0; r < h; r++)
            for (uint32_t c = 0; c < w; c++) want[nvn_bl_offset(x + c, y + r, z, G_row, G_rows, G_th, G_td)] = q[r * pitch + c];
        bad += nvn_texels_box(&d, 0, 0, x, y, z, w, h, got, q, pitch, 0) != 0;
        bad += memcmp(got, want, size) != 0;
    }
    return bad;
}

static uint8_t pattern(uint64_t i) { return (uint8_t)((i * 2654435761u) >> 13); }

int main(int argc, char **argv) {
    (void)argc;
    uint32_t row_bytes = (uint32_t)atoi(argv[1]), rows = (uint32_t)atoi(argv[2]), slices = (uint32_t)atoi(argv[3]);
    unsigned th = (unsigned)atoi(argv[4]), td = (unsigned)atoi(argv[5]);
    G_row = row_bytes, G_rows = rows, G_slices = slices, G_th = th, G_td = td;
#ifdef __x86_64__
    __builtin_cpu_init();
    rt_avx512 = !strcmp(argv[6], "avx512");
    if (rt_avx512 && !(__builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512bw") && __builtin_cpu_supports("avx512dq") &&
                       __builtin_cpu_supports("avx512vl")))
        return printf("no avx512\n"), 0;
#else
    if (!strcmp(argv[6], "avx512")) return printf("no avx512\n"), 0;
#endif
    uint32_t gx = (row_bytes + 63) / 64, by = (rows + (8u << th) - 1) / (8u << th), bz = (slices + (1u << td) - 1) >> td;
    size_t size = (size_t)gx * by * bz * (512u << th << td), pitch = row_bytes + 3;
    uint8_t *bl = malloc(size), *lin = calloc(pitch, (size_t)rows * slices), *back = calloc(size, 1);
    for (size_t i = 0; i < size; i++) bl[i] = pattern(i);
    tex_bl_copy(bl, lin, pitch, row_bytes, rows, slices, th, td, 1);
    tex_bl_copy(back, lin, pitch, row_bytes, rows, slices, th, td, 0);
    printf("size %zu\n", size);
    for (uint32_t r = 0; r < rows * slices; r++) {
        for (uint32_t x = 0; x < row_bytes; x++) printf("%02x", lin[(size_t)r * pitch + x]);
        printf("\n");
    }
    size_t wrong = 0;
    for (size_t i = 0; i < size; i++) wrong += back[i] && back[i] != bl[i];
    printf("back %zu\n", wrong);
    printf("boxes %zu\n", boxes(bl, size));
    // three offsets the reference also gives
    printf("off %llu %llu %llu\n", (unsigned long long)nvn_bl_offset(0, 0, 0, row_bytes, rows, th, td),
           (unsigned long long)nvn_bl_offset(row_bytes - 1, rows - 1, slices - 1, row_bytes, rows, th, td),
           (unsigned long long)nvn_bl_offset(17, 5, 0, row_bytes, rows, th, td));
    return 0;
}
"""


def pattern(i: int) -> int:
    return ((i * 2654435761) & 0xFFFFFFFF) >> 13 & 0xFF


def bit(v: int, b: int) -> int:
    return v >> b & 1


def gob(x: int, y: int) -> int:
    """Byte offset inside a GOB: x bits 0-3, y0, y1, x4, y2, x5 from the low bit up."""
    return (x & 15) | bit(y, 0) << 4 | bit(y, 1) << 5 | bit(x, 4) << 6 | bit(y, 2) << 7 | bit(x, 5) << 8


def offset(x: int, y: int, z: int, row_bytes: int, rows: int, th: int, td: int) -> int:
    bh, bd = 1 << th, 1 << td
    gobs_x = -(-row_bytes // 64)
    blocks_y = -(-rows // (8 * bh))
    block = 512 * bh * bd
    block_index = (z // bd) * gobs_x * blocks_y + (y // (8 * bh)) * gobs_x + x // 64
    gob_in_block = (z % bd) * bh + (y % (8 * bh)) // 8
    return block_index * block + gob_in_block * 512 + gob(x, y)


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "static uint32_t gob_off(", "int nvn_deswizzle_rows(")
    cut = cut.replace(srccut.between(SOURCE, "static uint32_t mip(", "// nvn_bl_offset per row"), "")  # needs nvn_tex.h
    box = "static uint64_t nvn_texels_box_bl;\n" + srccut.function(SOURCE, "static inline void bl_copy_span(")
    box += srccut.function(SOURCE, "int nvn_texels_box(")
    cuts = {"bl.inc": cut, "box.inc": box, "avx512.h": AVX512.read_text(encoding="utf-8")}
    v3 = ("-march=x86-64-v3",) if platform.machine().lower() in ("x86_64", "amd64") else ()  # as the runtime is
    return srccut.build(tmp_path_factory.mktemp("bl"), HARNESS, cuts, flags=("-std=gnu11", *v3))


@pytest.mark.parametrize("simd", ["plain", "avx512"])
@pytest.mark.parametrize(
    ("row_bytes", "rows", "slices", "th", "td"),
    [
        (256, 32, 1, 2, 0),  # whole GOBs and blocks
        (200, 20, 1, 1, 0),  # a partial GOB (8 bytes) at each row's end, a partial block row
        (40, 9, 1, 0, 0),  # under one GOB wide
        (128, 12, 3, 1, 1),  # 3D: slices in blocks two deep, the last block half full
        (400, 38, 2, 1, 1),  # whole GOBs, a partial one, rows left over after the last four
    ],
)
def test_deswizzle_matches_the_layout(
    exe: Path, simd: str, row_bytes: int, rows: int, slices: int, th: int, td: int
) -> None:
    r = srccut.run(exe, str(row_bytes), str(rows), str(slices), str(th), str(td), simd)
    assert r.returncode == 0, r.stderr
    if r.stdout.strip() == "no avx512":
        pytest.skip("a CPU without AVX-512")
    lines = r.stdout.splitlines()
    size = int(lines[0].split()[1])
    lin = lines[1 : 1 + rows * slices]
    for rr, line in enumerate(lin):
        z, y = divmod(rr, rows)
        want = "".join(f"{pattern(offset(x, y, z, row_bytes, rows, th, td)):02x}" for x in range(row_bytes))
        assert line == want, (rr, line[:64], want[:64])
    assert lines[1 + rows * slices] == "back 0"  # the copy back puts every byte where it came from
    assert lines[2 + rows * slices] == "boxes 0"
    assert size % 512 == 0
    offs = list(map(int, lines[-1].split()[1:]))
    assert offs == [
        0,
        offset(row_bytes - 1, rows - 1, slices - 1, row_bytes, rows, th, td),
        offset(17, 5, 0, row_bytes, rows, th, td),
    ]
