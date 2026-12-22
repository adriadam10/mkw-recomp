"""The block-linear copies of runtime/gfx/nvn/tex/tex_deswizzle.c (nvn_bl_offset, tex_bl_copy), cut from the real source
and checked byte by byte against a reference written here from the layout's description:

- a GOB is 64 bytes x 8 rows; inside it Switch 2 puts x bits 0-3 at offset bits 0-3, y bit 0 at 4, y bit 1 at 5, x bit
  4 at 6, y bit 2 at 7 and x bit 5 at 8 (bits 5 and 6 swapped against the Tegra X1: its order gave MKW's textures in
  interleaved 16-byte strips); blocks are 1 GOB wide, 2^th GOBs high and 2^td deep, y then z inside a block, and fill
  the level x, then y, then z.
- the copy to linear and back gives every byte of rows that are not a whole number of GOBs wide (the partial GOB at
  a row's end) and of levels whose height or depth is not a whole number of blocks.
- a box of a level (bl_box: ReadTexels, WriteTexels, CopyTextureToTexture's small levels) has the same bytes as the
  level's copy, whatever part of a GOB it starts and ends in, writes nothing outside, and goes back the same.

Usage: uv run pytest tests/runtime/gfx/nvn/tex/test_tex_deswizzle.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/tex/tex_deswizzle.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bl.inc"

static uint8_t pattern(uint64_t i) { return (uint8_t)((i * 2654435761u) >> 13); }

int main(int argc, char **argv) {
    (void)argc;
    uint32_t row_bytes = (uint32_t)atoi(argv[1]), rows = (uint32_t)atoi(argv[2]), slices = (uint32_t)atoi(argv[3]);
    unsigned th = (unsigned)atoi(argv[4]), td = (unsigned)atoi(argv[5]);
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
    // boxes against the level's own copy, both ways: every start and width near a segment's or a GOB's edge
    static const uint32_t at[] = {0, 1, 15, 16, 47, 63, 64, 65, 100}, len[] = {1, 8, 16, 17, 64, 65, 80, 129, 200};
    size_t box_bad = 0, boxes = 0, bp = 300;
    uint8_t *box = malloc(bp * rows), *bl2 = malloc(size), *lin2 = malloc(pitch * rows * slices);
    for (int i = 0; i < 81; i++) {
        uint32_t x = at[i / 9], w = len[i % 9], y = (uint32_t)i % rows, h = rows - y, z = (uint32_t)i % slices;
        if (x + w > row_bytes) continue;
        boxes++, memset(box, 0xA5, bp * rows), memset(bl2, 0, size);
        bl_box(bl, box, bp, x, y, z, w, h, row_bytes, rows, th, td, 1);
        for (uint32_t r = 0; r < h; r++)
            for (uint32_t c = 0; c < bp; c++)
                box_bad += box[r * bp + c] != (c < w ? lin[((size_t)z * rows + y + r) * pitch + x + c] : 0xA5);
        bl_box(bl2, box, bp, x, y, z, w, h, row_bytes, rows, th, td, 0);
        memset(lin2, 0, pitch * rows * slices);
        tex_bl_copy(bl2, lin2, pitch, row_bytes, rows, slices, th, td, 1);
        for (uint32_t r = 0; r < rows * slices; r++)
            for (uint32_t c = 0; c < row_bytes; c++) {
                int in = r / rows == z && r % rows >= y && c >= x && c < x + w;
                box_bad += lin2[(size_t)r * pitch + c] != (in ? lin[(size_t)r * pitch + c] : 0);
            }
    }
    printf("box %zu of %zu\n", box_bad, boxes);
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
    return srccut.build(tmp_path_factory.mktemp("bl"), HARNESS, {"bl.inc": cut})


@pytest.mark.parametrize(
    ("row_bytes", "rows", "slices", "th", "td"),
    [
        (256, 32, 1, 2, 0),  # whole GOBs and blocks
        (200, 20, 1, 1, 0),  # a partial GOB (8 bytes) at each row's end, a partial block row
        (40, 9, 1, 0, 0),  # under one GOB wide
        (128, 12, 3, 1, 1),  # 3D: slices in blocks two deep, the last block half full
    ],
)
def test_deswizzle_matches_the_layout(exe: Path, row_bytes: int, rows: int, slices: int, th: int, td: int) -> None:
    r = srccut.run(exe, str(row_bytes), str(rows), str(slices), str(th), str(td))
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    size = int(lines[0].split()[1])
    lin = lines[1 : 1 + rows * slices]
    for rr, line in enumerate(lin):
        z, y = divmod(rr, rows)
        want = "".join(f"{pattern(offset(x, y, z, row_bytes, rows, th, td)):02x}" for x in range(row_bytes))
        assert line == want, (rr, line[:64], want[:64])
    assert lines[1 + rows * slices] == "back 0"  # the copy back puts every byte where it came from
    bad, tried = lines[2 + rows * slices].removeprefix("box ").split(" of ")
    assert bad == "0" and int(tried) >= (4 if row_bytes < 64 else 20)
    assert size % 512 == 0
    offs = list(map(int, lines[-1].split()[1:]))
    assert offs == [
        0,
        offset(row_bytes - 1, rows - 1, slices - 1, row_bytes, rows, th, td),
        offset(17, 5, 0, row_bytes, rows, th, td),
    ]
