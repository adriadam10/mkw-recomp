"""The inline fused multiply-add of a build without FMA3 (runtime/cpu/fma_vec.inc), bit for bit:

- four lanes and one, against fma.c's fmaf (what such a build called before) and, where this CPU has it, the FMA3
  instruction: specials, denormals, halfway and nearly cancelling sums and random bits, in the four rounding modes, with
  and without FTZ and DAZ.
- tools/build/build.py puts it in an x86-64-v2 build only, and only such a build's RT_GAME_ID holds its bytes.

Usage: uv run pytest tests/runtime/cpu/test_fma_vec.py
"""

from __future__ import annotations

from pathlib import Path
import platform
import subprocess
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/cpu/fma_vec.inc"

sys.path.insert(0, str(ROOT / "tools/build"))
import build  # noqa: E402

HARNESS = r"""
#include <cpuid.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef float vf32 __attribute__((vector_size(16), may_alias));   // runtime/cpu/simd.h's
typedef union { vf32 v; __m128 m; float f[4]; uint32_t u[4]; } V;

__attribute__((target("fma"))) static __m128 hw(__m128 a, __m128 b, __m128 c) { return _mm_fmadd_ps(a, b, c); }
static uint64_t seed = 88172645463325252ull;
static uint32_t rnd(void) { seed ^= seed << 13, seed ^= seed >> 7, seed ^= seed << 17; return (uint32_t)(seed >> 16); }
static float fv(uint32_t u) { float f; memcpy(&f, &u, 4); return f; }
static uint32_t fb(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }
static int same(uint32_t x, uint32_t y) { return x == y || (isnan(fv(x)) && isnan(fv(y))); }   // a NaN is fixed by simd_fp.h

static const uint32_t special[] = {0, 1, 2, 0x7fffff, 0x800000, 0x800001, 0x3f800000, 0x3f800001, 0x3f7fffff, 0x33800000,
    0x34000000, 0x4b800000, 0x4b7fffff, 0x7f7fffff, 0x7f800000, 0x7fc00000, 0x7f800001, 0x20000000, 0x1fffffff, 0x00c00000};
enum { NS = sizeof special / sizeof *special };

static uint32_t special_at(int i) { return special[i % NS] | (i / NS ? 0x80000000u : 0); }

int main(void) {
    unsigned ax, bx, cx = 0, dx;   // not __builtin_cpu_supports: its __cpu_model does not link in a plain clang build on Windows
    int fma3 = __get_cpuid(1, &ax, &bx, &cx, &dx) && (cx & bit_FMA) && (cx & bit_OSXSAVE), bad = 0;
    long n = 0;
    for (int mode = 0; mode < 16; mode++) {   // RC, FTZ, DAZ
        unsigned csr = 0x1f80 | (unsigned)(mode & 3) << 13 | (mode & 4 ? 0x8000 : 0) | (mode & 8 ? 0x40 : 0);
        seed = 88172645463325252ull + (unsigned)mode;
        for (long i = 0; i < 8l * NS * NS * NS / 4 + 400000; i++) {
            V a, b, c, r, h = {{0}};
            for (int l = 0; l < 4; l++) {
                long k = i * 4 + l;
                if (k < 8l * NS * NS * NS) {
                    a.u[l] = special_at((int)(k % (2 * NS)));
                    b.u[l] = special_at((int)(k / (2 * NS) % (2 * NS)));
                    c.u[l] = special_at((int)(k / (4 * NS * NS)));
                    continue;
                }
                a.u[l] = rnd(), b.u[l] = rnd(), c.u[l] = rnd();
                int kind = (int)(rnd() % 6);
                if (kind < 4)   // ordinary sizes
                    a.u[l] = (a.u[l] & 0x807fffff) | (112 + rnd() % 30) << 23, b.u[l] = (b.u[l] & 0x807fffff) | (112 + rnd() % 30) << 23,
                    c.u[l] = (c.u[l] & 0x807fffff) | (100 + rnd() % 55) << 23;
                if (kind == 1 || kind == 2)   // the addend near minus the product, or near half a unit of it
                    c.f[l] = (float)(-(double)a.f[l] * b.f[l] * (kind == 1 ? 1 : 0x1p-24)), c.u[l] += rnd() % 3 - 1;
                if (kind == 3) a.u[l] &= 0xfffff000, b.u[l] &= 0xfffff000, c.u[l] &= 0xffff0000;   // exact and halfway sums
                if (kind == 4) a.u[l] = (a.u[l] & 0x807fffff) | (1 + rnd() % 70) << 23, b.u[l] = (b.u[l] & 0x807fffff) | (1 + rnd() % 70) << 23,
                    c.u[l] &= 0x81ffffff;   // tiny results
            }
            _mm_setcsr(csr);
            r.v = __builtin_elementwise_fma(a.v, b.v, c.v);
            float one = __builtin_elementwise_fma(a.f[0], b.f[0], c.f[0]), ref[4];
            for (int l = 0; l < 4; l++) ref[l] = fmaf(a.f[l], b.f[l], c.f[l]);
            if (fma3) h.m = hw(a.m, b.m, c.m);
            _mm_setcsr(0x1f80);
            for (int l = 0; l < 4; l++, n++) {
                int ok = same(r.u[l], fb(ref[l])) && (!fma3 || same(r.u[l], h.u[l])) && (l || same(fb(one), r.u[0]));
                if (!ok && bad++ < 8)
                    printf("mode %d: %08x * %08x + %08x = %08x, fmaf %08x, FMA3 %08x, one lane %08x\n", mode, a.u[l], b.u[l],
                           c.u[l], r.u[l], fb(ref[l]), h.u[l], l ? 0 : fb(one));
            }
        }
    }
    printf("%ld lanes, %d differ%s\n", n, bad, fma3 ? ", FMA3 compared" : "");
    return bad != 0;
}
"""


@pytest.mark.skipif(platform.machine().lower() not in ("amd64", "x86_64"), reason="SSE")
def test_the_same_bits_as_the_instruction(tmp_path: Path) -> None:
    cc = srccut.project_clang(tmp_path)
    (tmp_path / "t.c").write_text(HARNESS, encoding="utf-8")
    exe = tmp_path / "t.exe"
    subprocess.run(
        [cc, *build.NOAVX2_FLAGS, "-O1", "-Wall", "-Werror", *build.nofma_flags(build.NOAVX2_FLAGS), str(tmp_path / "t.c"),
         str(ROOT / "runtime/cpu/fma.c"), "-o", str(exe), *([] if sys.platform == "win32" else ["-lm"])],
        check=True, timeout=120,
    )  # fmt: skip
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout


def test_only_a_build_without_fma3_takes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert build.nofma_flags(["-O1", *build.ARCH_FLAGS["x86_64"]]) == build.nofma_flags(build.ARCH_FLAGS["aarch64"]) == []
    assert build.nofma_flags(["-O1", *build.NOAVX2_FLAGS]) == ["-include", str(SOURCE)]
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O1", *build.ARCH_FLAGS["x86_64"]])
    v3, v2 = build.game_id(), build.game_id(v2=True)
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O1", *build.NOAVX2_FLAGS])
    assert build.game_id() == v2 != v3  # the package's runtime and its setup agree
    other = tmp_path / "fma_vec.inc"
    other.write_text("// another\n")
    monkeypatch.setattr(build, "FMA_VEC", other)
    assert build.game_id() != v2 and build.game_id(v2=False) == v3
