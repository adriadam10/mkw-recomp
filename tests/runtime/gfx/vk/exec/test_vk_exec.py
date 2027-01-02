"""The game's queues taking turns inside one submission in runtime/gfx/vk/exec/vk_exec.c (OP_QUEUE), cut from the
real source with a replay state of the fields it names:

- vk_exec_queue_swap: each queue goes on with the replay state it had (Hookshot: one queue's draws otherwise went on
  with what the other had set); a queue first seen goes on from the current state; what belongs to the command buffer
  being recorded (buffer, fence, counters, views, clears ahead) is kept, the pass is closed and everything is marked
  dirty. Past 4 queues a new one is not saved. #449: the swap is one function the serial replay and the chunks share.
- VK_ST_QUEUE (stereoscopic 3D): the state kept for the right eye comes back, the command buffer's own part kept.
- queue_switch: ends the pass and puts a barrier before the swap; only a return to a known queue starts a new command
  buffer state (draw cache dropped).
- MKW_QUEUE_CUT=1 (a diagnosis, #678): what was recorded goes to the GPU after that barrier, before the next queue's
  work; with nothing recorded since the last part, no empty part.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_exec.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define VK_EXEC_DIRTY_ALL 0xffu
typedef struct {
    int prog, blend;                         // queue state
    int cb, fence, recorded, in_pass;        // the command buffer's
    int views, nviews, cap_views, barrier_at, last_dispatch, clear_run_at, nclr, clr[4];
    int fbl_img[4], fbl_aspect[4], nfbl, fbl_mask, fb_dirty, dopt_img, dopt_aspect;
    const void *fb_fs;
    uint64_t tex_serial, fs_tex_serial, pass_serial;
    unsigned dirty, rt_resolved;
    int eye, eye_ahead, hud, st_node, st_open;    // stereoscopic 3D
} VkExec;

#include "queues.inc"

#define VK_ST_QUEUE UINT64_MAX
static VkExec kept;          // vk_stereo.c's: where the cameras' part of the frame began
static VkExecQueues kept_q;
static void vk_st_right_eye(VkExec *w, VkExecQueues *t) { *w = kept, *t = kept_q, w->eye = 2, w->eye_ahead = 1; }
int vk_st_eye;
static void vk_tmp_right_eye(void) { printf("upscaler: right eye\n"); }

static void vk_exec_pass_end(VkExec *ex) { ex->in_pass = 0; printf("pass end\n"); }
static void vk_exec_barrier(VkExec *ex) { (void)ex; printf("barrier\n"); }
static void dc_drop(const char *why) { printf("drop %s\n", why); }
static void vk_exec_draw_new_cb(void) { printf("new cb\n"); }
static void queue_switch_log(uint64_t id) { (void)id; }
static const char *cfg_get(const char *k) { return getenv(k); }
#define rt_log(...) ((void)0)
static int part_start;
static uint64_t x_pos, n_parts;
static void vk_sync_split_cover(uint64_t ops) { (void)ops; }
static int vk_sync_split(void) { printf("part sent\n"); return 1; }
static void part_reset(VkExec *ex) { part_start = ex->recorded; }

#include "swap.inc"

static void show(const VkExec *e) {
    printf("prog %d blend %d cb %d fence %d recorded %d in_pass %d views %d clr %d fbl %d fb_fs %d tex %llu fstex %llu "
           "pass %llu dirty %#x\n", e->prog, e->blend, e->cb, e->fence, e->recorded, e->in_pass, e->views, e->clr[0],
           e->fbl_img[0], e->fb_fs != NULL, (unsigned long long)e->tex_serial, (unsigned long long)e->fs_tex_serial,
           (unsigned long long)e->pass_serial, e->dirty);
}

int main(int argc, char **argv) {
    (void)argc;
    VkExec ex = {0};
    VkExecQueues t = {0};
    const char *s = argv[1];
    if (!strcmp(s, "swap")) {
        ex.prog = 1, ex.blend = 1;
        printf("%d\n", vk_exec_queue_swap(&t, &ex, 0xA));   // A first seen: goes on from ex
        ex.prog = 2, ex.blend = 2;                          // A's state
        printf("%d\n", vk_exec_queue_swap(&t, &ex, 0xB));   // B first seen: from A's
        ex.prog = 3;                                        // B's
        ex.cb = 7, ex.fence = 8, ex.recorded = 9, ex.in_pass = 1, ex.views = 5, ex.clr[0] = 6, ex.fbl_img[0] = 4;
        ex.fb_fs = &ex, ex.tex_serial = 10, ex.fs_tex_serial = 15, ex.pass_serial = 20, ex.dirty = 0;
        printf("%d\n", vk_exec_queue_swap(&t, &ex, 0xA));   // back to A: its state, the command buffer's kept
        show(&ex);
        printf("%d\n", vk_exec_queue_swap(&t, &ex, 0xA));   // A again: nothing
        printf("%d\n", vk_exec_queue_swap(&t, &ex, 0xB));
        show(&ex);
    }
    if (!strcmp(s, "eye")) {
        vk_exec_queue_swap(&QS, &ex, 0xA);
        ex.prog = 2, ex.blend = 2;
        kept = ex, kept_q = QS;                             // the left eye begins
        vk_exec_queue_swap(&QS, &ex, 0xB);
        ex.prog = 3, ex.eye = 1, ex.hud = 1;
        ex.cb = 7, ex.fence = 8, ex.recorded = 9, ex.views = 5, ex.clr[0] = 6, ex.fbl_img[0] = 4, ex.dirty = 0;
        vk_exec_queue_swap(&QS, &ex, VK_ST_QUEUE);
        show(&ex);
        printf("eye %d ahead %d hud %d queue %llx of %d\n", ex.eye, ex.eye_ahead, ex.hud, (unsigned long long)QS.cur, QS.n);
    }
    if (!strcmp(s, "full")) {   // queues 1..6: the table keeps 4
        for (int q = 1; q <= 6; q++) vk_exec_queue_swap(&t, &ex, (uint64_t)q), ex.prog = q * 10;   // its state
        printf("n %d\n", t.n);
        for (int q = 1; q <= 6; q++) {
            ex.prog = -1;
            int r = vk_exec_queue_swap(&t, &ex, (uint64_t)q);
            printf("%d:%d:%d ", q, r, ex.prog);
        }
        printf("\n");
    }
    if (!strcmp(s, "switch")) {
        queue_switch(&ex, 0);     // the current one: nothing
        queue_switch(&ex, 0xA);   // first seen
        queue_switch(&ex, 0xB);
        queue_switch(&ex, 0xA);   // back: a new command buffer state
    }
    if (!strcmp(s, "cut")) {
        ex.recorded = 3;
        queue_switch(&ex, 0xA);
        queue_switch(&ex, 0xB);   // nothing recorded in A's turn
        printf("parts %d\n", (int)n_parts);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "queues.inc": srccut.between(HEADER, "#define VK_EXEC_QUEUES", "int vk_exec_queue_swap("),
        "swap.inc": "static VkExecQueues QS;\n"
        + srccut.function(SOURCE, "int vk_exec_queue_swap(")
        + srccut.function(SOURCE, "static void queue_cut(")
        + srccut.function(SOURCE, "static void queue_switch("),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec"), HARNESS, cuts, flags=flags)


def out(exe: Path, case: str) -> list[str]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_each_queue_goes_on_with_its_own_state(exe: Path) -> None:
    lines = out(exe, "swap")
    assert lines[:3] == ["1", "1", "2"]
    # A's program and blend come back; the command buffer, fence, counters, views, clears ahead and feedback images
    # stay; the pass closed, the fragment-shader feedback forgotten, serials bumped, everything dirty
    assert (
        lines[3]
        == "prog 2 blend 2 cb 7 fence 8 recorded 9 in_pass 0 views 5 clr 6 fbl 4 fb_fs 0 tex 11 fstex 16 pass 21 dirty 0xff"
    )
    assert lines[4] == "0"
    assert lines[5] == "2"
    assert lines[6].startswith("prog 3 blend 2 cb 7 fence 8 recorded 9 ")


def test_the_right_eye_starts_where_the_left_one_did(exe: Path) -> None:
    lines = out(exe, "eye")
    assert lines[-3] == "upscaler: right eye"
    assert lines[-2].startswith("prog 2 blend 2 cb 7 fence 8 recorded 9 in_pass 0 views 5 clr 6 fbl 4 ")
    assert lines[-2].endswith("dirty 0xff")
    assert lines[-1] == "eye 2 ahead 1 hud 0 queue a of 0"  # A was not left before the left eye began: nothing saved yet


def test_past_four_queues_a_new_one_is_not_saved(exe: Path) -> None:
    lines = out(exe, "full")
    assert lines[0] == "n 4"
    # 1-4 come back with their programs; 5 (never saved: the table was full when it was left) goes on from ex; 6
    # (current at the end) is saved over nothing and goes on too
    assert lines[1].split() == ["1:2:10", "2:2:20", "3:2:30", "4:2:40", "5:1:-1", "6:1:-1"]


def test_each_queues_turn_is_a_part_of_its_own_when_asked(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "part sent" not in out(exe, "cut")
    monkeypatch.setenv("MKW_QUEUE_CUT", "1")
    assert out(exe, "cut") == ["pass end", "barrier", "part sent", "pass end", "barrier", "parts 1"]


def test_a_switch_closes_the_pass_and_waits_before_swapping(exe: Path) -> None:
    assert out(exe, "switch") == [
        "pass end", "barrier",
        "pass end", "barrier",
        "pass end", "barrier", "drop a queue switch", "new cb",
    ]  # fmt: skip
