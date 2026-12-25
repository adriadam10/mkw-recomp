"""Opus hardware decode audio-tag propagation in runtime/sdk/ov/ov_media.c, cut from the real source:

- a successful DecodeOpusInterleavedWithHardware propagates the input buffer's audio tag onto the decoded PCM16 output
  (got * channels * sizeof(int16_t) bytes);
- a failed decode (opus_decode < 0) or zero-sample decode does not tag the output buffer.

Usage: uv run pytest tests/runtime/sdk/ov/test_ov_media.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/ov/ov_media.c"

HARNESS = r"""
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CODEC_R_INVALID 0x1fcd1u
#define OPUS_OK 0
#define OPUS_GET_FINAL_RANGE(x) (x)

typedef struct OpusDecoder OpusDecoder;
typedef int32_t opus_int32;
typedef uint32_t opus_uint32;
typedef struct { uint64_t x[31]; } Cpu;
typedef struct Decoder { uint64_t guest; OpusDecoder *dec; int rate, channels; } Decoder;

static uint64_t arg_x(const Cpu *c, int i) { return c->x[i]; }
static void *arg_p(const Cpu *c, int i) { return (void *)(uintptr_t)c->x[i]; }
static void ret_x(Cpu *c, uint64_t v) { c->x[0] = v; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static int32_t plat_xchg32(int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }

static Decoder fake_dec = {0x1234, (OpusDecoder *)1, 48000, 2};
static Decoder *acquire(uint64_t guest, const char *fn) { (void)guest; (void)fn; return &fake_dec; }
static void release(Decoder *d) { (void)d; }

static int fake_got = 960;
static int opus_decode(OpusDecoder *d, const unsigned char *data, opus_int32 len, int16_t *pcm, int cap, int fec) {
    (void)d; (void)data; (void)len; (void)pcm; (void)cap; (void)fec;
    return fake_got;
}
static int opus_decoder_ctl(OpusDecoder *d, opus_uint32 *out) { (void)d; *out = 0; return OPUS_OK; }
static const char *opus_strerror(int e) { (void)e; return "err"; }

static int tag_calls;
static uintptr_t tag_dst, tag_src;
static uint64_t tag_n;
static void audio_tag_copy(uintptr_t dst, uintptr_t src, uint64_t n) {
    tag_calls++, tag_dst = dst, tag_src = src, tag_n = n;
}

static uint64_t pcm_marked;   // bytes of the game's PCM buffer marked as written (MKW_PAGE_MARKS)
static uintptr_t pcm_at;
static void mem_mark(uint64_t a, uint64_t n) { if (a == pcm_at) pcm_marked = n; }

#include "ov_decode.inc"

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

int main(void) {
    uint8_t in[32] = {0, 0, 0, 16, 0, 0, 0, 0};   // 16-byte payload, final range 0
    int16_t out[960 * 2] = {0};
    size_t consumed = 0;
    int samples = 0;
    Cpu c = {0};
    c.x[0] = 0x1234;
    c.x[1] = (uintptr_t)&consumed;
    c.x[2] = (uintptr_t)&samples;
    c.x[3] = pcm_at = (uintptr_t)out;
    c.x[4] = sizeof out;
    c.x[5] = (uintptr_t)in;
    c.x[6] = sizeof in;

    // stereo 960-sample decode tags out (960 * 2 * 2 = 3840 bytes) from in
    fake_dec.channels = 2, fake_got = 960, tag_calls = 0;
    ov_decode(&c);
    CHECK(c.x[0] == 0 && consumed == 24 && samples == 960 && pcm_marked == 960u * 2u * 2u);
    CHECK(tag_calls == 1 && tag_dst == (uintptr_t)out && tag_src == (uintptr_t)in && tag_n == 960u * 2u * 2u);

    // mono 960-sample decode tags 1920 bytes
    fake_dec.channels = 1, fake_got = 960, tag_calls = 0;
    ov_decode(&c);
    CHECK(c.x[0] == 0 && tag_calls == 1 && tag_n == 960u * 1u * 2u);

    // failed decode does not tag
    fake_got = -1, tag_calls = 0;
    ov_decode(&c);
    CHECK(c.x[0] == CODEC_R_INVALID && tag_calls == 0);

    // zero-sample decode does not tag
    fake_got = 0, tag_calls = 0;
    ov_decode(&c);
    CHECK(c.x[0] == 0 && tag_calls == 0);

    printf("%d failures\n", fails);
    return fails != 0;
}
"""


def test_ov_decode_tags_output(tmp_path: Path) -> None:
    body = srccut.function(SOURCE, "static uint32_t be32(const uint8_t *p)")
    body += srccut.function(SOURCE, "static void ov_decode(Cpu *c)")
    exe = srccut.build(tmp_path, HARNESS, {"ov_decode.inc": body})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
