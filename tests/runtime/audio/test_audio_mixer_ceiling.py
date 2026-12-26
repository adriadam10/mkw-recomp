"""The output's ceiling (output_ceiling of runtime/audio/audio_mixer.c), cut out of the source (discussion #834:
volumes over 100 %): with every volume at 100 % or less it is the plain clamp the console's output has, sample for
sample; with one over, no sample leaves -1..1, a loud passage keeps its shape instead of being cut flat, both channels
keep their balance, and the gain comes back once it is over.

Usage: uv run pytest tests/runtime/audio/test_audio_mixer_ceiling.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[3] / "runtime/audio/audio_mixer.c"

HARNESS = r"""
#include <math.h>
#include <stdio.h>
#include "ceiling.inc"

#define N 48000
static float a[N * 2];
#define CHECK(c, m) do { if (!(c)) { printf("%s\n", m); return 1; } } while (0)

static float wave(int k) { return sinf((float)k * 0.05f); }
static void tone(float left, float right) {
    for (int k = 0; k < N; k++) a[2 * k] = left * wave(k), a[2 * k + 1] = right * wave(k);
}
static void run(int boosted, float *red) {
    for (int k = 0; k < N; k += 240) output_ceiling(a + 2 * k, 240, 2, boosted, red);
}

int main(void) {
    float red = 0;
    tone(1.8f, 0.5f);
    run(0, &red);
    for (int k = 0; k < N; k++) {
        float l = 1.8f * wave(k), r = 0.5f * wave(k);
        CHECK(a[2 * k] == (l > 1 ? 1 : l < -1 ? -1 : l) && a[2 * k + 1] == r, "not boosted: the plain clamp");
    }
    CHECK(red == 0, "not boosted: no reduction kept");

    tone(0.9f, 0.4f);
    run(1, &red);
    for (int k = 0; k < N; k++) {
        float l = 0.9f * wave(k);
        CHECK(a[2 * k] == l, "boosted and quiet: untouched");
    }

    tone(1.8f, 0.9f);
    run(1, &red);
    int flat = 0;
    for (int k = 0; k < N; k++) {
        CHECK(fabsf(a[2 * k]) <= 1, "boosted: within the range");
        CHECK(fabsf(a[2 * k + 1] - a[2 * k] / 2) < 1e-5f, "boosted: the balance of the channels");
        flat += k > N / 2 && fabsf(a[2 * k]) >= 0.9999f;
    }
    CHECK(flat < N / 2 / 10, "boosted: peaks cut flat");   // the plain clamp cuts 62 % of this tone
    CHECK(red > 0.3f, "boosted: the reduction is kept between blocks");

    tone(0.2f, 0.2f);
    run(1, &red);
    CHECK(red < 0.001f, "the gain comes back");
    return 0;
}
"""


def test_output_ceiling(tmp_path: Path) -> None:
    body = srccut.between(SOURCE, "#define CEILING_RELEASE", "static void output_ceiling(")
    body += srccut.function(SOURCE, "static void output_ceiling(")
    exe = srccut.build(tmp_path, HARNESS, {"ceiling.inc": body})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
