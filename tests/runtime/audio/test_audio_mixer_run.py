"""Voices decoded a stretch at a time (runtime/audio/audio_mixer.c voice_run) against the walk sample by sample, which
the source keeps for the edges of a buffer: the section "voice decoding" is cut from the real source and built twice,
as it is and with that call taken out, and both play the same random voices. Every output sample and the ADPCM cursor
left behind must be the same to the bit, and nearly all samples of an ordinary voice must come from a stretch.

The voices: every sample format, 1 to 6 channels, steps from 0.25 to 128 input samples, buffers of 1 to 3000 samples
with loops, contexts, a start past their first sample, storage shorter than they say, none at all, slots filled again
at the same address or with the buffer before, and voices that fall silent. One in three is ordinary: buffers of 1500
samples or more, whole, at a pitch up to 2. The voice clock between two renders is the real one (audren.c
advance_voice).

Usage: uv run pytest tests/runtime/audio/test_audio_mixer_run.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
MIXER = ROOT / "runtime/audio/audio_mixer.c"
AUDREN = ROOT / "runtime/audio/audren.c"
CALL = "k += voice_run(&w, &frac, step, out, k, frames);"
ONE = "Walk next = w; walk_step(&next);"

HARNESS = r"""
#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "audren.h"

#define MAX_FRAME 1024
static unsigned long long ones;   // output samples made one by one
#include "voice.inc"
#include "clock.inc"

static uint32_t seed = 1;
static int rnd(int n) { seed = seed * 1103515245u + 12345u; return (int)((seed >> 16) & 0x7fff) % n; }

static int16_t coef[16] = {2048, 0, 3840, -1792, 1920, 0, 3584, -1536, 1024, 512, 2900, -1000, 0, 0, 3000, -1200};
static int16_t ctx[4][3] = {{0, 1200, -900}, {0, -31000, 30000}, {0, 0, 0}, {0, 7, 32767}};
static uint8_t store[8][3100 * 24];   // two a slot, 3100 samples of 6 channels of 4 bytes

static void fill(ServerVoice *v, int slot, int plain) {
    AudrenWaveBuffer *b = &v->buffers[slot];
    const int f = v->in.sample_format, cc = (int)v->in.channel_count, bytes = f == FMT_INVALID ? 1 : fmt_bytes(f);
    const int n = plain ? 1500 + rnd(1500) : rnd(4) ? 1 + rnd(3000) : 1 + rnd(40);
    v->valid[slot] = 1;
    if (!plain && rnd(8) == 0) { *b = v->buffers[(slot + 3) & 3]; return; }   // the one before it once more
    uint8_t *mem = store[slot + 4 * rnd(2)];
    memset(b, 0, sizeof *b);
    b->address = (uint64_t)(uintptr_t)mem, b->end = n, b->start = plain || rnd(3) ? 0 : rnd(n);
    b->size = f == FMT_ADPCM ? (uint64_t)((n + 13) / 14 * 8) : (uint64_t)(n * cc * bytes);
    if (!plain && rnd(8) == 0) b->size = b->size * (uint64_t)rnd(100) / 100;   // shorter than its samples
    if (!plain && rnd(16) == 0) b->size = 0;                        // empty: played on arrival
    if (f == FMT_PCMF32) for (int i = 0; i < n * cc; i++) ((float *)mem)[i] = (rnd(2001) - 1000) / 997.0f;
    else for (int i = 0; i < 3100 * 24; i += 2) ((int16_t *)mem)[i / 2] = (int16_t)(rnd(32768) * 2 + rnd(2));
    if (f == FMT_ADPCM) for (int i = 0; i < 3100; i += 8) mem[i] = (uint8_t)(rnd(8) << 4 | rnd(10));
    if (rnd(2)) b->context_address = (uint64_t)(uintptr_t)ctx[rnd(4)], b->context_size = 6;
    if (!plain && rnd(3) == 0) {
        b->loop = 1, b->loop_count = rnd(4) ? rnd(3) : -1, b->loop_end = b->end;
        b->loop_start = rnd(2) ? b->start + rnd(b->end - b->start) : 0;
    }
    b->end_of_stream = !plain && rnd(12) == 0;
    if (!plain && f != FMT_ADPCM && rnd(40) == 0) b->start = -rnd(30);   // what no sound has: a start before the storage
    if (!plain && rnd(60) == 0) b->end = b->start - rnd(3), b->loop = 1, b->loop_count = -1;   // and an endless nothing
}

static uint64_t hash(uint64_t h, const void *p, size_t n) {
    for (size_t i = 0; i < n; i++) h = (h ^ ((const uint8_t *)p)[i]) * 0x100000001b3ull;
    return h;
}

int main(void) {
    static const uint32_t rates[] = {48000, 32000, 44100, 24000, 96000};
    static const float pitches[] = {1, 0.5f, 0.97f, 1.37f, 2, 3.9f, 17, 64, 1, 1.0594f};
    unsigned long long outs = 0, plain_ones = 0;   // of the ordinary voices
    for (int voice = 0; voice < 600; voice++) {
        static ServerVoice v;
        static float out[6][MAX_FRAME];
        AudioRenderer r;
        memset(&r, 0, sizeof r), memset(&v, 0, sizeof v), memset(out, 0, sizeof out);
        r.param.sample_rate = voice % 7 ? 48000 : 32000;
        const int frames = (int)r.param.sample_rate / 200;
        v.in.sample_format = (uint8_t)(voice % 2 ? FMT_ADPCM : FMT_PCM8 + voice / 2 % 5);
        v.in.channel_count = v.in.sample_format == FMT_ADPCM ? 1 : 1 + (uint32_t)rnd(6);
        v.in.extra_address = (uint64_t)(uintptr_t)coef, v.in.extra_size = 32;
        // voices that turn into what the renderer plays as silence: no coefficients, ADPCM of two channels, no format
        const int silent = voice % 50 == 1 || voice % 50 == 5 || voice % 50 == 8, plain = voice % 3 == 0 && !silent;
        const unsigned long long before = ones;
        v.in.sample_rate = rates[rnd(5)], v.in.pitch = pitches[rnd(plain ? 5 : 10)];
        v.fraction = rnd(2) ? rnd(1000) / 1000.0 : 0;
        v.state = SV_STARTED, v.in.in_use = 1;
        for (int s = 0; s < 4; s++) fill(&v, s, plain);
        uint64_t h = 0xcbf29ce484222325ull;
        for (int f = 0; f < 60; f++) {
            if (f == 20 && silent) {
                if (voice % 50 == 1) v.in.extra_size = 16;
                if (voice % 50 == 5) v.in.channel_count = 2;
                if (voice % 50 == 8) v.in.sample_format = FMT_INVALID;
            }
            if (!v.valid[v.index]) fill(&v, (int)v.index, plain);
            voice_render(&r, &v, out, frames);
            for (uint32_t c = 0; c < v.in.channel_count; c++) h = hash(h, out[c], sizeof(float) * (size_t)frames);
            h = hash(h, &v.adpcm, offsetof(ServerVoice, adpcm.address) - offsetof(ServerVoice, adpcm));
            const int slot = v.adpcm.buffer, there = slot >= 0 && slot < 4 && v.adpcm.address == v.buffers[slot].address;
            h = hash(h, &there, sizeof there);
            if (plain) outs += (unsigned long long)frames;
            advance_voice(&r, &v, frames / (double)r.param.sample_rate);
            for (unsigned s = v.index; s < v.index + 4; s++) if (!v.valid[s & 3] && rnd(4)) fill(&v, (int)(s & 3), plain);
        }
        if (plain) plain_ones += ones - before;
        printf("voice %d: format %d, %u channels, %u Hz, pitch %g: %016llx\n", voice, v.in.sample_format, v.in.channel_count,
               v.in.sample_rate, v.in.pitch, (unsigned long long)h);
    }
    fprintf(stderr, "%llu %llu\n", outs, plain_ones);
    return 0;
}
"""


@pytest.fixture(scope="module")
def played(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[list[str], int, int]]:
    """Per build, "stretches" (the source) and "walk" (without the call): a line a voice; of the ordinary ones, the
    output samples and those made one by one."""
    section = srccut.between(MIXER, "/* ---------- voice decoding along", "/* ---------- mixing ---------- */")
    assert section.count(CALL) == 1 and section.count(ONE) == 1, "audio_mixer.c changed: update this test"
    section = section.replace(ONE, "ones++; " + ONE)
    clock = "\n".join(
        srccut.function(AUDREN, head)
        for head in ("int audio_buffer_empty(", "static void skip_empty(", "static void advance_voice(")
    )
    inc = tuple(f"-I{ROOT / d}" for d in ("runtime", "runtime/audio", "runtime/core/base", "runtime/cpu"))
    out = {}
    for name, text in (("stretches", section), ("walk", section.replace(CALL, "if (0) " + CALL))):
        exe = srccut.build(tmp_path_factory.mktemp(name), HARNESS, {"voice.inc": text, "clock.inc": clock},
                           flags=("-std=gnu11", "-O1", *inc))  # fmt: skip
        r = srccut.run(exe)
        assert r.returncode == 0, r.stderr
        outs, ones = (int(x) for x in r.stderr.split())
        out[name] = (r.stdout.splitlines(), outs, ones)
    return out


def test_the_same_samples_and_cursor_to_the_bit(played: dict[str, tuple[list[str], int, int]]) -> None:
    ours, walk = played["stretches"][0], played["walk"][0]
    assert len(ours) == len(walk) == 600
    assert [(a, b) for a, b in zip(ours, walk) if a != b] == []


def test_nearly_every_sample_comes_from_a_stretch(played: dict[str, tuple[list[str], int, int]]) -> None:
    assert played["walk"][2] == played["walk"][1]
    outs, ones = played["stretches"][1:]
    assert ones < outs * 0.01, f"{ones} of {outs} one by one"
