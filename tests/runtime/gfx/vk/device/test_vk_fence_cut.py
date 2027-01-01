"""What the game's fence waits see (gdone in runtime/gfx/vk/device/vk_sync.c, MKW_FENCE_CUT), cut from the real source:

- Only a cut releases empty follow-ups early. An ordinary completion leaves them on the full timeline.
- The remaining tail time accounts for elapsed callbacks and ignores a sample that finished before the wait.
- run_due runs a queue's side effects in order up to a value and leaves the later ones.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_fence_cut.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_sync.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t fence; void (*fn)(void *); void *arg; } Pending;
typedef struct { Pending *q; int head, n, cap; } PendQ;
#define CUTS 8
static uint64_t done, gdone, issued, gempty[CUTS];
static int st_lock, cv_done;
static void (*comp_cb_fn)(void *);
static int64_t comp_cb_since;
static uint64_t now = 1;
static uint64_t kern_now_ns(void) { return now; }
static int vk_tl_on(void) { return 0; }
static void cb_note(void (*fn)(void *), uint64_t ns) { (void)fn, (void)ns; }
static void plat_mutex_lock(int *m) { (void)m; }
static void plat_mutex_unlock(int *m) { (void)m; }
static void plat_cond_broadcast(int *c) { (void)c; printf("woken "); }
static void vk_tl_reached(uint64_t a, uint64_t b, int d) { (void)a, (void)b, (void)d; }

typedef struct { int cb, recorded, pend_clr_mask; uint64_t fence; } VkExec;
static int staging, vk_dump_armed, n_parts;
static const char *diagnostic, *xf_mode;
static int ru_on;
static _Thread_local int vk_exec_tail;
static uint64_t cut_part;
#define rt_knob(name, def) 1
#define RT_KNOB_ON(mode) (mode)
#define rt_log(...) ((void)0)
#define gfx_replay_async() 1
#define vk_exec_oq_busy() 0
#define vk_sim_on() 0
#define vk_pt_enabled() 0
#define vk_exec_flush_clears(ex) ((void)0)
#define vk_exec_pass_end(ex) ((void)0)
#define vk_exec_barrier(ex) ((void)0)
#define vk_exec_written_cut(ex) ((void)0)
#define vk_mem_mirror_end(cb, fence) 2
#define part_reset(ex) ((void)0)
static const char *cfg_get(const char *key) {
    if (!strcmp(key, "MKW_BIND_XF")) return xf_mode;
    return !strcmp(key, "MKW_SHADOW_RACE") ? diagnostic : NULL;
}
static int vk_texture_wb_prerecord(int cb, uint64_t fence, int *cut_ok) {
    if (!staging) *cut_ok = 0;
    return 3;   // reads of the first texture stay recorded if the next one could not reserve staging
}
static int vk_sync_cut(void) { cut_part = 42; return 2; }
#include "cut.inc"
#include "time.inc"
#include "due.inc"
#include "reached.inc"

static void say(void *arg) { printf("%s ", (const char *)arg); }

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "record")) {
        VkExec ex = {.cb = 1};
        staging = atoi(argv[2]), diagnostic = argv[3];
        if (argc > 4) xf_mode = argv[4], ru_on = atoi(argv[5]);
        vk_exec_fence_cut(&ex);
        printf("%d %d %d %d %llu ", ex.cb, ex.recorded, n_parts, vk_exec_tail, (unsigned long long)cut_part);
        vk_sync_cut_cancel();
        printf("%d %llu\n", vk_exec_tail, (unsigned long long)cut_part);
    } else if (!strcmp(argv[1], "time")) {
        cut_at = now;
        now += 3000000, cut_finished(1);   // last frame: the GPU went on for 3 ms
        printf("%llu ", (unsigned long long)vk_sync_cut_rest_ns());   // outside a cut
        cut_at = now, cut_running = 1;
        now += 1000000;   // 1 ms in earlier callbacks
        printf("%llu ", (unsigned long long)vk_sync_cut_rest_ns());
        now += 4000000;   // already 5 ms since the cut
        printf("%llu ", (unsigned long long)vk_sync_cut_rest_ns());
        cut_finished(0);   // GPU already finished at the first poll
        cut_at = now;
        printf("%llu\n", (unsigned long long)vk_sync_cut_rest_ns());
    } else if (!strcmp(argv[1], "reached") || !strcmp(argv[1], "whole")) {   // gdone issued value empty...
        gdone = strtoull(argv[2], 0, 0), issued = strtoull(argv[3], 0, 0);
        for (int i = 5; i < argc; i++) { uint64_t f = strtoull(argv[i], 0, 0); gempty[f % CUTS] = f; }
        uint64_t value = strtoull(argv[4], 0, 0);
        done = !strcmp(argv[1], "whole") ? value : value - 1;
        game_reached(value);
        printf("%llu\n", (unsigned long long)gdone);
    } else {
        Pending p[] = {{5, say, "a"}, {5, say, "b"}, {6, say, "c"}, {7, say, "d"}};
        PendQ q = {p, 0, 4, 4};
        run_due(&q, 6);
        printf("left %d\n", q.n);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "time.inc": srccut.between(SOURCE, "static uint64_t cut_at,", "static int due("),
        "due.inc": srccut.function(SOURCE, "static int due(") + "\n" + srccut.function(SOURCE, "static void run_due("),
        "cut.inc": srccut.function(ROOT / "runtime/gfx/vk/exec/vk_exec.c", "void vk_exec_fence_cut(")
        + srccut.function(SOURCE, "void vk_sync_cut_cancel("),
        "reached.inc": srccut.function(SOURCE, "static void game_reached("),
    }
    return srccut.build(tmp_path_factory.mktemp("fence_cut"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("args", "line"),
    [
        (("10", "12", "11"), "woken 11"),
        (("10", "12", "11", "12"), "woken 12"),  # 12 has nothing in it: done with 11
        (("10", "13", "11", "12", "13"), "woken 13"),
        (("10", "13", "11", "13"), "woken 11"),  # 12 has work
        (("10", "11", "11", "12"), "woken 11"),  # 12 is not submitted yet
        (("11", "12", "11", "12"), "woken 12"),  # submitted now: the game was told 11 is done
        (("12", "12", "11"), "12"),  # never back
    ],
)
def test_reached(exe: Path, args: tuple[str, ...], line: str) -> None:
    assert srccut.run(exe, "reached", *args).stdout.splitlines() == [line]


@pytest.mark.parametrize(
    ("staging", "diagnostic", "result"),
    [("1", "0", "2 5 1 1 42"), ("0", "0", "1 3 0 0 0"), ("1", "1", "1 0 0 0 0"), ("1", "frame", "1 0 0 0 0")],
)
def test_only_cut_when_the_remainder_is_guarded_and_writebacks_are_recorded(
    exe: Path, staging: str, diagnostic: str, result: str
) -> None:
    assert srccut.run(exe, "record", staging, diagnostic).stdout.strip() == result + " 0 0"


@pytest.mark.parametrize(("xf", "reuse", "cut"), [("use", "0", False), ("check", "0", True), ("0", "1", False)])
def test_reusing_bindings_across_submissions_keeps_the_full_fence(exe: Path, xf: str, reuse: str, cut: bool) -> None:
    result = "2 5 1 1 42" if cut else "1 0 0 0 0"
    assert srccut.run(exe, "record", "1", "0", xf, reuse).stdout.strip() == result + " 0 0"


def test_whole_submission_waits_for_each_empty_fence(exe: Path) -> None:
    assert srccut.run(exe, "whole", "10", "13", "11", "12", "13").stdout.splitlines() == ["woken 11"]


def test_callbacks_do_not_extend_the_tail(exe: Path) -> None:
    assert srccut.run(exe, "time").stdout.splitlines() == ["0 2000000 0 0"]


def test_due_in_order(exe: Path) -> None:
    assert srccut.run(exe, "due").stdout.splitlines() == ["a b c left 1"]
