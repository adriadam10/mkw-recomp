"""Textures waited for when the game reads them (runtime/gfx/vk/tex/vk_tex_read.c, MKW_FENCE_LATE_READ), cut from the real
source with the pages, the parts and the copies scripted:

- at the fence nothing is waited for: a render in flight has its storage shut; its first touch waits for its own part,
  not for the submission, stores it and opens its pages;
- two textures on one page: the touch stores the older render and the page stays shut for the other, whose turn is next;
- a render with no copy, or whose pages cannot be shut, sends them all back to the wait at the fence, none left shut;
- one never read is let go at the next fence, and one the game rewrote is not waited for;
- one the GPU ended after the caller stored what was done is left too, not skipped as stored;
- a thread inside the texture lock or a write-back does not wait;
- a linear texture is stored a piece at a time, each open only while it is written; what was shut is open at the end.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_read.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/gfx/vk/tex/vk_tex_read.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define RT_KNOB_ON(m) (m)
#define rt_log(...) ((void)0)
#define log_limited(n, ...) ((void)(n))
typedef int nvn_texdesc;
typedef struct { int unused; } NVNcopyRegion;
typedef struct { int nz; size_t hb, row, y0; } Region;
typedef struct { nvn_texdesc d; struct { uint64_t size; } L; } tex_t;
typedef struct Tex { tex_t t; struct { uint64_t addr; } pub; int gpu_dirty; uint64_t gpu_seq, gpu_fence; } Tex;
#define AT 0x100000ull
static Tex tx[2], *owned[2] = {&tx[0], &tx[1]};
static int nowned = 2, owned_lock, tex_excl_depth, tex_shared_depth, inside, linear = 1, rewritten, no_copy, no_arm, arms;
static uint64_t gpu_at = 4;   // the GPU now; the caller stored up to 4
static uint8_t shut_[256];
static uint64_t part[2];
static void lock(void) { tex_excl_depth++; }
static void unlock(void) { tex_excl_depth--; }
static void tex_wb_enter(void) { inside = 1; }
static void tex_wb_leave(void) { inside = 0; }
static int tex_wb_inside(void) { return inside; }
#define plat_mutex_lock_shared(m) ((void)(m))
#define plat_mutex_unlock_shared(m) ((void)(m))
static uint64_t kern_now_ns(void) { return 0; }
static int rt_ab(void) { return 0; }
static int rt_knob(const char *n, const char *d) { (void)n; return atoi(d); }
static int (*touch)(uint64_t);
static void mem_read_hook(int (*fn)(uint64_t)) { touch = fn; }
static uint32_t mem_read_epoch(void) { return 1; }
static uint64_t mem_read_loose(void) { return 0; }
#define PAGES(a, n) for (uint64_t p = ((a) - AT) / 4096; p < ((a) - AT + (n) + 4095) / 4096; p++)
static int mem_read_arm(uint64_t a, uint64_t n) {
    if (++arms == no_arm) return 0;
    PAGES(a, n) shut_[p] = 1;
    return 1;
}
static int mem_read_armed(uint64_t a, uint64_t n) { int k = 0; PAGES(a, n) k |= shut_[p]; return k; }
static void mem_read_open(uint64_t a, uint64_t n) { PAGES(a, n) shut_[p] = 0; }
static void mem_read_stored(uint64_t a, uint64_t n) { (void)a, (void)n; }
static int shut_now(void) { int k = 0; for (int i = 0; i < 256; i++) k += shut_[i]; return k; }
static uint64_t vk_sync_fence_done(void) { return gpu_at; }
static int vk_sync_part_wait_ns(uint64_t v, uint64_t ns) {
    if (tex_excl_depth || inside) abort();
    return (void)ns, printf("part%d ", (int)v), 1;
}
static int vk_sync_fence_wait(uint64_t v, uint64_t ns) { return (void)ns, printf("fence%d ", (int)v), 1; }
static int wb_at_fence(const nvn_texdesc *d, uint64_t n) { return (void)d, (void)n, 1; }
static int nvn_tex_is_linear(const nvn_texdesc *d) { return (void)d, linear; }
static int rewritten_since_gpu(const Tex *e) { return (void)e, rewritten; }
static int tex_wb_copied(const Tex *e, uint64_t *p) { return *p = part[e - tx], e - tx != no_copy - 1; }
static void storage_texels(const tex_t *t, const Region *g, const NVNcopyRegion *r, uint8_t *b, int w) {
    (void)r, (void)b, (void)w;
    const Tex *e = (const Tex *)(const void *)t;
    uint64_t stride = t->L.size / 128;
    if (mem_read_armed(e->pub.addr + g->y0 * stride, g->hb * stride)) printf("SHUT ");
    printf("store%d:%d+%d(%d shut) ", (int)(e - tx), (int)g->y0, (int)g->hb, shut_now());
}
static void tex_read_store(Tex *e, const Region *g, const NVNcopyRegion *r, uint8_t *buf);
static int tex_wb_fill(Tex *e, uint64_t addr, uint64_t seq, int judged) {
    (void)addr, (void)seq, (void)judged;
    Region g = {1, 128, e->t.L.size / 128, 0};
    static uint8_t buf[1 << 20];
    tex_read_store(e, &g, &(NVNcopyRegion){0}, buf);
    e->gpu_dirty = 0;
    return 1;
}
#include "read.inc"
static void render(int i, uint64_t at, uint64_t size, uint64_t seq, uint64_t fence, uint64_t p) {
    tx[i] = (Tex){.t = {0, {size}}, .pub = {AT + at}, .gpu_dirty = 1, .gpu_seq = seq, .gpu_fence = fence}, part[i] = p;
}
// Each on its own: the order a call's arguments are evaluated in is the compiler's
static void leave(uint64_t fence) { int r = vk_texture_reads_leave(fence, 4); printf("%d left %d ", r, shut_now()); }
static void touched(void) { int r = touch(AT + 0x40); printf("%d left %d ", r, shut_now()); }
int main(int argc, char **argv) {
    (void)argc;
    const char *c = argv[1];
    render(0, 0, 0x8000, 1, 5, 7), render(1, 0x10000, 0x8000, 2, 5, 8);
    if (!strcmp(c, "shared")) render(0, 0x80, 0x80, 1, 5, 7), render(1, 0xf00, 0x80, 2, 5, 8);
    if (!strcmp(c, "pieces")) render(0, 0, 0x20000, 1, 5, 7), tx[1].gpu_dirty = 0;
    if (!strcmp(c, "end")) part[0] = 0;
    if (!strcmp(c, "nocopy")) no_copy = 2;
    if (!strcmp(c, "noarm")) no_arm = 2;
    if (!strcmp(c, "rewritten")) rewritten = 1;
    if (!strcmp(c, "ended")) gpu_at = 5;
    leave(5);
    if (!strcmp(c, "nocopy") || !strcmp(c, "noarm") || !strcmp(c, "rewritten")) return printf("dirty %d", tx[0].gpu_dirty), 0;
    if (!strcmp(c, "unread")) {   // rendered again by the next submission, and one of them not at all
        tx[0].gpu_seq = 3, tx[0].gpu_fence = 6, tx[1].gpu_dirty = 0;
        leave(6);
        printf("waits %d %d", tex_read_waits(&tx[0], 3), tex_read_waits(&tx[0], 1));
        return 0;
    }
    if (!strcmp(c, "inside")) {
        tex_excl_depth = 1, printf("%d ", touch(AT)), tex_excl_depth = 0;
        tex_shared_depth = 1, printf("%d ", touch(AT)), tex_shared_depth = 0;
        inside = 1, printf("%d ", touch(AT));
        printf("left %d", shut_now());
        return 0;
    }
    touched();
    if (!strcmp(c, "shared")) touched();
    if (!strcmp(c, "end")) tex_read_shutdown(), printf("end %d ", shut_now());
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "#define WAITS_MAX", "void tex_read_shutdown(void)")
    cut += srccut.function(SOURCE, "void tex_read_shutdown(void)")
    return srccut.build(tmp_path_factory.mktemp("texread"), HARNESS, {"read.inc": cut.replace("\nvoid tex_read_store(", "\nstatic void tex_read_store(")})


@pytest.mark.parametrize(
    ("case", "says"),
    [
        ("touch", "1 left 16 part7 store0:0+128(8 shut) 1 left 8"),
        ("ended", "1 left 16 part7 store0:0+128(8 shut) 1 left 8"),
        ("end", "1 left 16 fence5 store0:0+128(8 shut) 1 left 8 end 0"),  # its copy is at the submission's end
        ("shared", "1 left 1 part7 store0:0+128(0 shut) 1 left 1 part8 store1:0+128(0 shut) 1 left 0"),
        ("pieces", "1 left 32 part7 store0:0+64(16 shut) store0:64+64(0 shut) 1 left 0"),
        ("nocopy", "0 left 0 dirty 1"),
        ("noarm", "0 left 0 dirty 1"),
        ("rewritten", "1 left 0 dirty 0"),
        ("unread", "1 left 16 1 left 8 waits 1 0"),
        ("inside", "1 left 16 0 0 0 left 16"),
    ],
)
def test_what_waits_for_the_read(exe: Path, case: str, says: str) -> None:
    r = srccut.run(exe, case)
    assert (r.returncode, r.stdout.strip()) == (0, says), r.stderr
