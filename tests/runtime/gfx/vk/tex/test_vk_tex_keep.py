"""A texture whose pages were written but whose own bytes were not keeps its image (runtime/gfx/vk/tex/vk_tex_keep.c), run
through the checks that ask it (make_fresh, make_fresh_snap of vk_tex_upload.c and vk_texture_host_rewrote of
vk_tex_alias.c), all cut from the real source over a guest memory whose write watch answers by whole pages, as Windows'
and userfaultfd's do. The image of the harness is the storage's bytes at its last upload, so "image == storage" is what
the player sees:

- a write to a neighbour on the first or last page uploads nothing; one to the texture's own bytes there, or to a page
  wholly inside, uploads; storage that fills no page is judged by its bytes; 4 and 16 KiB pages.
- a texture written over again with the same bytes stays: at once with the hash its creation took (or when it is small),
  from the second time on without it. One that changes every time is not hashed whole for ever.
- the hashes count only once the storage is known to have held still while it was read: a texture cleared and written
  back while it goes up, or written between its creation's hash and its upload, goes up again.
- nor while a file is read over it, whose pages are marked only at its end; an image the GPU did not decode is not kept.
- the GPU's render, a failed cache read and MKW_TEX_KEEP=0 upload as before.
- 200 000 random writes, some of them while a texture goes up, leave no image older than its storage.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_keep.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
KEEP = ROOT / "runtime/gfx/vk/tex/vk_tex_keep.c"
UPLOAD = ROOT / "runtime/gfx/vk/tex/vk_tex_upload.c"
ALIAS = ROOT / "runtime/gfx/vk/tex/vk_tex_alias.c"

# Guest memory, its write watch and the switches (test_vk_tex_same.py too)
WATCH = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int uploads;
#define CHECK(c) do { if (!(c)) { printf("line %d: %s; uploads %d\n", __LINE__, #c, uploads); exit(1); } } while (0)
#ifndef MEM
#define MEM 0x200000u
#endif
#define PG 0x1000u
static uint8_t guest[MEM];        // guest memory: an address is an offset into it
static uint64_t host_page = PG;
static uint64_t plat_page_size(void) { return host_page; }

// The write watch: a write marks the host's page (all its 4 KiB pages), a query stamps what it finds and clears it
static uint8_t dirty[MEM / PG];
static uint32_t stamp[MEM / PG], gen_now, submit_epoch = 1, snapped;
static void write_at(uint64_t a, const void *src, uint64_t n) {
    memcpy(guest + a, src, n);
    for (uint64_t p = a & ~(host_page - 1); p < a + n; p += PG) dirty[p / PG] = 1;
    for (uint64_t p = (a + n - 1) & ~(host_page - 1), k = 0; k < host_page / PG; k++) dirty[p / PG + k] = 1;
}
static void poke(uint64_t a) { uint8_t b = guest[a] ^ 0x5A; write_at(a, &b, 1); }
static void harvest(uint64_t lo, uint64_t hi, uint32_t g) {
    for (uint64_t p = lo / PG; p < hi / PG; p++)
        if (dirty[p]) dirty[p] = 0, stamp[p] = g;
}
static int newer(uint64_t lo, uint64_t hi, uint32_t since) {
    for (uint64_t p = lo / PG; p < hi / PG; p++)
        if (stamp[p] > since) return 1;
    return 0;
}
static int vk_mem_changed(uint64_t a, uint64_t n, uint32_t since, uint32_t *now) {
    uint64_t lo = a & ~(uint64_t)(PG - 1), hi = (a + n + PG - 1) & ~(uint64_t)(PG - 1);
    harvest(lo, hi, ++gen_now);
    *now = gen_now;
    return newer(lo, hi, since);
}
static int vk_mem_changed_snap(uint64_t a, uint64_t n, uint32_t since, uint32_t epoch, uint32_t *now) {
    if (snapped != epoch) snapped = epoch, harvest(0, MEM, ++gen_now);
    *now = gen_now;
    return newer(a & ~(uint64_t)(PG - 1), (a + n + PG - 1) & ~(uint64_t)(PG - 1), since);
}

static int reading;               // a file read over the storage of the next upload, marked only at its end
static int mem_io_over(uint64_t a, uint64_t n) { (void)a, (void)n; return reading; }

static uint64_t hashed;           // bytes
static uint64_t vk_texpre_hash(const void *v, uint64_t n) {
    const uint8_t *p = v;
    hashed += n;
    uint64_t h = 1469598103934665603ull;
    for (uint64_t i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ull;
    return h;
}
static const char *cfg_get(const char *k) { return getenv(k); }
static int rt_knob(const char *name, const char *def) {
    char k[64];
    snprintf(k, sizeof k, "MKW_%s", name);
    return atoi(getenv(k) ? getenv(k) : def);
}
#define RT_KNOB_ON(m) (m)
static void rt_log(const char *fmt, ...) { (void)fmt; }
static uint64_t plat_mem_written(uint64_t a, uint64_t n, uint64_t *pages, uint64_t max, int reset) {
    (void)a, (void)n, (void)pages, (void)max, (void)reset;
    return 0;
}
static struct { struct { uint64_t base; } heap; } layout;
static const void *mem_layout_(void) { return &layout; }
#define mem_layout() ((const __typeof__(layout) *)mem_layout_())
static uint64_t failed_ticket, n_checks, vk_exec_sd_fresh_ns;
static int vk_exec_sd_on;
static uint64_t kern_now_ns(void) { return 0; }
static int vk_texpre_failed(uint64_t t) { return t == failed_ticket; }
static int plat_inc32(volatile int32_t *n) { return ++*n; }
static uint64_t tt_begin(void) { return 0; }
static void tt_end(int part, uint64_t t0) { (void)part, (void)t0; }
enum { TT_UPLOAD };
"""

HARNESS = (
    WATCH
    + r"""
typedef struct Tex {
    struct { uint64_t addr; int mirrored, gpu_owned; } pub;
    struct { struct { uint64_t size; } L; struct { uint32_t width, height, format, flags; } d; const uint8_t *mem; } t;
    struct { int astc_bw; } f;
    uint32_t wgen, shash_epoch, n_up, keep_gen;
    int uploaded, released, last_ch, gpu_dirty;
    uint64_t shash, texpre_ticket, keep_edge, keep_all;
    uint8_t keep_miss;
    struct Tex *next_at;
    uint8_t image[0x60000];       // what a draw would sample
} Tex;
static void tex_pf_init_first(Tex *e) { (void)e; }
static void lock(void) {}
static void unlock(void) {}
static int tex_pf_thread;
static void tex_same_note(Tex *e) { (void)e; }
static Tex *table;
static Tex *entries_at(uint64_t a) { return table && table->pub.addr == a ? table : NULL; }

#include "keep.inc"
static int torn;                  // the game clears the storage of the next upload and writes the same bytes back
static void upload_(Tex *e) {     // the real one's order: the note, then the storage is read
    static uint8_t was[0x60000], none[0x60000];
    uint64_t a = e->pub.addr, n = e->t.L.size;
    tex_keep_note(e);
    memcpy(was, guest + a, n);
    if (torn) write_at(a, none, n);
    if (reading) memset(guest + a + n / 2, 0, n - n / 2);   // half of it cleared, not marked yet
    memcpy(e->image, e->t.mem, n);
    if (reading) memcpy(guest + a, was, n);
    if (torn) write_at(a, was, n);
    torn = 0;
    e->uploaded = 1, e->n_up++, uploads++;
}
#include "upload.inc"
#include "fresh.inc"
#include "host.inc"

static Tex *tex(uint64_t addr, uint64_t size) {
    Tex *e = calloc(1, sizeof *e);
    e->pub.addr = addr, e->pub.mirrored = 1, e->t.L.size = size, e->t.mem = guest + addr;
    return e;
}
static Tex *made(uint64_t addr, uint64_t size) {   // create_tex: an ASTC texture whose alpha was looked for
    Tex *e = tex(addr, size);
    uint32_t gen = tex_keep_gen(addr, size);
    tex_keep_made(e, gen, vk_texpre_hash(e->t.mem, size));
    return e;
}
static int snap = 1;
static int seen(Tex *e) {         // a draw in the next submission: how many uploads it took
    int n = uploads, t = torn;
    submit_epoch++;
    if (snap) make_fresh_snap(e);
    else make_fresh(e);
    CHECK(t || e->pub.gpu_owned || !memcmp(e->image, e->t.mem, e->t.L.size));
    return uploads - n;
}

int main(int argc, char **argv) {
    const char *t = argv[1];
    (void)n_checks;
    if (argc > 2) host_page = strtoull(argv[2], 0, 0);
    if (argc > 3) snap = atoi(argv[3]);
    for (uint32_t i = 0; i < MEM; i++) guest[i] = (uint8_t)(i * 31 + (i >> 9));
    Tex *e = tex(0x10C00, 0xC200);   // 0x10C00..0x1CE00: neighbours on its first and on its last page
    CHECK(seen(e) == 1 && seen(e) == 0);
    if (!strcmp(t, "neighbour")) {
        poke(0x10BFF);
        CHECK(seen(e) == 0);
        poke(0x1CE00);
        CHECK(seen(e) == 0);
        poke(0x10010), poke(0x1CFFF);
        CHECK(seen(e) == 0 && e->last_ch == 0);
        poke(0x1CE00);               // checked twice in between, the next one is seen as well
        CHECK(seen(e) == 0 && seen(e) == 0);
    } else if (!strcmp(t, "own")) {
        poke(0x10C00);               // its first byte
        CHECK(seen(e) == 1);
        poke(0x1CDFF);               // its last one
        CHECK(seen(e) == 1);
        poke(0x1CE00);               // a neighbour after those uploads: kept as after the first one
        CHECK(seen(e) == 0);
        poke(0x10BFF), poke(0x14000);   // a neighbour, and a page wholly inside
        CHECK(seen(e) == 1);
        poke(0x10BFF);
        poke(0x1CDFF);
        CHECK(seen(e) == 1);
    } else if (!strcmp(t, "aligned")) {
        Tex *a = tex(0x40000, 0x8000);   // shares no page: every write there is its own
        CHECK(seen(a) == 1);
        poke(0x3FFFF), poke(0x48000);
        CHECK(seen(a) == 0);
        poke(0x44000);
        CHECK(seen(a) == 1);
    } else if (!strcmp(t, "small")) {
        Tex *a = tex(0x50100, 0x80), *b = tex(0x57FC0, 0x100);   // inside one page; over two, filling neither
        CHECK(seen(a) == 1 && seen(b) == 1);
        poke(0x50000), poke(0x57000), poke(0x58FFF);
        CHECK(seen(a) == 0 && seen(b) == 0);
        poke(0x5017F), poke(0x580BF);
        CHECK(seen(a) == 1 && seen(b) == 1);
    } else if (!strcmp(t, "again")) {
        for (int i = 0; i < 100; i++) {
            write_at(0x10C00, guest + 0x10C00, 0xC200);
            CHECK(seen(e) == 0);     // small: hashed whole at its first upload
        }
        poke(0x14000);
        CHECK(seen(e) == 1);         // a real change
        write_at(0x10C00, guest + 0x10C00, 0xC200);
        CHECK(seen(e) == 0);
    } else if (!strcmp(t, "big")) {
        Tex *a = made(0x80800, 0x30000), *b = tex(0xC0800, 0x30000);
        CHECK(seen(a) == 1 && seen(b) == 1 && seen(a) == 0 && seen(b) == 0);
        write_at(0x80800, guest + 0x80800, 0x30000), write_at(0xC0800, guest + 0xC0800, 0x30000);
        CHECK(seen(a) == 0 && seen(b) == 1);   // its creation's hash; without one, the next upload takes it
        write_at(0x80800, guest + 0x80800, 0x30000), write_at(0xC0800, guest + 0xC0800, 0x30000);
        CHECK(seen(a) == 0 && seen(b) == 0);
        poke(0x90000), poke(0xD0000);
        CHECK(seen(a) == 1 && seen(b) == 1);
        write_at(0x80800, guest + 0x80800, 0x30000), write_at(0xC0800, guest + 0xC0800, 0x30000);
        CHECK(seen(a) == 0 && seen(b) == 0);
    } else if (!strcmp(t, "created")) {
        uint64_t h0 = hashed;
        Tex *a = made(0x80800, 0x30000);
        CHECK(seen(a) == 1);
        CHECK(hashed - h0 < 0x30000 + 2 * host_page);   // the first upload hashes its edges only
        Tex *b = made(0xC0800, 0x30000);         // written between its creation's hash and its upload, then put back
        uint8_t was = guest[0xD0000];
        poke(0xD0000);
        CHECK(seen(b) == 1 && seen(b) == 0);
        write_at(0xD0000, &was, 1);
        CHECK(seen(b) == 1);
    } else if (!strcmp(t, "torn")) {
        Tex *a = tex(0x40400, 0x8000), *b = made(0x80800, 0x30000);
        torn = 1, seen(a);
        CHECK(seen(a) == 1 && seen(a) == 0);     // its image had the zeros
        torn = 1, seen(b);
        CHECK(seen(b) == 1 && seen(b) == 0);
        Tex *c = tex(0x50100, 0x80);             // fills no page
        torn = 1, seen(c);
        CHECK(seen(c) == 1 && seen(c) == 0);
        torn = 1, poke(0x50100), seen(c);
        CHECK(seen(c) == 1 && seen(c) == 0);
        torn = 1, poke(0x44000), seen(a);        // the same at a later upload
        CHECK(seen(a) == 1 && seen(a) == 0);
        torn = 1, poke(0x90000), seen(b);
        CHECK(seen(b) == 1 && seen(b) == 0);
    } else if (!strcmp(t, "same_epoch")) {       // the submission's snapshot is older than the upload, and a second check
        Tex *a = tex(0x40400, 0x8000);           // in it still finds what was written meanwhile
        submit_epoch++, make_fresh_snap(tex(0x60000, 0x100));   // the submission's snapshot
        torn = 1;
        make_fresh(a);
        make_fresh_snap(a);
        CHECK(!memcmp(a->image, a->t.mem, a->t.L.size) && seen(a) == 0);
    } else if (!strcmp(t, "changing")) {
        Tex *a = made(0x80000, 0x30000);
        CHECK(seen(a) == 1 && seen(a) == 0);
        for (int i = 0; i < 10; i++) {           // a change now and then does not stop it
            poke(0x84000);
            CHECK(seen(a) == 1);
            write_at(0x80000, guest + 0x80000, 0x30000);
            CHECK(seen(a) == 0);
        }
        uint64_t h0 = hashed;
        for (int i = 0; i < 100; i++) {
            poke(0x84000 + (uint64_t)i);
            CHECK(seen(a) == 1);
        }
        CHECK(hashed - h0 <= 6 * 0x30000);       // not 100: a movie's frames are not hashed for nothing
        Tex *b = tex(0xC0000, 0x30000);          // written while each of its uploads reads it
        submit_epoch++, torn = 1, make_fresh(b);
        h0 = hashed;
        for (int i = 0; i < 100; i++) submit_epoch++, torn = 1, make_fresh(b);
        CHECK(hashed - h0 <= 6 * 0x30000);
    } else if (!strcmp(t, "reading")) {          // the same bytes come back, and the marks after the upload
        Tex *a = made(0x80800, 0x30000);
        CHECK(seen(a) == 1);
        poke(0x90000), reading = 1, submit_epoch++;
        make_fresh(a);
        reading = 0;
        CHECK(memcmp(a->image, a->t.mem, a->t.L.size));
        write_at(0x80800, guest + 0x80800, 0x30000);   // the read ends: its pages are marked now
        CHECK(seen(a) == 1 && seen(a) == 0);
    } else if (!strcmp(t, "undecoded")) {
        Tex *a = made(0x80800, 0x30000);
        CHECK(seen(a) == 1);
        tex_keep_drop(a);                        // the GPU did not decode it
        write_at(0x80800, guest + 0x80800, 0x30000);
        CHECK(seen(a) == 1);
    } else if (!strcmp(t, "gpu")) {
        table = e;
        e->pub.gpu_owned = 1, e->gpu_dirty = 1;   // the GPU rendered over the image
        memset(e->image, 0xEE, sizeof e->image);
        CHECK(seen(e) == 0);
        poke(0x10BFF);
        vk_texture_host_rewrote(0x10C00);         // the storage counts again, its bytes those of the upload before
        CHECK(seen(e) == 1);
    } else if (!strcmp(t, "ticket")) {
        poke(0x10BFF);
        e->texpre_ticket = failed_ticket = 9;     // the cache read behind the image failed: it holds zeros
        CHECK(seen(e) == 1);
    } else if (!strcmp(t, "off")) {
        poke(0x10BFF);
        CHECK(seen(e) == 1);
    } else if (!strcmp(t, "random")) {
        Tex *v[7] = {e, tex(0x1CE00, 0x3100), tex(0x1FF00, 0x40), tex(0x1FF40, 0x5000), tex(0x30000, 0x4000),
                     tex(0x34000, 0x1234), made(0x36000, 0x18000)};
        Tex *stale = NULL;           // its last upload met a write: right again at its next draw
        uint32_t r = 12345;
        int checks = 0, up0 = uploads;
        for (int i = 0; i < 200000; i++) {
            r = r * 1664525 + 1013904223;
            uint64_t a = 0x10000 + (r >> 8) % 0x3E000;
            if (stale) seen(stale), stale = NULL;
            if (r % 7 == 0) write_at(a, guest + a, 1 + (r >> 20) % 64);   // the same bytes
            else if (r % 7 == 1) poke(a);
            else if (r % 7 == 2) write_at(v[(r >> 12) % 7]->pub.addr, v[(r >> 12) % 7]->t.mem, v[(r >> 12) % 7]->t.L.size);
            else {
                torn = r % 7 == 3;
                checks++, seen(v[(r >> 12) % 7]);
                if (r % 7 == 3) torn = 0, stale = v[(r >> 12) % 7];
            }
        }
        CHECK(uploads - up0 < checks / 2);
    } else {
        printf("no test %s\n", t);
        return 2;
    }
    printf("ok\n");
    return 0;
}
"""
)


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    keep = KEEP.read_text(encoding="utf-8")
    cuts = {
        "keep.inc": "\n".join(line for line in keep.splitlines() if not line.startswith("#include")),
        "upload.inc": srccut.function(UPLOAD, "static void upload(Tex *e) {"),
        "fresh.inc": srccut.between(UPLOAD, "static int hash_untracked(void)", "// make_fresh for draw bindings")
        + srccut.function(UPLOAD, "void make_fresh_snap("),
        "host.inc": srccut.function(ALIAS, "void vk_texture_host_rewrote("),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_tex_keep"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


def run(exe: Path, *args: str, **env: str) -> None:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MKW_")}
    r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=60, env={**clean, **env})
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


CASES = ("neighbour", "own", "aligned", "small", "again", "big", "created", "torn", "same_epoch", "changing", "reading",
         "undecoded", "gpu", "ticket", "random")  # fmt: skip


@pytest.mark.parametrize("page", ["0x1000", "0x4000"])  # 4 KiB, and Apple silicon's 16 KiB (#914)
@pytest.mark.parametrize("check", ["make_fresh", "make_fresh_snap"])
@pytest.mark.parametrize("case", CASES)
def test_keep(exe: Path, case: str, check: str, page: str) -> None:
    run(exe, case, page, str(int(check == "make_fresh_snap")))


def test_off_uploads_as_before(exe: Path) -> None:
    run(exe, "off", MKW_TEX_KEEP="0")
