"""The frame generation's HUD map (runtime/shaders/framegen/fg_still.comp) and the made frame that uses it
(fg_synth.comp), run on the CPU: their real sources over small pictures, built as C++ with the few GLSL types and
calls they use (no GPU).

Why: the synthesis took the motion whose two samples agree best, and behind a letter the road's agree as well as the
letter's own. The results' names and points came out torn, with pieces of them between the rows (#1472).

- a letter over a road that moves stays whole, and no piece of it lands beside it;
- the same while a shadow darkens what is behind the letters;
- a post that passes in front of a plain sky still moves, and so does a kart in a scene that keeps still.

Usage: uv run pytest tests/runtime/shaders/framegen/test_fg_still.py
"""

from __future__ import annotations

import array
import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SHADERS = ROOT / "runtime/shaders/framegen"
N = 128     # the pictures' side
V = 16      # the motion between the two frames, in pixels to the right

SHIM = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
struct ivec2 { int x, y; ivec2(int a) : x(a), y(a) {} ivec2(int a, int b) : x(a), y(b) {} };
struct vec2 {
    float x, y;
    vec2(float a) : x(a), y(a) {}
    vec2(float a, float b) : x(a), y(b) {}
    vec2(ivec2 a) : x((float)a.x), y((float)a.y) {}
};
struct vec3 {
    float r, g, b;
    vec3(float a) : r(a), g(a), b(a) {}
    vec3(float x, float y, float z) : r(x), g(y), b(z) {}
};
struct vec4 {
    vec3 rgb; vec2 xy; float r, a;
    vec4(float v) : rgb(v), xy(v), r(v), a(v) {}
    vec4(vec3 c, float w) : rgb(c), xy(c.r, c.g), r(c.r), a(w) {}
};
#define IOP(o) static ivec2 operator o(ivec2 a, ivec2 b) { return ivec2(a.x o b.x, a.y o b.y); }
IOP(+) IOP(-) IOP(*) IOP(/)
#define FOP(o) static vec2 operator o(vec2 a, vec2 b) { return vec2(a.x o b.x, a.y o b.y); } \
    static vec3 operator o(vec3 a, vec3 b) { return vec3(a.r o b.r, a.g o b.g, a.b o b.b); }
FOP(+) FOP(-) FOP(*)
static bool operator!=(vec2 a, vec2 b) { return a.x != b.x || a.y != b.y; }
static vec2 operator/(float a, vec2 b) { return vec2(a / b.x, a / b.y); }
static vec4 operator+(vec4 a, vec4 b) { return vec4(a.r + b.r); }
static float dot(vec2 a, vec2 b) { return a.x * b.x + a.y * b.y; }
static float dot(vec4 a, vec4) { return a.r; }                 // only the sum of a gather
static float max(float a, float b) { return fmaxf(a, b); }
static int max(int a, int b) { return a > b ? a : b; }
static vec3 abs(vec3 v) { return vec3(fabsf(v.r), fabsf(v.g), fabsf(v.b)); }
static int clamp(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }
static ivec2 clamp(ivec2 v, ivec2 lo, ivec2 hi) { return ivec2(clamp(v.x, lo.x, hi.x), clamp(v.y, lo.y, hi.y)); }
static vec3 mix(vec3 a, vec3 b, float t) { return a * vec3(1 - t) + b * vec3(t); }
static float smoothstep(float a, float b, float x) {
    float t = fminf(fmaxf((x - a) / (b - a), 0.f), 1.f);
    return t * t * (3.f - 2.f * t);
}
static bool outside(ivec2 p, ivec2 size) { return p.x >= size.x || p.y >= size.y; }

struct Tex { int w; float *v; };                               // square, one channel
static float A[N * N], B[N * N], MASK[N * N], OUT[N * N], FLOW[(N / 16) * (N / 16)];
static Tex fa = {N, A}, fb = {N, B}, still = {N, MASK}, made = {N, OUT}, flow = {N / 16, FLOW};
static ivec2 textureSize(Tex t, int) { return ivec2(t.w); }
static ivec2 imageSize(Tex t) { return ivec2(t.w); }
static float at(Tex t, int x, int y) { return t.v[clamp(y, 0, t.w - 1) * t.w + clamp(x, 0, t.w - 1)]; }
static vec4 value(Tex t, float v) { return t.v == FLOW ? vec4(vec3(v, 0, 0), 0) : vec4(v); }   // a vector: x only
static vec4 texelFetch(Tex t, ivec2 p, int) { return value(t, at(t, p.x, p.y)); }
static vec4 textureLod(Tex t, vec2 uv, float) {                // bilinear, clamped to the edge
    float x = uv.x * t.w - 0.5f, y = uv.y * t.w - 0.5f;
    int ix = (int)floorf(x), iy = (int)floorf(y);
    float fx = x - ix, fy = y - iy;
    return value(t, (at(t, ix, iy) * (1 - fx) + at(t, ix + 1, iy) * fx) * (1 - fy) +
                        (at(t, ix, iy + 1) * (1 - fx) + at(t, ix + 1, iy + 1) * fx) * fy);
}
static vec4 textureGather(Tex t, vec2 uv) {                    // the sum of its four texels, which is all dot() reads
    int ix = (int)floorf(uv.x * t.w - 0.5f + 1e-3f), iy = (int)floorf(uv.y * t.w - 0.5f + 1e-3f);
    return vec4(at(t, ix, iy) + at(t, ix + 1, iy) + at(t, ix, iy + 1) + at(t, ix + 1, iy + 1));
}
static void imageStore(Tex t, ivec2 p, vec4 c) { t.v[p.y * t.w + p.x] = c.r; }
static ivec2 invocation(0);
static const float T = 0.5f;
static const vec2 PER_VECTOR(1.f / N);                         // 1 / (16 x the grid)
namespace hud {
#include "still.inc"
}
namespace synth {
#include "synth.inc"
}
int main(int, char **argv) {
    FILE *f = fopen(argv[1], "rb");
    if (!f || fread(A, sizeof A, 1, f) != 1 || fread(B, sizeof B, 1, f) != 1 ||
        fread(FLOW, sizeof FLOW, 1, f) != 1) return 1;
    fclose(f);
    for (int i = 0; i < N * N; i++) invocation = ivec2(i % N, i / N), hud::shader_main();
    for (int i = 0; i < N * N; i++) invocation = ivec2(i % N, i / N), synth::shader_main();
    for (int i = 0; i < N * N; i++) printf("%.4f\n", OUT[i]);
    return 0;
}
"""


def as_cpp(name: str, begin: str, target: str) -> str:
    """The shader from its first function or constant on, with what C++ spells otherwise."""
    text = (SHADERS / name).read_text(encoding="utf-8")
    body = text[text.index(begin):]
    body = body.replace("void main()", "static void shader_main()")
    body = body.replace("ivec2(gl_GlobalInvocationID.xy)", "invocation")
    body = body.replace("any(greaterThanEqual(", "(outside(").replace("pc.a.x", "T").replace("pc.a.yz", "PER_VECTOR")
    body = body.replace("imageStore(dst,", f"imageStore({target},").replace("imageSize(dst)", f"imageSize({target})")
    return re.sub(r"(?<![\w.])(\d+\.\d+|\d+e\d+)", lambda m: m[0] + "f" if "." in m[0] else m[0] + ".f"[1:], body)


@pytest.fixture(scope="module")
def middle(tmp_path_factory):
    """The frame made halfway between two pictures, functions of (x, y); moves(x, y) says where the vectors are V."""
    tmp = tmp_path_factory.mktemp("framegen")
    exe = srccut.build(tmp, f"#define N {N}\n{SHIM}",
                       {"still.inc": as_cpp("fg_still.comp", "const float SAME", "still"),
                        "synth.inc": as_cpp("fg_synth.comp", "float diff(", "made")}, flags=("-x", "c++", "-std=c++17"))

    def run(before, after, moves=lambda x, y: True) -> list[list[float]]:
        data = array.array("f", (p(x, y) for p in (before, after) for y in range(N) for x in range(N)))
        data.extend(float(V) if moves(x * 16 + 8, y * 16 + 8) else 0.0 for y in range(N // 16) for x in range(N // 16))
        (tmp / "in.bin").write_bytes(data.tobytes())
        out = [float(v) for v in srccut.run(exe, str(tmp / "in.bin")).stdout.split()]
        return [out[y * N:(y + 1) * N] for y in range(N)]

    return run


def letter(x: int, y: int) -> bool:
    """Strokes 6 pixels wide, V apart: the motion that carries the road takes one onto the next."""
    return 40 <= y < 60 and x % V < 6 and 32 <= x < 96


def road(x: int) -> float:
    """Shades that change along the way, all far from a letter's white."""
    return 0.1 + 0.3 * ((x * 37) % 64) / 64


def torn(out: list[list[float]]) -> tuple[int, int]:
    """Pixels of the letters that are not white, and pixels beside them that are."""
    inside = sum(out[y][x] < 0.95 for y in range(N) for x in range(N) if letter(x, y))
    return inside, sum(out[y][x] > 0.8 for y in range(N) for x in range(N) if not letter(x, y))


def test_letters_over_a_moving_road(middle):
    out = middle(lambda x, y: 1.0 if letter(x, y) else road(x),
                 lambda x, y: 1.0 if letter(x, y) else road(x - V))
    assert torn(out) == (0, 0)
    # the road moves
    assert all(abs(out[y][x] - road(x - V // 2)) < 0.01 for y in range(80, N) for x in range(V, N - V))


def test_letters_while_a_shadow_crosses(middle):
    out = middle(lambda x, y: 1.0 if letter(x, y) else 0.5, lambda x, y: 1.0 if letter(x, y) else 0.3)
    assert torn(out) == (0, 0)


def test_a_post_before_a_plain_sky_moves(middle):
    def scene(at):
        return lambda x, y: 0.1 if at <= x < at + 3 and y < 64 else 0.8 if y < 64 else road(x - at)

    out = middle(scene(40), scene(40 + V))
    middle_of_post = 40 + V // 2
    assert all(out[y][x] < 0.15 for y in range(4, 60) for x in range(middle_of_post, middle_of_post + 3))
    assert all(out[y][x] > 0.75 for y in range(4, 60) for x in (41, 41 + V))


def test_a_kart_moves_before_a_still_scene(middle):
    def scene(at):
        def pixel(x, y):
            if at <= x < at + 6 and 32 <= y < 64:
                return 0.9
            return 0.1 if (x // 3 + y // 3) % 2 else 0.5   # a fence
        return pixel

    out = middle(scene(48), scene(48 + V), lambda x, y: 32 <= y < 64 and 32 <= x < 96)
    assert all(out[y][x] > 0.85 for y in range(42, 54) for x in range(48 + V // 2, 54 + V // 2))
