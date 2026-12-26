"""The texture pins recordings point at and their sweep (the whole of runtime/gfx/nvn/api/nvn_cmd_pins.c, with the
recording copies and the replay's state played by the harness): a texture has one pin per initialization; two sweeps
with no reference free it, and none before; a pin named by a live copy (render target, copy or clear), held by the
replay's state or taken by a recording since the first of the two sweeps stays; a texture initialized again every frame
no longer adds a pin that lives for the run.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_cmd_pins.py
"""

from __future__ import annotations

import re
from pathlib import Path

import srccut

API = Path(__file__).resolve().parents[5] / "runtime/gfx/nvn/api"

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nvn_hmap.h"
typedef struct { uint32_t op, size; } op_hdr;
typedef struct { int w; uint64_t serial; } tex_t;
typedef tex_t NVNtexture;
typedef struct { int32_t n; const tex_t *color[8]; int pad[9]; const tex_t *depth; int tail; } p_set_rt;
typedef struct { uint64_t at; const tex_t *tex; } p_copy_b2t;
typedef struct { const tex_t *src, *dst; int z; } p_copy_t2t;
typedef struct { const tex_t *tex; int z; } p_clear_tex;
enum { OP_END, OP_BEGIN, OP_DRAW, OP_SET_RT, OP_COPY_B2T, OP_COPY_T2B, OP_COPY_T2T, OP_CLEAR_TEX };
static const void *nvn_op_payload(const op_hdr *h) { return h + 1; }

typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { (void)c, (void)m; }
static int signals;
static void plat_cond_signal(PlatCond *c) { (void)c; signals++; }
static void plat_thread_background(void) {}
static int plat_thread_spawn(void (*f)(void *), void *a, const char *n, size_t s) { (void)f, (void)a, (void)n, (void)s; return 1; }
static uint64_t plat_now_ns(void) { return 0; }
static uint64_t submits;
static uint64_t nvn_submit_count(void) { return submits; }
static const char *cfg_get(const char *n) { (void)n; return NULL; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { printf("fatal: %s\n", f); exit(3); }

// the recording copies: up to 4 recordings of one op
static struct { op_hdr b; op_hdr h; union { p_set_rt rt; p_copy_b2t c; p_copy_t2t t; p_clear_tex x; } p; op_hdr e; } rec[4];
static int live[4];
static void cmd_copies_refs(void (*walk)(const uint8_t *p, size_t n)) {
    for (int i = 0; i < 4; i++) if (live[i]) walk((const uint8_t *)&rec[i], sizeof rec[i]);
}
static const void *state_ref;   // the replay's state
static void vk_exec_pin_refs(void (*mark)(const void *)) { mark(state_ref), mark(NULL); }

#include "pins.inc"

static void *record(int i, uint32_t op) {
    memset(&rec[i], 0, sizeof rec[i]);
    rec[i].b = (op_hdr){OP_BEGIN, 8}, rec[i].h = (op_hdr){op, 8 + sizeof rec[i].p}, rec[i].e = (op_hdr){OP_END, 8};
    live[i] = 1;
    return &rec[i].p;
}
static uint32_t sweep(void) {   // what the replay thread and the sweeper do every PIN_SWEEP_SUBMITS
    submits += PIN_SWEEP_SUBMITS;
    int before = signals;
    nvn_pin_sweep_point();
    if (signals != before + 1) printf("the replay thread asked for no sweep\n"), exit(1);
    req_on = 0;
    return pin_sweep(req_ref, req_n);
}
static uint64_t kept(void) { return cmd_pin_count(NULL); }
#define CHECK(c, m) do { if (!(c)) { printf("%s (%llu kept)\n", m, (unsigned long long)kept()); return 1; } } while (0)

int main(void) {
    tex_t t[8];
    for (int i = 0; i < 8; i++) t[i] = (tex_t){i, 100 + i};
    CHECK(!cmd_tex_pin(NULL), "no texture, no pin");
    const tex_t *a = cmd_tex_pin(&t[0]);
    CHECK(a == cmd_tex_pin(&t[0]) && a != &t[0] && a->w == 0 && kept() == 1, "one immutable copy per initialization");
    t[0].serial = 200, t[0].w = 9;
    CHECK(cmd_tex_pin(&t[0]) != a && a->w == 0, "initialized again: another pin, the first as it was");

    submits = 10;
    ((p_set_rt *)record(0, OP_SET_RT))->color[3] = cmd_tex_pin(&t[1]);
    rec[0].p.rt.depth = cmd_tex_pin(&t[2]);
    ((p_copy_b2t *)record(1, OP_COPY_T2B))->tex = cmd_tex_pin(&t[3]);
    ((p_copy_t2t *)record(2, OP_COPY_T2T))->src = cmd_tex_pin(&t[4]);
    rec[2].p.t.dst = cmd_tex_pin(&t[5]);
    ((p_clear_tex *)record(3, OP_CLEAR_TEX))->tex = cmd_tex_pin(&t[6]);
    state_ref = cmd_tex_pin(&t[7]);
    CHECK(kept() == 9, "nine pins");
    CHECK(sweep() == 0 && kept() == 9, "one sweep without a reference frees nothing");
    CHECK(sweep() == 2 && kept() == 7, "the second frees the two nobody names, and only them");
    for (int i = 0; i < 5; i++) CHECK(sweep() == 0, "what a copy names or the state holds stays");
    CHECK(((const tex_t *)state_ref)->serial == 107 && rec[2].p.t.dst->serial == 105, "with its contents");

    live[0] = 0;
    CHECK(sweep() == 0 && sweep() == 2 && kept() == 5, "a copy gone: its two pins go after two sweeps");
    state_ref = NULL, live[1] = live[2] = live[3] = 0;
    CHECK(sweep() == 0, "one sweep");
    submits++;
    const tex_t *again = cmd_tex_pin(&t[7]);   // a recording under way took it, and no copy names it yet
    CHECK(sweep() == 4 && kept() == 1 && again->serial == 107, "taken again meanwhile: it stays");
    CHECK(sweep() == 1 && !kept(), "and goes when nothing came of it");

    uint64_t most = 0;
    for (int f = 0; f < 6000; f++, submits += 4) {   // MKW: 11 initializations a frame, ~4 submits
        for (int k = 0; k < 11; k++) t[0].serial = 1000 + (uint64_t)f * 11 + (uint64_t)k, cmd_tex_pin(&t[0]);
        int before = signals;
        nvn_pin_sweep_point();
        if (signals != before) req_on = 0, pin_sweep(req_ref, req_n);
        if (kept() > most) most = kept();
    }
    CHECK(most <= 3 * 11 * PIN_SWEEP_SUBMITS / 4, "textures initialized every frame level off");
    return 0;
}
"""


def test_a_pin_goes_when_nothing_refers_to_it(tmp_path: Path) -> None:
    text = (API / "nvn_cmd_pins.c").read_text(encoding="utf-8")
    cuts = {
        "nvn_hmap.h": (API / "nvn_hmap.h").read_text(encoding="utf-8"),
        "pins.inc": re.sub(r"#include .*\n", "", text),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Wno-unused-function")))
    assert r.returncode == 0, r.stdout + r.stderr
