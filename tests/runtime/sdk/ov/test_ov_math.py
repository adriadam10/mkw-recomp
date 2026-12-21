"""The host powf (runtime/sdk/ov/ov_math.c): its usual case gives the SDK's bits, and the rest is left to the SDK.

Why: the game's code runs on these results, so one that differs in the last bit moves what the console computes. The
SDK's code is not in the repository: PRINT is the FNV-1a of a million results of the version that gave the same bits as
the SDK's powf in Unicorn (8.6 million random pairs, 21/12/2026). It shows a constant off by one part in 2^32; the last
bits of the doubles (a sum no longer fused) move one float in about 10^8, which only the comparison with the SDK's code
could show.
Also here: every result within one unit in the last place of the C library's pow, and the cases powf_usual refuses.

Usage: uv run pytest tests/runtime/sdk/ov/test_ov_math.py
"""

from __future__ import annotations

import platform
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests/_lib"))
import srccut  # noqa: E402

SOURCE = ROOT / "runtime/sdk/ov/ov_math.c"
PRINT = "862897d46c7e8a2f"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "powf.inc"
static uint64_t seed = 21122026;
static double rnd(void) {   /* splitmix64, [0, 1) */
    uint64_t z = seed += 0x9e3779b97f4a7c15u;
    z = (z ^ z >> 30) * 0xbf58476d1ce4e5b9u, z = (z ^ z >> 27) * 0x94d049bb133111ebu;
    return (double)((z ^ z >> 31) >> 11) * 0x1p-53;
}
int main(void) {
    int bad = 0;
    uint64_t h = 0xcbf29ce484222325u;
    for (int i = 0; i < 1000000; i++) {
        float x = (float)(i % 2 ? rnd() : rnd() * 1000) + 1e-6f, y = i % 3 ? (float)(rnd() * 8 - 4) : 1.5f, r = 0;
        if (!powf_usual(x, y, &r)) continue;
        double want = pow(x, y);
        float ulp = nextafterf((float)want, INFINITY) - (float)want;
        if (fabs(r - want) > ulp && bad++ < 5) printf("powf(%a, %a) = %a, not %a\n", x, y, r, want);
        uint32_t b;
        memcpy(&b, &r, 4);
        for (int k = 0; k < 4; k++) h = (h ^ (b >> 8 * k & 255)) * 0x100000001b3u;
    }
    const float left[][2] = {{-2, 3}, {0, 2}, {-0.0f, 2}, {1e-40f, 2}, {INFINITY, 2}, {NAN, 2}, {2, 0}, {2, 1e-40f},
                             {2, 1}, {2, -1}, {2, INFINITY}, {2, NAN}, {10, 39}, {10, -39}};
    for (unsigned i = 0; i < sizeof left / sizeof *left; i++) {
        float r = 7;
        if (powf_usual(left[i][0], left[i][1], &r) || r != 7) bad++, printf("%a, %a not left to the SDK\n", left[i][0], left[i][1]);
    }
    printf("%d %016llx\n", bad, (unsigned long long)h);
    return 0;
}
"""


def test_powf(tmp_path: Path) -> None:
    if platform.machine().lower() not in ("x86_64", "amd64"):
        pytest.skip("built with -mfma")
    cut = srccut.between(SOURCE, "#define POWF_N", "static void obs_powf(")
    exe = srccut.build(tmp_path, HARNESS, {"powf.inc": cut}, "powf", ("-std=gnu11", "-O2", "-mfma", "-Wall", "-Werror"))
    out = srccut.run(exe)
    assert out.stdout.split() == ["0", PRINT], out.stdout + out.stderr
