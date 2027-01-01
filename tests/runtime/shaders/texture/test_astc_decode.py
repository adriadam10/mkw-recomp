"""The ASTC decoder's shader (runtime/shaders/texture/astc_decode.comp) run on the CPU: its real source built as C++
with the few GLSL types and calls it uses, dispatched by runtime/gfx/vk/tex/vk_astc.c's own line over the blocks that
runtime/probes/astc_probe.c makes (every kind of valid block, void extents, errors), into a buffer and into an image.

- the texels are the C decoder's (runtime/gfx/nvn/tex/tex_astc.c) for the 14 footprints, each written once, by no more
  workgroups than it takes: images that end inside a block and inside a group's strip of blocks, several layers, a
  region set off in its level;
- an image's texels are written in whole pieces of 8 x 2, the 64 bytes that lie together in the GPU's memory: 6x6 blocks
  wrote them in parts, which made their arrays 8 times slower to convert into an image in the PC's memory.

`mkw --probe-astc` is the first check on the player's GPU.

Usage: uv run pytest tests/runtime/shaders/texture/test_astc_decode.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SHADER = ROOT / "runtime/shaders/texture/astc_decode.comp"
HOST = ROOT / "runtime/gfx/vk/tex/vk_astc.c"
DECODER = ROOT / "runtime/gfx/nvn/tex/tex_astc.c"
PROBE = ROOT / "runtime/probes/astc_probe.c"
Rows = dict[tuple[int, ...], tuple[int, ...]]

# Writes the cases: for each footprint, linear and sRGB, a ragged image of layers and a whole one, with the texels that
# the C decoder gives
CASES = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "decoder.inc"
#include "blocks.inc"

static void one_case(FILE *f, uint32_t bw, uint32_t bh, uint32_t srgb, uint32_t nx, uint32_t ny, uint32_t layers,
                     uint32_t off) {
    uint32_t w = nx * bw - off, h = ny * bh - off, n = nx * ny, head[7] = {bw, bh, srgb, w, h, layers, off};
    uint8_t *blk = malloc((size_t)n * layers * 16), *rgba = malloc((size_t)w * h * 4);
    make_blocks(blk, (size_t)n * layers, bw, bh);
    fwrite(head, 4, 7, f), fwrite(blk, 16, (size_t)n * layers, f);
    for (uint32_t l = 0; l < layers; l++)
        astc_decode_ldr(blk + (size_t)l * n * 16, w, h, bw, bh, srgb, rgba), fwrite(rgba, 4, (size_t)w * h, f);
    free(blk), free(rgba);
}

int main(int argc, char **argv) {
    FILE *f = fopen(argv[argc - 1], "wb");
    for (int i = 0; i < 28; i++) {
        one_case(f, dims[i / 2][0], dims[i / 2][1], i & 1, 11, 13, 3, 1);
        one_case(f, dims[i / 2][0], dims[i / 2][1], i & 1, 8, 4, 1, 0);
    }
    fclose(f);
    for (int b = 0; b < NB; b++) printf("%d ", (int)g_bucket[b]);
    printf("%d %d\n", (int)g_void, (int)g_err);
    return 0;
}
"""

GPU = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned uint;
#define _Static_assert static_assert
struct uvec2 { uint x, y; uvec2() {} uvec2(uint a, uint b) : x(a), y(b) {} };
struct uvec3 { uint x, y, z; };
struct uvec4 {
    uint x, y, z, w;
    uvec4() {}
    explicit uvec4(uint a) : x(a), y(a), z(a), w(a) {}
    uvec4(uint a, uint b, uint c, uint d) : x(a), y(b), z(c), w(d) {}
    uint operator[](int i) const { return i == 0 ? x : i == 1 ? y : i == 2 ? z : w; }
};
struct ivec3 { int x, y, z; ivec3(int a, int b, int c) : x(a), y(b), z(c) {} };
struct ivec4 {
    int x, y, z, w;
    ivec4() {}
    explicit ivec4(int a) : x(a), y(a), z(a), w(a) {}
    ivec4(int a, int b, int c, int d) : x(a), y(b), z(c), w(d) {}
    int &operator[](int i) { return i == 0 ? x : i == 1 ? y : i == 2 ? z : w; }
};
static ivec4 operator<<(ivec4 a, int s) { return ivec4(a.x << s, a.y << s, a.z << s, a.w << s); }
static ivec4 operator|(ivec4 a, int b) { return ivec4(a.x | b, a.y | b, a.z | b, a.w | b); }
static ivec4 &operator*=(ivec4 &a, int b) { return a = ivec4(a.x * b, a.y * b, a.z * b, a.w * b); }
static ivec4 &operator+=(ivec4 &a, ivec4 b) { return a = ivec4(a.x + b.x, a.y + b.y, a.z + b.z, a.w + b.w); }
static int min(int a, int b) { return a < b ? a : b; }
static int max(int a, int b) { return a > b ? a : b; }
static int clamp(int v, int lo, int hi) { return min(max(v, lo), hi); }
static ivec4 clamp(ivec4 v, ivec4 lo, ivec4 hi) {
    return ivec4(clamp(v.x, lo.x, hi.x), clamp(v.y, lo.y, hi.y), clamp(v.z, lo.z, hi.z), clamp(v.w, lo.w, hi.w));
}
static uint bitfieldReverse(uint v) {
    uint r = 0;
    for (int i = 0; i < 32; i++) r |= (v >> i & 1u) << (31 - i);
    return r;
}
static uvec3 gl_WorkGroupID, gl_LocalInvocationID;

// The output: what each texel of the region got, how often, and what fell outside it; and the 8 x 2 pieces that the 64
// lanes touch in one turn of their loop without filling them.
static uint W, H, LAYERS, OFF, *got;
static uint8_t *times;
static int outside, idle, parts, turn[64], n_seen;
static struct { uint turn, x, y, z, n; } seen[256];
static void wrote(uint x, uint y, uint z, uint v) {
    uint t = (uint)turn[gl_LocalInvocationID.x]++;
    int i = 0;
    while (i < n_seen && !(seen[i].turn == t && seen[i].x == x >> 3 && seen[i].y == y >> 1 && seen[i].z == z)) i++;
    if (i == n_seen) seen[i].turn = t, seen[i].x = x >> 3, seen[i].y = y >> 1, seen[i].z = z, seen[i].n = 0, n_seen++;
    seen[i].n++;
    x -= OFF, y -= OFF, z -= OFF;
    if (x >= W || y >= H || z >= LAYERS) { outside++; return; }
    size_t at = ((size_t)z * H + y) * W + x;
    got[at] = v, times[at]++;
}
static int px_img;
static void imageStore(int, ivec3 p, uvec4 v) { wrote((uint)p.x, (uint)p.y, (uint)p.z, v.x); }
static struct {
    struct Texel {
        uint i;
        void operator=(uint v) { uint t = i - OFF; wrote(t % W + OFF, t / W % H + OFF, t / W / H + OFF, v); }
    };
    Texel operator[](uint i) { return Texel{i}; }
} px;

// A group's lanes run one after the other up to the first barrier, then all again up to the second, ...: what they did
// before it gives the same values again.
static int stop_at, passed, held;
#define barrier() do { if (++passed == stop_at) { held = 1; return; } } while (0)
#include "shader.inc"

static void dispatch(uint gx, uint gy, uint gz) {
    for (gl_WorkGroupID.z = 0; gl_WorkGroupID.z < gz; gl_WorkGroupID.z++)
        for (gl_WorkGroupID.y = 0; gl_WorkGroupID.y < gy; gl_WorkGroupID.y++)
            for (gl_WorkGroupID.x = 0; gl_WorkGroupID.x < gx; gl_WorkGroupID.x++) {
                // shared memory holds anything at first
                memset(s_w, 0xCD, sizeof s_w), memset(s_cv, 0xCD, sizeof s_cv), memset(s_e0, 0xCD, sizeof s_e0);
                memset(s_e1, 0xCD, sizeof s_e1), memset((void *)s_h, 0, sizeof s_h);
                memset(turn, 0, sizeof turn), n_seen = 0;
                for (stop_at = held = 1; held; stop_at++) {
                    held = 0;
                    for (uint l = 0; l < 64; l++) gl_LocalInvocationID.x = l, passed = 0, shader_main();
                }
                for (int i = 0; i < n_seen; i++) parts += seen[i].n != 16;
                idle += !n_seen;
            }
}

namespace host {
#include "tables.inc"
struct VkAstcRegion { uint32_t slices; };
static void vkCmdDispatch(int, uint gx, uint gy, uint gz) { dispatch(gx, gy, gz); }
static void record(uint32_t bw, uint32_t bh, uint32_t bx, uint32_t by, const VkAstcRegion *r) {
    int cb = 0;
#include "dispatch.inc"
}
}  // namespace host

int main(int argc, char **argv) {
    FILE *f = fopen(argv[argc - 1], "rb");
    static uint8_t t[(host::TAB_SIZE + 3) & ~3];
    host::fill_tables(t);
    tab = (uint *)t;
    uint32_t head[7];
    while (fread(head, 4, 7, f) == 7) {
        uint32_t bw = head[0], bh = head[1], bx = (head[3] + bw - 1) / bw, by = (head[4] + bh - 1) / bh;
        W = head[3], H = head[4], LAYERS = head[5], OFF = head[6];
        size_t n = (size_t)W * H * LAYERS, bad = 0, not_once = 0;
        uint *want = (uint *)malloc(n * 4);
        blk = (uvec4 *)malloc((size_t)bx * by * LAYERS * 16);
        size_t nb = (size_t)bx * by * LAYERS;
        if (fread(blk, 16, nb, f) != nb || fread(want, 4, n, f) != n) return 1;
        got = (uint *)calloc(n, 4), times = (uint8_t *)calloc(n, 1), outside = idle = parts = 0;
        // the game's most common footprint has a pipeline of its own, with the footprint as constants
        BW = BH = head[2] && bw == 8 && bh == 8 ? 8 : 0;
        memset(&pc, 0, sizeof pc);
        pc.out_base = pc.ox = pc.oy = OFF, pc.width = W, pc.height = H, pc.srgb = head[2];
        pc.bw = bw, pc.bh = bh, pc.bx = bx, pc.bslice = bx * by;
        host::VkAstcRegion r = {LAYERS};
        host::record(bw, bh, bx, by, &r);
        for (size_t i = 0; i < n; i++) bad += got[i] != want[i], not_once += times[i] != 1;
        printf("%u %u %u %u %d %d %d %d %d\n", bw, bh, head[2], OFF, (int)bad, (int)not_once, outside, idle, parts);
        free(want), free(blk), free(got), free(times);
    }
    return 0;
}
"""


def as_cpp(glsl: str) -> str:
    """The shader as C++: its bindings are the harness's, the rest is C but for `shared` and `out`."""
    s = re.sub(r"\A.*?layout\(local_size_x[^;]*;", "", glsl, flags=re.S)
    s = re.sub(r"layout\(constant_id = \d\) const int (\w+) = 0;", r"static int \1;", s)
    s = re.sub(r"layout\([^)]*\) readonly buffer \w+ \{ (\w+) (\w+)\[\]; \};", r"static \1 *\2;", s)
    s = re.sub(r"layout\([^)]*\) writeonly (?:uniform uimage2DArray \w+|buffer \w+ \{[^}]*\});", "", s)
    s = re.sub(r"layout\(push_constant\) uniform (\w+) (\{.*?\n\}) pc;", r"static struct \1 \2 pc;", s, flags=re.S)
    s = s.replace("shared ", "static ").replace("out ivec4 ", "ivec4 &")
    return s.replace("void main()", "static void shader_main()")


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("cases")
    decoder = DECODER.read_text(encoding="utf-8").split("#include <string.h>\n", 1)[1]
    blocks = srccut.between(PROBE, "static uint64_t g_rng", "typedef struct {\n    VkImage img;")
    exe = srccut.build(tmp, CASES, {"decoder.inc": decoder, "blocks.inc": blocks}, flags=("-std=gnu11", "-O2"))
    r = srccut.run(exe, str(tmp / "cases.bin"))
    # every kind of block is there
    assert r.returncode == 0 and all(int(n) > 500 for n in r.stdout.split()), r.stdout + r.stderr
    return tmp / "cases.bin"


@pytest.fixture(scope="module", params=["buffer", "image"])
def rows(request: pytest.FixtureRequest, cases: Path, tmp_path_factory: pytest.TempPathFactory) -> Rows:
    """(bw, bh, srgb, ragged) -> texels that differ, texels not written once, writes outside, groups with nothing to
    write, pieces written in parts."""
    tables = (
        srccut.between(HOST, "static const uint8_t wunq_data[] = {", "typedef struct {\n    uint32_t in_base")
        + srccut.function(HOST, "static int ise_bits(")
        + srccut.function(HOST, "static void fill_tables(")
    )
    text = HOST.read_text(encoding="utf-8")
    at = text.index("uint32_t bpw = ")
    line = text[at : text.index(";", text.index("vkCmdDispatch(cb, (bx + bpw - 1) / bpw", at)) + 1]
    cuts = {"shader.inc": as_cpp(SHADER.read_text(encoding="utf-8")), "tables.inc": tables, "dispatch.inc": line}
    image = ("-DIMAGE_OUT",) if request.param == "image" else ()
    flags = ("-x", "c++", "-std=c++17", "-O2", *image)
    exe = srccut.build(tmp_path_factory.mktemp(request.param), GPU, cuts, flags=flags)
    r = srccut.run(exe, str(cases))
    assert r.returncode == 0, r.stderr
    out = [tuple(map(int, ln.split())) for ln in r.stdout.splitlines()]
    assert len(out) == 14 * 2 * 2
    return {row[:4]: row[4:] for row in out}


def test_the_texels_are_the_c_decoders_each_written_once_and_no_group_is_idle(rows: Rows) -> None:
    assert {k: v[:4] for k, v in rows.items() if any(v[:4])} == {}


def test_whole_pieces_of_the_gpus_memory(rows: Rows) -> None:
    # the footprints whose strip is a multiple of 8 texels wide and an even number of them high, with 99 % of the game's
    whole = [(4, 4), (6, 6), (8, 6), (8, 8), (10, 6)]
    assert {k: v[4] for k, v in rows.items() if k[:2] in whole and not k[3] and v[4]} == {}
