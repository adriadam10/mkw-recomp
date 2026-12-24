"""What the right eye draws again (runtime/gfx/vk/exec/vk_stereo_dep.c), its table and its answer cut from the source and
fed frames made by hand:

- a course that brings new buffers in every frame never makes the table forget the ones in use: a pass that goes on from
  the last frame's picture is still told from the others after a thousand frames
- a frame that brings in thousands of new ones is noted all the same
- a shadow map a second player's pass has drawn over is drawn again for the first player's right eye, one that is still
  there is not
- a view's list of trees that a second view (Free Roam's map) has written over is made again for the right eye though it
  reads what the last frame left; a simulation that carries its own storage on never is, nor is anything with one view

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_stereo_dep.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_stereo_dep.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { RT_TRACE_GFX = 1, RT_TRACE_PERF = 2 };
typedef struct { int st_node, st_open, eye, eye_ahead; } VkExec;
typedef struct { int x; } tex_t;
typedef struct { int x; } view_t;
typedef struct { uint64_t key, addr, size; uint32_t sub; } VkTexStorage;
typedef struct { int bound; } VkTexImage;
static uint32_t rt_trace;
static uint64_t plat_now_ns(void) { return 1; }
static const uint8_t *gfx_shader_key(const void *s) { return s; }
static const VkTexImage *vk_texture_get(const tex_t *t) { (void)t; return NULL; }
static const VkTexImage *vk_texture_by_id(int i, void *a, void *b) { (void)i, (void)a, (void)b; return NULL; }
static int vk_texture_storage(const tex_t *t, const view_t *v, VkTexStorage *s) { (void)t, (void)v, (void)s; return 0; }
static int vk_texture_slot_storage(int i, VkTexStorage *s) { (void)i, (void)s; return 0; }
static void rt_log(const char *f, ...) { va_list a; va_start(a, f); vfprintf(stderr, f, a); fputc('\n', stderr); va_end(a); }
static void rt_fatal(const char *f, ...) { va_list a; va_start(a, f); vfprintf(stderr, f, a); va_end(a); exit(3); }
void vk_st_say(void);

#include "table.inc"
void unused(void) { ref_tex(NULL, NULL, 0), ref_slot(0, 0); }
#include "begin.inc"
#include "answer.inc"

static VkExec ex;
static int pass(void) { D.node[D.n] = (Node){.kind = PASS, .ref = (uint32_t)D.nref}; return D.n++; }
static void frame(void) { vk_st_note_begin(&ex, 1); }

enum { SCREEN = 0x100000, HISTORY = 0x900000, SHADOW = 0x200000, LIST = 0x300000, SIM = 0x400000, NEW = 0x10000000 };

int main(int argc, char **argv) {
    const char *s = argv[1];
    int n = argc > 2 ? atoi(argv[2]) : 0;
    if (!strcmp(s, "course")) {   // course N F: F frames, each with N buffers never seen before
        int frames = atoi(argv[3]);
        int right = 0, noted = 0;
        for (int f = 0; f < frames; f++) {
            frame();
            int from_last = pass();
            ref_buf(HISTORY, 4096, READ);         // before this frame's write: what the last frame left
            ref_buf(SCREEN + 0x40000, 4096, WRITE);
            for (int i = 0; i < n; i++) {
                if (i % 16 == 0) pass();
                ref_buf(NEW + 4096ull * (unsigned)(f * n + i), 4096, WRITE);
            }
            vk_st_note_start(&ex);
            pass(), ref_buf(SCREEN, 4096, WRITE);
            pass(), ref_buf(HISTORY, 4096, WRITE);
            vk_st_decide(&ex);
            noted += D.decided == 1;
            right += D.decided == 1 && D.old[from_last];
        }
        printf("%d %d\n", noted, right);
    }
    if (!strcmp(s, "players")) {   // players N: N players, each with a pass into the one shadow map and one that reads it
        int shadow[4] = {0};
        frame();
        for (int p = 0; p < n; p++) {
            shadow[p] = pass(), ref_buf(SHADOW, 4096, WRITE);
            if (!p) vk_st_note_start(&ex);
            pass(), ref_buf(SHADOW, 4096, READ), ref_buf(SCREEN + 0x10000ull * (unsigned)p, 4096, WRITE);
        }
        vk_st_decide(&ex);
        printf("%d\n", D.why[shadow[0]] != SHARED);
    }
    if (!strcmp(s, "map")) {   // map N: N views, each culls into the one list by who was hidden, draws it, renews who is hidden
        int cull[2] = {0}, draw[2], sim = 0;
        for (int f = 0; f < 2; f++) {
            frame();
            sim = pass(), D.node[sim].kind = DISPATCH, ref_buf(SIM, 4096, READ | WRITE);
            for (int v = 0; v < n; v++) {
                if (v == 0) {
                    cull[0] = pass(), D.node[cull[0]].kind = DISPATCH;
                    ref_buf(HISTORY, 4096, READ), ref_buf(LIST, 4096, WRITE);
                    vk_st_note_start(&ex);
                } else {
                    cull[v] = pass(), D.node[cull[v]].kind = DISPATCH;
                    ref_buf(HISTORY + 0x10000, 4096, READ), ref_buf(LIST, 4096, WRITE);
                    pass(), D.node[D.n - 1].kind = DISPATCH, ref_buf(SIM, 4096, WRITE | READ);
                }
                draw[v] = pass(), ref_buf(SCREEN + 0x10000ull * (unsigned)v, 4096, WRITE);
                pass(), D.node[D.n - 1].kind = DISPATCH, ref_buf(HISTORY + 0x10000ull * (unsigned)v, 4096, READ | WRITE);
            }
            vk_st_decide(&ex);
        }
        printf("%d %d %d %d\n", D.why[cull[0]] != SHARED, n > 1 && D.why[cull[1]] != SHARED, D.why[draw[0]] != SHARED,
               D.why[sim] != SHARED);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "table.inc": srccut.between(SOURCE, "enum { IDS", "// ---- the notes"),
        "begin.inc": srccut.between(SOURCE, "void vk_st_note_begin(", "void vk_st_note(VkExec"),
        "answer.inc": SOURCE.read_text(encoding="utf-8").split("// ---- the answer", 1)[1],
    }
    return srccut.build(tmp_path_factory.mktemp("stereo_dep"), HARNESS, cuts)


def out(exe: Path, *args: object) -> list[str]:
    r = srccut.run(exe, *[str(a) for a in args])
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


@pytest.mark.parametrize(("new", "frames"), [(57, 1000), (3000, 100)])
def test_new_storage_every_frame(exe: Path, new: int, frames: int) -> None:
    noted, right = map(int, out(exe, "course", new, frames))
    assert noted == frames
    assert right >= frames - 1  # the first frame has no last one


def test_a_shadow_map_drawn_over_is_drawn_again(exe: Path) -> None:
    assert out(exe, "players", 1) == ["0"]
    assert out(exe, "players", 2) == ["1"]


def test_a_list_the_map_has_written_over_is_made_again(exe: Path) -> None:
    assert out(exe, "map", 1) == ["0", "0", "1", "0"]
    assert out(exe, "map", 2) == ["1", "1", "1", "0"]
