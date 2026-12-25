"""The FXAA pass (runtime/shaders/aa/fxaa.comp, MKW_FXAA) run on the CPU: its real source over a small picture, built as
C++ with the few GLSL types and calls it uses (no GPU needed).

- a flat picture and contrast under its threshold come out as they went in;
- a staircase edge (the aliasing it is for) gets in-between values along the step and keeps the pixels far from it;
- every output stays within the input's range.

Usage: uv run pytest tests/runtime/shaders/aa/test_fxaa.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/shaders/aa/fxaa.comp"
N = 16

SHIM = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
struct vec3 { float x, y, z; };
struct vec2 {
    float x, y;
    vec2() : x(0), y(0) {}
    vec2(float a) : x(a), y(a) {}
    vec2(float a, float b) : x(a), y(b) {}
};
static vec2 operator+(vec2 a, vec2 b) { return {a.x + b.x, a.y + b.y}; }
static vec2 operator-(vec2 a, vec2 b) { return {a.x - b.x, a.y - b.y}; }
static vec2 operator*(vec2 a, vec2 b) { return {a.x * b.x, a.y * b.y}; }
static vec2 operator*(float s, vec2 a) { return {s * a.x, s * a.y}; }
static vec2 operator/(float s, vec2 a) { return {s / a.x, s / a.y}; }
static vec2 &operator+=(vec2 &a, vec2 b) { return a = a + b; }
static vec2 &operator-=(vec2 &a, vec2 b) { return a = a - b; }
struct ivec2 {
    int x, y;
    ivec2(int a, int b) : x(a), y(b) {}
};
static vec2 to_vec2(ivec2 a) { return {(float)a.x, (float)a.y}; }
struct vec4 {
    vec3 rgb;
    float a;
    vec4(vec3 c, float w) : rgb(c), a(w) {}
};
static float dot(vec3 a, vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static float max(float a, float b) { return fmaxf(a, b); }
static float min(float a, float b) { return fminf(a, b); }
static float abs_(float a) { return fabsf(a); }
static float clamp(float x, float lo, float hi) { return min(max(x, lo), hi); }
static float smoothstep(float a, float b, float x) {
    float t = clamp((x - a) / (b - a), 0.f, 1.f);
    return t * t * (3.f - 2.f * t);
}
static float src[N][N], dst[N][N];
static ivec2 textureSize(int, int) { return ivec2(N, N); }
static float texel_at(int x, int y) { return src[y < 0 ? 0 : y >= N ? N - 1 : y][x < 0 ? 0 : x >= N ? N - 1 : x]; }
static vec4 textureLod(int, vec2 uv, float) {   // bilinear, clamped to the edge
    float x = uv.x * N - 0.5f, y = uv.y * N - 0.5f;
    int ix = (int)floorf(x), iy = (int)floorf(y);
    float fx = x - ix, fy = y - iy;
    float v = (texel_at(ix, iy) * (1 - fx) + texel_at(ix + 1, iy) * fx) * (1 - fy) +
              (texel_at(ix, iy + 1) * (1 - fx) + texel_at(ix + 1, iy + 1) * fx) * fy;
    return vec4(vec3{v, v, v}, 1.f);
}
static void imageStore(int, ivec2 p, vec4 c) { dst[p.y][p.x] = c.rgb.x; }
static struct { ivec2 xy; } gl_GlobalInvocationID = {ivec2(0, 0)};
#include "shader.inc"
int main(int argc, char **argv) {
    (void)argc;
    for (int i = 0; i < N * N; i++) src[i / N][i % N] = (float)atof(argv[i + 1]);
    for (int y = 0; y < N; y++)
        for (int x = 0; x < N; x++) gl_GlobalInvocationID.xy = ivec2(x, y), shader_main();
    for (int i = 0; i < N * N; i++) printf("%.6f\n", dst[i / N][i % N]);
    return 0;
}
"""


def as_cpp(glsl: str) -> str:
    """The shader's body with what C++ spells otherwise."""
    body = glsl[glsl.index("const float EDGE_MIN"):]
    body = body.replace("float[](", "{").replace("4.0, 8.0);", "4.0, 8.0};")
    body = body.replace("void main()", "static void shader_main()")
    body = body.replace("vec2(px)", "to_vec2(px)").replace("vec2(size)", "to_vec2(size)")
    body = body.replace("textureLod(src,", "textureLod(0,").replace("textureSize(src,", "textureSize(0,")
    body = body.replace("imageStore(dst,", "imageStore(0,").replace("vec3(0.299, 0.587, 0.114)", "vec3{0.299, 0.587, 0.114}")
    body = body.replace("-texel.x", "-1.0 * texel.x")
    body = re.sub(r"\babs\(", "abs_(", body)
    return re.sub(r"(?<![\w.])(\d+\.\d+)", r"\1f", body)


@pytest.fixture(scope="module")
def fxaa(tmp_path_factory):
    exe = srccut.build(tmp_path_factory.mktemp("fxaa"), f"#define N {N}\n{SHIM}",
                       {"shader.inc": as_cpp(SOURCE.read_text(encoding="utf-8"))}, flags=("-x", "c++", "-std=c++17"))

    def run(picture: list[list[float]]) -> list[list[float]]:
        out = [float(v) for v in srccut.run(exe, *[str(v) for row in picture for v in row]).stdout.split()]
        return [out[y * N:(y + 1) * N] for y in range(N)]

    return run


def stairs() -> list[list[float]]:
    """White below a shallow edge that climbs one row every five columns."""
    return [[1.0 if y >= 6 + x // 5 else 0.0 for x in range(N)] for y in range(N)]


def test_flat_and_faint_are_untouched(fxaa):
    flat = [[0.5] * N for _ in range(N)]
    assert fxaa(flat) == flat
    faint = [[0.5 if y < 8 else 0.501 for _ in range(N)] for y in range(N)]
    out = fxaa(faint)
    assert all(abs(out[y][x] - faint[y][x]) < 1e-5 for y in range(N) for x in range(N))


def test_staircase_is_smoothed_only_at_the_edge(fxaa):
    out = fxaa(stairs())
    values = [v for row in out for v in row]
    assert min(values) >= 0.0 and max(values) <= 1.0
    # in-between values along the step, on both sides of it
    assert 0.05 < out[6][4] < 0.95 or 0.05 < out[7][4] < 0.95
    assert 0.05 < out[7][9] < 0.95 or 0.05 < out[8][9] < 0.95
    for x in range(N):
        assert out[0][x] == 0.0 and out[N - 1][x] == 1.0
