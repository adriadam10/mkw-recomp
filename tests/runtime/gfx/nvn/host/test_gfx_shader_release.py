"""SPIR-V released after the prewarm (runtime/gfx/nvn/host/gfx_shader.c gfx_shader_spirv_release, gfx_shader_int.c
gfx_shader_int_rebuild), cut from the real sources with the file reads and the retyping stubbed:

- an integer variant the prewarm made is released with the programs it read, and a draw that asks for it gets the same
  words again, made from its program (inputs, outputs and images); released variants held 118 MiB of the C heap.
- a variant a draw made, or one whose SPIR-V a draw read, is kept.
- a variant of a program kept after a stalled prewarm is kept too: a build may still be reading it.
- a fragment variant's hash is taken when the prewarm makes it, so asking for it reads nothing back.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_shader_release.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
HOST = ROOT / "runtime/gfx/nvn/host"

HARNESS = r"""
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { SPIRV_KEPT, SPIRV_PREPARED, SPIRV_RELEASED };
enum { GFX_STAGE_VS, GFX_STAGE_FS, GFX_STAGE_CS };
enum { BUCKETS = 1, WORDS = 8, PLAT_PRIO_BELOW_NORMAL = 1 };
typedef struct GfxShader {
    struct GfxShader *next;
    uint8_t key[32];
    uint32_t *spirv;
    uint64_t words;
    volatile int32_t spirv_state;
    int stage;
    const struct GfxShader *int_of;
    uint64_t int_um, int_sm;
    int int_sc;
    uint64_t spirv_fnv;
} GfxShader;
typedef int PlatMutex;
typedef int PlatEvent;
#define PLAT_MUTEX_INIT 0
static GfxShader *buckets[BUCKETS];
static PlatMutex cache_lock;
static volatile int32_t hash_at_load = 1;
static const char *prepared_dir = "spirv";
static int file_reads, remade;

static void plat_mutex_lock(PlatMutex *m) { (*m)++; }
static void plat_mutex_unlock(PlatMutex *m) { (*m)--; }
static void plat_mutex_lock_shared(PlatMutex *m) { (*m)++; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (*m)--; }
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }
static int32_t plat_cas32(volatile int32_t *p, int32_t to, int32_t from) {   // the value it had
    int32_t old = *p;
    if (old == from) *p = to;
    return old;
}
static uint32_t plat_thread_id(void) { return 1; }
static uint64_t plat_now_ms(void) { return 0; }
static void plat_heap_trim(void) {}
static void plat_process_memory(uint64_t *rss, uint64_t *priv) { *rss = *priv = 0; }
static void plat_thread_background(void) {}
static void plat_thread_priority(int p) { (void)p; }
static void plat_event_init(PlatEvent *e, int manual, int set) { (void)manual, *e = set; }
static void plat_event_set(PlatEvent *e) { *e = 1; }
static void plat_event_wait(PlatEvent *e) { assert(*e); }
static int plat_thread_spawn(void (*f)(void *), void *arg, const char *name, int flags) {
    (void)name, (void)flags;
    f(arg);
    return 1;
}
static void rt_log(const char *fmt, ...) { (void)fmt; }
static void rt_fatal(const char *fmt, ...) { fprintf(stderr, "fatal: %s\n", fmt); exit(3); }
static void gfx_shader_key_hex(const uint8_t key[32], char out[65]) { snprintf(out, 65, "%02x", key[0]); }
static int gfx_shader_count(void) { return 16; }
static uint64_t fnv1a(const uint8_t *b, uint64_t n) {
    uint64_t h = 1;
    while (n--) h = h * 31 + *b++;
    return h;
}
static uint32_t *program(uint8_t id) {   // a program's words
    uint32_t *w = malloc(WORDS * 4);
    for (int i = 0; i < WORDS; i++) w[i] = id * 256u + (uint32_t)i;
    return w;
}
static uint8_t *prepared_spv(const uint8_t *key, uint64_t *n, int quiet) {
    (void)quiet;
    file_reads++, *n = WORDS * 4;
    return (uint8_t *)program(key[0]);
}
static uint32_t *retype(const uint32_t *w, uint64_t n, uint64_t um, uint64_t sm, uint32_t sc, uint64_t *out_n) {
    uint32_t *o = malloc((n + 1) * 4);
    for (uint64_t i = 0; i < n; i++) o[i] = w[i] ^ (uint32_t)(um << 8 ^ sm << 16 ^ (uint64_t)sc << 24);
    o[n] = 7, *out_n = n + 1, remade++;
    return o;
}
static uint32_t *spirv_int_io(const uint32_t *w, uint64_t n, uint32_t um, uint32_t sm, uint32_t sc, uint64_t *on) {
    return retype(w, n, um, sm, sc, on);
}
static uint32_t *spirv_int_images(const uint32_t *w, uint64_t n, uint64_t um, uint64_t sm, uint64_t *on,
                                  const char **why) {
    (void)why;
    return retype(w, n, um, sm, 0, on);
}
uint32_t *gfx_shader_int_rebuild(const GfxShader *v, uint64_t *words);
#include "pieces.inc"

static GfxShader *add(uint8_t id, int stage) {
    GfxShader *s = calloc(1, sizeof *s);
    s->key[0] = id, s->stage = stage, s->next = buckets[0], buckets[0] = s;
    return s;
}
static GfxShader *base(uint8_t id, int stage) {
    GfxShader *s = add(id, stage);
    s->spirv = program(id), s->words = WORDS, s->spirv_state = SPIRV_PREPARED;
    return s;
}
static GfxShader *variant(uint8_t id, const GfxShader *s, uint64_t um, uint64_t sm, int sc) {
    GfxShader *v = add(id, s->stage);
    v->spirv = retype(gfx_shader_spirv(s, NULL), s->words, um, sm, (uint32_t)sc, &v->words);
    gfx_shader_int_from(v, s, um, sm, sc);
    return v;
}

int main(void) {
    gfx_shader_spirv_quiet(1);   // the prewarm
    GfxShader *vs = base(1, GFX_STAGE_VS), *fs = base(2, GFX_STAGE_FS), *cs = base(3, GFX_STAGE_CS);
    GfxShader *held = base(4, GFX_STAGE_VS), *drawn = base(5, GFX_STAGE_VS);
    GfxShader *v[3] = {variant(11, vs, 3, 0, 1), variant(12, fs, 1, 2, 3), variant(13, cs, 0, 5, 0)};
    GfxShader *vheld = variant(14, held, 1, 0, 1), *vread = variant(15, vs, 0, 1, 1);
    uint32_t was[3][WORDS + 1];
    for (int i = 0; i < 3; i++) memcpy(was[i], v[i]->spirv, sizeof was[i]);
    uint64_t h = v[1]->spirv_fnv;
    assert(h && v[2]->spirv_fnv && !v[0]->spirv_fnv);
    gfx_shader_spirv_quiet(0);   // draws
    GfxShader *vdraw = variant(16, drawn, 1, 0, 1);
    assert(gfx_shader_spirv(vread, NULL));
    gfx_shader_spirv_keep(held);   // a stalled build's program

    gfx_shader_spirv_release();
    for (int i = 0; i < 3; i++) assert(v[i]->spirv_state == SPIRV_RELEASED && !v[i]->spirv);
    assert(vs->spirv_state == SPIRV_RELEASED && held->spirv && drawn->spirv);
    assert(vheld->spirv && vread->spirv && vdraw->spirv && vdraw->spirv_state == SPIRV_KEPT);

    remade = 0;
    assert(gfx_shader_spirv_fnv(v[1]) == h && !remade && !file_reads);
    for (int i = 0; i < 3; i++) {
        uint64_t n = 0;
        const uint32_t *w = gfx_shader_spirv(v[i], &n);
        assert(w && n == WORDS + 1 && !memcmp(w, was[i], sizeof was[i]) && v[i]->spirv_state == SPIRV_KEPT);
        assert(gfx_shader_spirv(v[i], NULL) == w);
    }
    assert(remade == 3 && file_reads == 3);   // each once, with its program read from its file
    assert(!spirv_lock && !cache_lock);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    shader, variants = HOST / "gfx_shader.c", HOST / "gfx_shader_int.c"
    pieces = (
        srccut.between(shader, "static PlatMutex spirv_lock", "int gfx_shader_bindings(")
        + srccut.between(shader, "typedef struct { size_t n; uint64_t bytes, before;", "int gfx_shader_stage(")
        + srccut.function(variants, "uint32_t *gfx_shader_int_rebuild(")
    )
    return srccut.build(tmp_path_factory.mktemp("release"), HARNESS, {"pieces.inc": pieces})


def test_the_prewarms_variants_are_released_and_made_again(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
