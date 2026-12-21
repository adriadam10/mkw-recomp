"""The game's zstd decoded on the host (runtime/sdk/ov/ov_zstd.c) marks every byte it writes into the guest's memory,
cut from the real source and run with a stand-in decoder on a buffer standing for the guest's memory:

- decode: a one-shot frame's output (ZSTD_decompressMultiFrame, the patch set "zstd"), and the literals libzstd 1.5
  keeps in the output buffer past it (ZSTD_allocateLiteralsBuffer);
- stream_chunk: a frame fed in chunks that split its blocks, so they go through the staging buffer, with the stream
  object's own fields (state, output pointer, room, bytes left, staged count, the guest DCtx's next input size), and
  the literals each block keeps at the end of its expected output.

Every byte that changed must lie in a range passed to mem_mark (core/memory/memory_marks.c): with MKW_PAGE_MARKS=1 the
replay's write tracking reads only the page marks, and a page written with no mark is a texture or a mirror the GPU
never sees change. These host writes were the writer MKW_PAGE_MARKS=check found with no mark (f435b690): in a Grand
Prix 371,396 pages without them, 112,595 with them, the rest the pages a pool import pins (21/12/2026, 1.9.0).

Usage: uv run pytest tests/runtime/sdk/ov/test_ov_zstd.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/ov/ov_zstd.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RT_ADDRESS_LIMIT (1ull << 48)
#define AWAY_BYTES (64u << 10)
typedef struct { uint64_t x[32]; void *thread; } Cpu;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void rt_log(const char *f, ...) { (void)f; }
static uint64_t kern_now_ns(void) { return 0; }
static int kern_host_track;
static int *kern_host_depth(void *t) { (void)t; return NULL; }
static int kern_core_away(void) { return 0; }
static void kern_core_back(int *a) { (void)a; }
static int kern_preempt_pending(void *t) { (void)t; return 0; }
static void kern_host_left(void *t) { (void)t; }
static void classic_seen(const void *p, size_t n) { (void)p, (void)n; }
static void audio_tag_decoded(const void *p, uint64_t n) { (void)p, (void)n; }
static void *gp(uint64_t a) { return (void *)(uintptr_t)a; }
static int check_mode(void) { return 0; }
static int guest_calls;
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) { (void)c, (void)fn, (void)n; guest_calls++; return 0; }
static struct { uint64_t calls, in, out, ns, guest_ns, fallbacks, away, inplace; } S;
static void count(uint64_t in, uint64_t out, uint64_t ns) { (void)in, (void)out, (void)ns; S.calls++; }

// The guest's memory, and which of its bytes a mem_mark covered
static uint8_t mem[1 << 20], before[1 << 20], cov[1 << 20];
#define G(off) ((uint64_t)(uintptr_t)(mem + (off)))
static void mem_mark(uint64_t a, uint64_t n) {
    for (uint64_t i = 0; i < n; i++)
        if (a + i >= G(0) && a + i < G(sizeof mem)) cov[a + i - G(0)] = 1;
}
static void snapshot(void) { memcpy(before, mem, sizeof mem), memset(cov, 0, sizeof cov); }
static int unmarked(const char *what) {
    int bad = 0;
    for (size_t i = 0; i < sizeof mem; i++)
        if (mem[i] != before[i] && !cov[i] && !bad++) printf("%s: byte %#zx written with no mark\n", what, i);
    return bad;
}

// A stand-in zstd: a frame is 8 header bytes (magic, u32 content size), then the content XOR 0x5a in blocks of BLK.
// Like libzstd 1.5 (ZSTD_allocateLiteralsBuffer) it keeps each block's literals in the output buffer past the bytes it
// returns, when there is room: a one-shot decode one largest block plus 32 bytes past the block's start, a streamed
// block at the end of min(largest block, room)
typedef struct { int phase; uint64_t left; } ZSTD_DCtx;
typedef struct ZSTD_DDict ZSTD_DDict;
typedef enum { ZSTD_frame, ZSTD_skippableFrame } ZSTD_frameType_e;
typedef struct { unsigned long long frameContentSize; ZSTD_frameType_e frameType; } ZSTD_frameHeader;
#define ZSTD_CONTENTSIZE_ERROR (0ULL - 2)
enum { ZSTD_error_dstSize_tooSmall = 70 };
#define BLK 3000
#define ZSTD_BLOCKSIZE_MAX (1 << 17)
static void literals(uint8_t *at, size_t n) { memset(at, 0xa5, n); }
static unsigned ZSTD_isError(size_t r) { return r > (size_t)-100; }
static const char *ZSTD_getErrorName(size_t r) { (void)r; return "error"; }
static int ZSTD_getErrorCode(size_t r) { return (int)(0 - r); }
static ZSTD_DCtx *ZSTD_createDCtx(void) { return calloc(1, sizeof(ZSTD_DCtx)); }
static size_t ZSTD_freeDCtx(ZSTD_DCtx *d) { free(d); return 0; }
static size_t ZSTD_decompressBegin(ZSTD_DCtx *d) { d->phase = 0, d->left = 0; return 0; }
static size_t ZSTD_decompressBegin_usingDDict(ZSTD_DCtx *d, const ZSTD_DDict *dd) { (void)dd; return ZSTD_decompressBegin(d); }
static uint32_t content_of(const void *frame) { uint32_t v; memcpy(&v, (const uint8_t *)frame + 4, 4); return v; }
static size_t ZSTD_getFrameHeader(ZSTD_frameHeader *h, const void *src, size_t n) {
    if (n < 8) return 8;
    h->frameContentSize = content_of(src), h->frameType = ZSTD_frame;
    return 0;
}
static size_t ZSTD_nextSrcSizeToDecompress(ZSTD_DCtx *d) { return d->phase == 0 ? 8 : d->left < BLK ? d->left : BLK; }
static void unxor(void *dst, const void *src, size_t n) {
    for (size_t i = 0; i < n; i++) ((uint8_t *)dst)[i] = ((const uint8_t *)src)[i] ^ 0x5a;
}
static size_t ZSTD_decompressContinue(ZSTD_DCtx *d, void *dst, size_t cap, const void *src, size_t n) {
    if (d->phase == 0) return d->left = content_of(src), d->phase = 1, 0;
    if (n > cap) return (size_t)-ZSTD_error_dstSize_tooSmall;
    size_t end = cap < ZSTD_BLOCKSIZE_MAX ? cap : ZSTD_BLOCKSIZE_MAX;
    if (end >= n) literals((uint8_t *)dst + end - n, n);
    unxor(dst, src, n);
    d->left -= n;
    return n;
}
static size_t ZSTD_findFrameCompressedSize(const void *s, size_t n) { (void)s; return n; }
static unsigned long long ZSTD_getFrameContentSize(const void *s, size_t n) { (void)n; return content_of(s); }
static size_t ZSTD_decompressDCtx(ZSTD_DCtx *d, void *dst, size_t cap, const void *src, size_t n) {
    (void)d, (void)n;
    uint32_t size = content_of(src);
    for (uint32_t at = 0; at < size; at += BLK)   // each block's literals past its start, where there is room
        if (at + ZSTD_BLOCKSIZE_MAX + 32 + BLK <= cap) literals((uint8_t *)dst + at + ZSTD_BLOCKSIZE_MAX + 32, BLK);
    unxor(dst, (const uint8_t *)src + 8, size);
    return size;
}
static ZSTD_DDict *dict_for(uint64_t g, uint64_t c, uint64_t s) { (void)g, (void)c, (void)s; return NULL; }
// tracked_decode in the source: the host decode of a whole frame, here the stand-in's
static size_t tracked_decode(Cpu *c, uint64_t dst, uint64_t cap, uint64_t src, uint64_t size, uint64_t dict,
                             uint64_t dict_size, uint64_t ddict, int *ok) {
    (void)c, (void)dict, (void)dict_size, (void)ddict;
    *ok = 1;
    return ZSTD_decompressDCtx(NULL, gp(dst), (size_t)cap, gp(src), (size_t)size);
}

#include "touched.inc"
#include "decode.inc"
#include "stream.inc"

static void frame(uint64_t off, uint32_t n) {   // a frame of n content bytes at mem + off
    memcpy(mem + off, "\x28\xb5\x2f\xfd", 4), memcpy(mem + off + 4, &n, 4);
    for (uint32_t i = 0; i < n; i++) mem[off + 8 + i] = (uint8_t)(i * 7 + 3);
}

static int one_shot(void) {
    frame(0xc0000, 20000);
    Cpu c = {0};
    c.x[0] = G(0xf0000), c.x[1] = G(0x1000), c.x[2] = 0x60000, c.x[3] = G(0xc0000), c.x[4] = 8 + 20000;
    snapshot();
    decode(&c, 0, 0, 0, 0x1234, 8);
    assert(guest_calls == 0 && c.x[0] == 20000 && mem[0x1000] == (uint8_t)(3 ^ 0x5a));
    return unmarked("one-shot decode");
}

static int streamed(void) {
    frame(0x90000, 10000);
    uint64_t obj = G(0x40000);
    uint64_t dst = G(0x10000), dctx_mem = G(0xa0000), stage = G(0x60000);
    memset(mem + 0x40000, 0, 0x40);
    mem[0x40000] = 1;                                                   // a new frame
    memcpy(mem + 0x40008, &dst, 8);
    int32_t room = 40000, stage_size = 8192;
    memcpy(mem + 0x40010, &room, 4);
    memcpy(mem + 0x40018, &dctx_mem, 8);
    memcpy(mem + 0x40020, &stage, 8);
    memcpy(mem + 0x40028, &stage_size, 4);
    snapshot();
    Cpu c = {0};
    int32_t left = -1;
    for (int off = 0, n = 8 + 10000; off < n; off += 777) {             // chunks that split the blocks: staging
        int guest = 0;
        left = stream_chunk(&c, obj, mem + 0x90000 + off, n - off < 777 ? n - off : 777, 0, &guest);
        assert(!guest && left >= 0);
    }
    assert(left == 0 && mem[0x40000] == 4 && mem[0x10000] == (uint8_t)(3 ^ 0x5a));
    return unmarked("streamed decode");
}

int main(int argc, char **argv) {
    (void)argc;
    int bad = !strcmp(argv[1], "one") ? one_shot() : streamed();
    puts(bad ? "unmarked" : "marked");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    cuts = {
        "touched.inc": srccut.function(SOURCE, "static uint64_t zstd_touched("),
        "decode.inc": srccut.function(SOURCE, "static void decode(Cpu *c,"),
        "stream.inc": srccut.between(SOURCE, "#define NSTREAM 64", "static void host_stream(Cpu *c)"),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("ov_zstd"), HARNESS, cuts, flags=flags)


@pytest.mark.parametrize("path", ["one", "stream"])
def test_host_decode_marks_what_it_writes(exe, path):
    r = srccut.run(exe, path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().endswith("marked") and "unmarked" not in r.stdout, r.stdout
