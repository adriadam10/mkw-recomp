"""The variable rate shading mask (runtime/shaders/vrs/vrs_mask.comp, MKW_VRS) run on the CPU: its real source over a
small picture, built as C++ with the few GLSL types and calls it uses (no GPU needed).

- a flat picture is shaded two pixels at once on both axes, and a step under the limit too;
- a tile with an edge keeps every pixel across it, and only on that axis: an edge between two columns leaves the rows
  coarse;
- one thin line in a flat tile of 16 keeps it whole, for the busiest block of 4x4 decides;
- the same step counts more in a dark place than in a bright one;
- a tile already coarse stays so up to a slightly larger step, and not when the image holds no rates yet;
- tiles past the picture repeat its edge.

Usage: uv run pytest tests/runtime/shaders/vrs/test_vrs_mask.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/shaders/vrs/vrs_mask.comp"
W, H = 32, 32
FULL, ROWS, COLUMNS = 0, 1, 4   # one pixel each; two rows at once; two columns at once

SHIM = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
typedef unsigned uint;
struct vec3 { float x, y, z; explicit vec3(float a) : x(a), y(a), z(a) {} vec3(float a, float b, float c) : x(a), y(b), z(c) {} };
struct ivec2 { int x, y; ivec2(int a, int b) : x(a), y(b) {} };
struct uvec4 { uint r; explicit uvec4(uint a) : r(a) {} };
struct Texel { vec3 rgb; };
static float dot(vec3 a, vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static float max(float a, float b) { return fmaxf(a, b); }
static int clamp(int x, int lo, int hi) { return x < lo ? lo : x > hi ? hi : x; }
static vec3 clamp(vec3 c, vec3 lo, vec3 hi) {
    return vec3(fminf(fmaxf(c.x, lo.x), hi.x), fminf(fmaxf(c.y, lo.y), hi.y), fminf(fmaxf(c.z, lo.z), hi.z));
}
static float picture[H][W];
static uint rates[8][8];
static const int src = 0, rate = 0;
static Texel texelFetch(int, ivec2 p, int) { return {vec3(picture[p.y][p.x])}; }
static uvec4 imageLoad(int, ivec2 p) { return uvec4(rates[p.y][p.x]); }
static void imageStore(int, ivec2 p, uvec4 v) { rates[p.y][p.x] = v.r; }
static struct { ivec2 xy; } gl_GlobalInvocationID = {ivec2(0, 0)};
static int w = W, h = H, tile, fresh;
static float limit;
#include "shader.inc"
int main(int argc, char **argv) {   // TILE LIMIT FRESH BEFORE, then the picture
    if (argc != 5 + W * H) return 1;
    tile = atoi(argv[1]), limit = (float)atof(argv[2]), fresh = atoi(argv[3]);
    for (int i = 0; i < 64; i++) rates[i / 8][i % 8] = (uint)atoi(argv[4]);
    for (int i = 0; i < W * H; i++) picture[i / W][i % W] = (float)atof(argv[5 + i]);
    for (int y = 0; y < 8; y++)
        for (int x = 0; x < 8; x++) gl_GlobalInvocationID.xy = ivec2(x, y), shader_main();
    for (int i = 0; i < 64; i++) printf("%u\n", rates[i / 8][i % 8]);
    return 0;
}
"""


def as_cpp(glsl: str) -> str:
    """The shader's body with what C++ spells otherwise."""
    body = glsl[glsl.index("const int BLOCK"):].replace("void main()", "static void shader_main()")
    body = body.replace("ivec2(gl_GlobalInvocationID.xy)", "gl_GlobalInvocationID.xy")
    return re.sub(r"(?<![\w.])(\d+\.\d+)", r"\1f", body)


@pytest.fixture(scope="module")
def mask(tmp_path_factory):
    exe = srccut.build(tmp_path_factory.mktemp("vrs"), f"#define W {W}\n#define H {H}\n{SHIM}",
                       {"shader.inc": as_cpp(SOURCE.read_text(encoding="utf-8"))}, flags=("-x", "c++", "-std=c++17"))

    def run(picture: list[list[float]], tile: int = 8, limit: float = 0.05, fresh: int = 1,
            before: int = 0) -> list[list[int]]:
        args = [tile, limit, fresh, before, *(v for row in picture for v in row)]
        out = [int(v) for v in srccut.run(exe, *[str(a) for a in args]).stdout.split()]
        return [out[y * 8:(y + 1) * 8] for y in range(8)]

    return run


def flat(value: float = 0.5) -> list[list[float]]:
    return [[value] * W for _ in range(H)]


def stripes(low: float, high: float) -> list[list[float]]:
    """Columns that alternate between two values: a step at every pixel of x, none in y."""
    return [[high if x % 2 else low for x in range(W)] for _ in range(H)]


@pytest.mark.parametrize("tile", [8, 16])
def test_flat_is_coarse_everywhere(mask, tile):
    assert mask(flat(), tile) == [[ROWS | COLUMNS] * 8] * 8   # the tiles past the picture too
    assert mask(stripes(0.5, 0.501), tile)[0][0] == ROWS | COLUMNS


def test_an_edge_keeps_its_own_axis_and_tile(mask):
    picture = [[1.0 if x >= 4 else 0.0 for x in range(W)] for _ in range(H)]
    out = mask(picture)
    assert out[0][0] == ROWS
    assert out[0][1] == ROWS | COLUMNS
    turned = [list(row) for row in zip(*picture)]
    assert mask(turned)[0][0] == COLUMNS


def test_one_thin_line_keeps_a_large_tile(mask):
    picture = flat()
    for y in range(H):
        picture[y][13] = 0.7
    assert mask(picture, 16)[0][0] == ROWS


def test_a_step_counts_against_the_brightness_around_it(mask):
    assert mask(stripes(0.80, 0.83))[0][0] == ROWS | COLUMNS
    assert mask(stripes(0.10, 0.13))[0][0] == ROWS


def test_a_coarse_tile_stays_a_little_longer(mask):
    picture = stripes(0.50, 0.532)   # a step of 0.032 over 0.566: 5.7 %, between the limit and 1.3 times it
    assert mask(picture, fresh=0, before=FULL)[0][0] == ROWS
    assert mask(picture, fresh=0, before=ROWS | COLUMNS)[0][0] == ROWS | COLUMNS
    assert mask(picture, fresh=1, before=ROWS | COLUMNS)[0][0] == ROWS
