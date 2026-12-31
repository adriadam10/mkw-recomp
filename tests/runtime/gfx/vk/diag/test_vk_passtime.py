"""runtime/gfx/vk/diag/vk_passtime.c (MKW_PASS_TIMING, MKW_GPU_PHASES), compiled whole with the breadcrumbs' own calls
(vk_crumbs.c) and a GPU the test runs: each mark's time, from command buffers recorded in any order; the GPU idle until
a late command buffer apart from what lies between marks; marks recorded twice, inside one another, past the ring's end,
for another queue or with the breadcrumbs off; a pass named by its only program; the draws of a pass; timestamps of few
bits that start again; the file with every mark, also when the process ends without letting the device go, and each
frame at the host's time although the two clocks go apart.

Why: until 30/12/2026 the timer kept the recording on one thread, so it measured a frame the game never records.

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_passtime.py
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

import pytest
import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_passtime.c"
CRUMBS = ROOT / "runtime/gfx/vk/diag/vk_crumbs.c"
HEADER = ROOT / "runtime/gfx/vk/diag/vk_crumbs.h"

# The GPU: a command buffer is a list of timestamps and of work, both in ms; submitted at a moment, it starts once the
# front end is there, its work once the work before it is done; a barrier holds the front end until then. A timestamp at the
# top is the front end's clock, the others wait for the work. A tick is 1 ms; of a timestamp only the lowest BITS are there.
HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct Cmds *VkCommandBuffer;
typedef int VkQueryPool, VkDevice, VkPhysicalDevice, VkFormat;
enum { VK_SUCCESS = 0, VK_QUERY_RESULT_64_BIT = 1, VK_QUERY_RESULT_WITH_AVAILABILITY_BIT = 4, VK_QUERY_TYPE_TIMESTAMP = 2,
       VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT = 1, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT = 0x10000,
       VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,
       VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO };
typedef struct { int sType; int hostQueryReset; } VkPhysicalDeviceVulkan12Features;
typedef struct { int sType; void *pNext; } VkPhysicalDeviceFeatures2;
typedef struct { int sType, queryType; uint32_t queryCount; } VkQueryPoolCreateInfo;
typedef struct { VkDevice device; VkPhysicalDevice phys; struct { struct { float timestampPeriod; } limits; } props; } VkCtx;
typedef struct GfxShader GfxShader;
typedef struct { uint64_t frames; } GfxStats;
static GfxStats gfx_counters;
static VkCtx ctx = {.props.limits.timestampPeriod = 1e6f};
static VkCtx *vk_ctx(void) { return &ctx; }

enum { VK_CRUMB_PASS, VK_CRUMB_DISPATCH, VK_CRUMB_UPLOAD, VK_CRUMB_OP, VK_CRUMB_DRAW };
#include "mark.inc"

typedef int PlatMutex, PlatEvent;
typedef struct PlatThread PlatThread;
#define PLAT_MUTEX_INIT 0
enum { PLAT_PRIO_LOWEST = -2 };
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_event_init(PlatEvent *e, int manual, int set) { (void)manual, *e = set; }
static void plat_event_set(PlatEvent *e) { *e = 1; }
static int plat_event_wait_ns(PlatEvent *e, uint64_t ns) { (void)ns; return *e; }
static void plat_thread_background(void) {}
static void plat_thread_priority(int p) { (void)p; }
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *name) { (void)fn, (void)name; return arg ? arg : (void *)1; }
static void plat_thread_join(PlatThread *t) { (void)t; }
#define rt_fatal(...) abort()
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f), vprintf(f, a), va_end(a);
    putchar('\n');
}

static const char *how, *path;
static int ab;
static int rt_ab(void) { return ab; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static const char *cfg_get(const char *n) { return !strcmp(n, "MKW_PASS_TIMING") ? how : path; }
static int rt_knob(const char *n, const char *def) {
    const char *e = !strcmp(n, "PASS_TIMING") && how ? how : def;
    return !strcmp(e, "ab") ? 2 : strcmp(e, "0") != 0;
}

static uint64_t issued, done;
static uint64_t vk_sync_issued(void) { return issued; }
static uint64_t vk_sync_fence_done(void) { return done; }
static uint32_t vk_ts_bits(void) { return getenv("BITS") ? (uint32_t)atoi(getenv("BITS")) : 64; }
static uint64_t kept(int64_t t) { return (uint64_t)t & UINT64_MAX >> (64 - vk_ts_bits()); }
static int64_t front, work = 100;   // the clocks of the front end and of the work done
static int64_t ahead = 500;         // the host's clock, before the GPU's
static uint64_t plat_now_ns(void) { return (uint64_t)((front > work ? front : work) + ahead) * 1000000; }
static int vk_tl_clock(double *ns, int64_t *off) {
    *ns = 1e6, *off = (int64_t)(plat_now_ns() - kept(front > work ? front : work) * 1000000);
    return 1;
}
static const char *fmt_name(VkFormat f, char tmp[16]) { snprintf(tmp, 16, "f%d", f); return tmp; }

enum { WORK = 0, BARRIER = -1 };   // or a timestamp's stage
struct Cmds { int n; struct { int stage; uint32_t q; int ms; } c[512]; };
static uint64_t stamps[1 << 17];
static uint8_t written[1 << 17];
static void vkGetPhysicalDeviceFeatures2(VkPhysicalDevice p, VkPhysicalDeviceFeatures2 *f) {
    (void)p, ((VkPhysicalDeviceVulkan12Features *)f->pNext)->hostQueryReset = 1;
}
static int vkCreateQueryPool(VkDevice d, const VkQueryPoolCreateInfo *i, void *a, VkQueryPool *p) {
    (void)d, (void)a, (void)p;
    return i->queryCount <= sizeof written ? VK_SUCCESS : -1;
}
static void vkDestroyQueryPool(VkDevice d, VkQueryPool p, void *a) { (void)d, (void)p, (void)a; }
static void vkResetQueryPool(VkDevice d, VkQueryPool p, uint32_t q, uint32_t n) { (void)d, (void)p, memset(written + q, 0, n); }
static void vkCmdWriteTimestamp2(VkCommandBuffer cb, int stage, VkQueryPool p, uint32_t q) {
    (void)p, cb->c[cb->n].stage = stage, cb->c[cb->n].q = q, cb->n++;
}
static int vkGetQueryPoolResults(VkDevice d, VkQueryPool p, uint32_t q, uint32_t n, size_t size, void *out, size_t stride, int fl) {
    (void)d, (void)p, (void)size, (void)fl;
    for (uint32_t i = 0; i < n; i++) {
        uint64_t *o = (uint64_t *)((char *)out + i * stride);
        if (written[q + i]) o[0] = stamps[q + i];
        o[1] = written[q + i];
    }
    return VK_SUCCESS;
}
static void gpu(VkCommandBuffer cb, int ms) { cb->c[cb->n].stage = WORK, cb->c[cb->n].ms = ms, cb->n++; }
static void barrier(VkCommandBuffer cb) { cb->c[cb->n++].stage = BARRIER; }
static void submit(VkCommandBuffer cb, int64_t now) {
    if (now > front) front = now;
    for (int i = 0; i < cb->n; i++) {
        if (cb->c[i].stage == WORK) {
            work = (front > work ? front : work) + cb->c[i].ms;
        } else if (cb->c[i].stage == BARRIER) {
            front = front > work ? front : work;
        } else {
            if (written[cb->c[i].q]) printf("TWICE %u\n", cb->c[i].q);
            stamps[cb->c[i].q] = kept(cb->c[i].stage == VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT || front > work ? front : work);
            written[cb->c[i].q] = 1;
        }
    }
    cb->n = 0;
}
static void value_done(void) { issued++, done = issued; }   // the value being recorded: submitted, and reached

enum { RING = 4096 };
static int active, mode_, draws, each_draw, listing;
static uint32_t seq, markers;
static Mark ring[RING];
static void mark(VkCommandBuffer cb, uint32_t word, uint32_t id) { (void)cb, (void)word, (void)id, markers++; }
static void crumb_list(int kind, uint32_t id) { (void)kind, (void)id; }
#include "passtime.inc"
#define mode mode_
#include "crumbs.inc"
#undef mode

static struct Cmds A, B, C, U;
static const uint8_t V1[32] = {0xa1}, F1[32] = {0xf1}, V2[32] = {0xa2}, F2[32] = {0xf2}, K1[32] = {0xc1, 2, 3, 4};
static const VkFormat COL[8] = {37, 97};

static void pass(VkCommandBuffer cb, uint32_t w, uint32_t h, int ms) {
    uint32_t m = vk_crumb_begin(cb, VK_CRUMB_PASS, w, h, 1, 2, COL, 126);
    gpu(cb, ms), vk_crumb_end(cb, VK_CRUMB_PASS, m);
}
static void dispatch(VkCommandBuffer cb, const uint8_t *k, int ms) {
    uint32_t m = vk_crumb_begin(cb, VK_CRUMB_DISPATCH, 8, 8, 1, 0, NULL, 0);
    vk_crumb_cs(m, k), gpu(cb, ms), vk_crumb_end(cb, VK_CRUMB_DISPATCH, m);
}
static void op(VkCommandBuffer cb, const char *what, uint32_t w, uint32_t h, int ms) {
    uint32_t m = vk_crumb_op(cb, what, w, h);
    gpu(cb, ms), vk_crumb_end(cb, VK_CRUMB_OP, m);
}
static void end_of(VkCommandBuffer cb, int kind, uint32_t m) { vk_crumb_end(cb, kind, m); }
static void present(int64_t now) {   // the present counts its frame, then makes its marks
    gfx_counters.frames++;
    op(&C, "present scaling", 640, 360, 1), submit(&C, now);
}

static int64_t t0;   // when it is submitted
static void frame_whole(void) {
    // two chunks recorded at once, the later one first; the GPU gets the second 7 ms after it ran out of work
    pass(&B, 640, 360, 10), gpu(&B, 2), dispatch(&B, K1, 4);
    pass(&A, 640, 360, 5), op(&A, "depth clear", 64, 32, 3);
    uint32_t u = vk_crumb_begin(&U, VK_CRUMB_UPLOAD, 9, 0, 0, 0, NULL, 0);
    gpu(&U, 6), vk_crumb_end(&U, VK_CRUMB_UPLOAD, u);
    submit(&U, t0), submit(&A, t0), submit(&B, t0 + 121), value_done();
    present(t0);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *t = argv[1];
    how = getenv("HOW"), path = getenv("OUT"), active = mode_ = getenv("CRUMBS") != NULL;
    each_draw = vk_pt_init();
    if (!strcmp(t, "whole")) {
        frame_whole(), vk_pt_flush(1, 1);
        printf("markers %u\n", markers);
    } else if (!strcmp(t, "off")) {
        frame_whole(), vk_pt_flush(1, 1);
        printf("init %d marks %u\n", each_draw, seq);
    } else if (!strcmp(t, "frames")) {   // the reader alone: a line at frame 600, with no flush
        for (int i = 0; i < 610; i++) t0 = work - 100, frame_whole(), read_slots(0);
    } else if (!strcmp(t, "replay")) {   // the first frame loads everything
        op(&A, "loading", 0, 0, 900), submit(&A, 0), value_done(), present(0), vk_pt_flush(1, 1);
        for (int i = 0; i < 2; i++) frame_whole();
        vk_pt_flush(3, 3);
    } else if (!strcmp(t, "again")) {
        // a chunk recorded and left, its work recorded again by another command buffer
        pass(&A, 100, 100, 50), A.n = 0;
        pass(&B, 100, 100, 5), submit(&B, 0), value_done();
        read_slots(0);
        printf("before its fence: read %llu\n", (unsigned long long)tail - 1);
        value_done(), value_done(), read_slots(0);
        printf("after: read %llu\n", (unsigned long long)tail - 1);
        vk_pt_flush(1, 1);
    } else if (!strcmp(t, "nested")) {   // a clear made under a barrier's mark; a copy that ends the pass it comes in
        uint32_t m = vk_crumb_op(&A, "barrier", 0, 0);
        gpu(&A, 1), op(&A, "colour clear", 8, 8, 3), gpu(&A, 2), op(&A, "depth clear", 8, 8, 4), gpu(&A, 1);
        end_of(&A, VK_CRUMB_OP, m), gpu(&A, 5);
        m = vk_crumb_begin(&A, VK_CRUMB_PASS, 64, 64, 1, 0, NULL, 0);
        gpu(&A, 7);
        uint32_t c = vk_crumb_op(&A, "copy_b2b", 0, 0);
        end_of(&A, VK_CRUMB_PASS, m), gpu(&A, 6), end_of(&A, VK_CRUMB_OP, c);
        submit(&A, 0), value_done(), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "tail")) {   // work at the end of a command buffer, and the next one behind a barrier
        pass(&A, 64, 64, 5), op(&A, "mirror write-back", 3, 0, 4), submit(&A, 0);
        barrier(&B), pass(&B, 64, 64, 5), submit(&B, 0), value_done(), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "boot")) {   // the window's first pictures, before any frame; then six frames, a menu redraw
        for (int i = 0; i < 3; i++) op(&C, "present scaling", 640, 360, 1), submit(&C, 0);
        for (int i = 0; i < 6; i++) {
            pass(&A, 64, 64, 5), submit(&A, 0), value_done(), present(0);
            if (i == 2) op(&C, "menu redraw: overlay", 640, 360, 2), submit(&C, 0);
        }
        vk_pt_flush(6, 6);
    } else if (!strcmp(t, "away")) {
        pass(&A, 64, 64, 5);
        for (int i = 0; i < 2; i++) vk_pt_away(1), op(&C, "present scaling", 640, 360, 50), C.n = 0, vk_pt_away(0);
        submit(&A, 0), value_done(), present(0), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "killed")) {
        for (int i = 0; i < 9; i++) frame_whole(), read_slots(0);
        fflush(stdout), _Exit(0);
    } else if (!strcmp(t, "programs")) {
        uint32_t m = vk_crumb_begin(&A, VK_CRUMB_PASS, 64, 64, 1, 0, NULL, 0);
        for (int i = 0; i < 3; i++) vk_crumb_draw(&A, V1, F1, 3), gpu(&A, 2);
        vk_crumb_end(&A, VK_CRUMB_PASS, m);
        m = vk_crumb_begin(&A, VK_CRUMB_PASS, 64, 64, 1, 0, NULL, 0);
        vk_crumb_draw(&A, V1, F1, 3), gpu(&A, 1), vk_crumb_draw(&A, V2, F2, 3), gpu(&A, 4), vk_crumb_draw(&A, V1, NULL, 3);
        gpu(&A, 1), vk_crumb_end(&A, VK_CRUMB_PASS, m);
        submit(&A, 0), value_done(), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "reused")) {   // MKW_REUSE: draws whose programs are not known
        uint32_t m = vk_crumb_begin(&A, VK_CRUMB_PASS, 64, 64, 1, 0, NULL, 0);
        vk_crumb_draw(&A, V1, F1, 3), vk_crumb_draw(&A, NULL, NULL, 0), gpu(&A, 2), vk_crumb_end(&A, VK_CRUMB_PASS, m);
        m = vk_crumb_begin(&A, VK_CRUMB_PASS, 64, 64, 1, 0, NULL, 0);
        vk_crumb_draw(&A, NULL, NULL, 0), gpu(&A, 2), vk_crumb_end(&A, VK_CRUMB_PASS, m);
        submit(&A, 0), value_done(), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "full")) {   // the ring is 8 slots here
        for (int i = 0; i < 12; i++) op(&A, "copy", 0, 0, 1);
        submit(&A, 0), value_done(), read_slots(0);
        for (int i = 0; i < 5; i++) op(&A, "copy", 0, 0, 1);
        submit(&A, 0), value_done(), vk_pt_flush(1, 1);
    } else if (!strcmp(t, "drift")) {   // the clocks go apart while the timer is off, a whole block
        for (int i = 0; i < 40; i++) {
            ab = i < 6 || i >= 34, ahead += 10 * !ab;
            t0 = work - 100, frame_whole(), read_slots(0);
        }
    } else if (!strcmp(t, "ab")) {
        for (int i = 0; i < 4; i++) ab = i & 1, op(&A, "copy", 0, 0, 1), submit(&A, 0), value_done();
        vk_pt_flush(1, 1);
    }
    vk_pt_release();
    return 0;
}
"""


def build(folder: Path, slots: int = 32768) -> Path:
    source = SOURCE.read_text(encoding="utf-8")
    assert "SLOTS = 32768," in source
    body = re.sub(r'^#include ".*\n', "", source.replace("SLOTS = 32768,", f"SLOTS = {slots},"), flags=re.M)
    marks = re.sub(r'^#include "vk\.h"\n|^#pragma once\n', "", HEADER.read_text(encoding="utf-8"), flags=re.M)
    heads = ("uint32_t vk_crumb_begin(", "uint32_t vk_crumb_op(", "void vk_crumb_cs(", "void vk_crumb_end(",
             "void vk_crumb_draw(")  # fmt: skip
    calls = "static _Thread_local uint32_t prev;\n" + "\n".join(srccut.function(CRUMBS, h) for h in heads)
    return srccut.build(folder, HARNESS, {"mark.inc": marks, "passtime.inc": body, "crumbs.inc": calls})


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("passtime"))


def run(exe: Path, test: str, **env: str) -> list[str]:
    r = subprocess.run([str(exe), test], capture_output=True, text=True, timeout=30, env={**os.environ, **env})
    assert r.returncode == 0, r.stderr
    assert "TWICE" not in r.stdout, "a timestamp was written twice without a reset between"
    return r.stdout.splitlines()


def test_every_mark_of_a_frame_recorded_on_several_threads(exe: Path) -> None:
    _, line, outside, markers = run(exe, "whole", HOW="1")
    # uploads 6, the two passes 5 and 10, the clear 3, the dispatch 4, the present 1; the GPU ran out of work at 114,
    # the second chunk came at 121, and 2 ms of it are nobody's
    assert "at frame 1 (all 38.00; compute 4.00 in 1.0 dispatches); outside 9.00; 640x360 15.00 (2.0 passes); " in line
    assert "; uploads 6.00 (1.0)" in line and "; compute c1020304 4.00 (1.0)" in line
    assert "; op depth clear 3.00 (1.0)" in line and "; op present scaling 1.00 (1.0)" in line
    assert outside.endswith("idle until the next part 7.00 (1.0); between marks 2.00 (1.0)")
    assert markers == "markers 0", "the breadcrumbs are off here: no marker words, times all the same"
    assert run(exe, "whole", HOW="1", CRUMBS="1")[1:] == [line, outside, "markers 12"]


def test_off_there_is_nothing(exe: Path, tmp_path: Path) -> None:
    for env in ({}, {"HOW": "0"}, {"HOW": "0", "OUT": str(tmp_path / "no.tsv")}):
        assert run(exe, "off", **env) == ["init 0 marks 0"]
    assert not (tmp_path / "no.tsv").exists()


def test_a_queue_without_timestamps_is_said(exe: Path) -> None:
    said, after = run(exe, "off", HOW="1", BITS="0")
    assert said.endswith("nothing is timed") and after == "init 0 marks 0"


def test_a_line_every_600_frames_from_the_reader(exe: Path) -> None:
    (line,) = [x for x in run(exe, "frames", HOW="1") if "by pass size" in x]
    assert " at frame 600 " in line
    assert "; 640x360 15.00 (2.0 passes)" in line, "per frame, over the frames added up"


def test_a_replays_first_frame_has_its_own_line(exe: Path) -> None:
    first, rest = [x for x in run(exe, "replay", HOW="1") if "by pass size" in x]
    assert " at frame 1 (all 901.00; " in first
    assert " at frame 3 (all 31.00; " in rest and "loading" not in rest, "the mean of the two after it"


def test_a_chunk_recorded_twice_counts_once(exe: Path) -> None:
    out = run(exe, "again", HOW="1")
    assert out[1:3] == ["before its fence: read 0", "after: read 2"]
    assert "; 100x100 5.00 (1.0 passes)" in out[3]
    assert "0 with the ring full, 0 read after their frame was added up, 1 that never ran" in out[5]


def test_the_mark_begun_last_has_the_time(exe: Path) -> None:
    line = run(exe, "nested", HOW="1")[1]
    assert "(all 29.00; " in line and "; outside 5.00; " in line
    assert "; op barrier 4.00 (1.0)" in line, "what is left of its 11 ms"
    assert "; op colour clear 3.00 (1.0)" in line and "; op depth clear 4.00 (1.0)" in line
    assert "; 64x64 7.00 (1.0 passes)" in line and "; op copy_b2b 6.00 (1.0)" in line


def test_marked_work_at_a_command_buffers_end_is_not_idle(exe: Path) -> None:
    line, outside = run(exe, "tail", HOW="1")[1:3]
    assert "(all 14.00; " in line and "; op mirror write-back 4.00 (1.0)" in line
    assert outside.endswith("idle until the next part 0.00 (0.0); between marks 0.00 (0.0)")


def test_the_frame_of_a_mark(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "boot", OUT=str(out))
    marks = {r.split("\t")[1]: len(r.split("\t")) - 3 for r in out.read_text(encoding="utf-8").splitlines() if r[0] == "F"}
    # the boot's pictures are no frame's; the menu's redraw after frame 3's present runs in the middle of frame 4's work
    assert marks == {"1": 2, "2": 2, "3": 2, "4": 3, "5": 2, "6": 2}


def test_marks_for_another_queue_have_no_time(exe: Path) -> None:
    out = run(exe, "away", HOW="1")
    assert [x for x in out if "queue of their own" in x] == out[1:2], "said once"
    assert "(all 6.00; " in out[2] and "; op present scaling 1.00 (1.0)" in out[2]
    assert not [x for x in out if "without a time" in x], "nor a place in the ring"


@pytest.mark.parametrize("bits", ["10", "64"])
def test_timestamps_that_start_again(exe: Path, tmp_path: Path, bits: str) -> None:
    out = tmp_path / "gpu.tsv"
    (line,) = [x for x in run(exe, "frames", OUT=str(out), BITS=bits) if "by pass size" in x]   # 10: every second
    assert "; 640x360 15.00 (2.0 passes)" in line and "; uploads 6.00 (1.0)" in line
    host = [float(r.split("\t")[2]) for r in out.read_text(encoding="utf-8").splitlines() if r[0] == "F"]
    assert host[0] == 600 and {round(b - a, 3) for a, b in zip(host, host[1:], strict=False)} == {38.0}


def test_a_frames_time_is_by_the_clock_of_its_own_marks(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "drift", HOW="ab", OUT=str(out))
    rows = [r.split("\t") for r in out.read_text(encoding="utf-8").splitlines() if r[0] == "F"]
    # a frame every 38 ms from 100; the last ones before the hole are written after it, when the first ones after it come
    assert {int(r[1]): float(r[2]) for r in rows} == {
        n: 100 + 38 * (n - 1) + (500 if n <= 6 else 780) for n in (*range(1, 7), *range(35, 41))}  # fmt: skip


def test_an_end_that_does_not_let_the_device_go_keeps_the_file(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "killed", OUT=str(out))
    frames = [r.split("\t")[1] for r in out.read_text(encoding="utf-8").splitlines() if r[0] == "F"]
    assert frames == ["1", "2", "3", "4", "5"], "all but those a later mark may still belong to"


def test_a_pass_has_its_only_programs_name(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "programs", OUT=str(out))
    vs, fs = "a1" + "00" * 31, "f1" + "00" * 31
    rows = out.read_text(encoding="utf-8").splitlines()
    assert sorted(r.split("\t")[2] for r in rows if r.startswith("P")) == [
        "pass 64x64 layers 1 colour - depth -",
        f"pass 64x64 layers 1 colour - depth - vs {vs} fs {fs}",
    ]
    assert [m.split(",")[1:] for m in rows[-1].split("\t")[3:]] == [["6000000", "3"], ["6000000", "3"]]


def test_a_pass_with_draws_replayed_whole_has_no_program(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "reused", OUT=str(out))
    rows = out.read_text(encoding="utf-8").splitlines()
    assert [r.split("\t")[2] for r in rows if r.startswith("P")] == ["pass 64x64 layers 1 colour - depth -"]
    assert [m.split(",")[1:] for m in rows[-1].split("\t")[3:]] == [["2000000", "2"], ["2000000", "1"]]


def test_each_draw_up_to_the_next_one(exe: Path) -> None:
    out = run(exe, "programs", HOW="draw")
    assert "(all 12.00; " in out[1], "a draw's time is in its pass's already"
    pairs = [x.split() for x in out if x.startswith("vk: pair")]
    assert [(p[2], p[4], p[6][:2], p[7][:2]) for p in pairs] == [
        ("7.000", "4.0", "a1", "f1"), ("4.000", "1.0", "a2", "f2"), ("1.000", "1.0", "a1", "-")]  # fmt: skip


def test_a_full_ring_is_said(tmp_path: Path) -> None:
    out = run(build(tmp_path, slots=8), "full", HOW="1")
    assert "; op copy 13.00 (13.0)" in out[1]
    assert "4 with the ring full" in out[3]


def test_ab_times_the_b_blocks_only(exe: Path) -> None:
    assert "; op copy 2.00 (2.0)" in run(exe, "ab", HOW="ab")[1]


def test_the_file_has_every_mark_in_the_gpus_order(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "gpu.tsv"
    run(exe, "whole", OUT=str(out))
    rows = [r.split("\t") for r in out.read_text(encoding="utf-8").splitlines()]
    names = {r[1]: r[2] for r in rows if r[0] == "P"}
    (frame,) = [r for r in rows if r[0] == "F"]
    assert frame[1:3] == ["1", "600.000"], "the host's clock, 500 ms ahead of the GPU's 100"
    marks = [m.split(",") for m in frame[3:]]
    assert [names[m[0]] for m in marks] == [
        "uploads",
        "pass 640x360 layers 1 colour f37,f97 depth f126",
        "op depth clear 64x32",
        "pass 640x360 layers 1 colour f37,f97 depth f126",
        "compute c1020304" + "00" * 28,
        "op present scaling 640x360",
    ]
    ms = 1000000
    assert [[int(x) for x in m[1:]] for m in marks] == [
        [6 * ms], [5 * ms], [3 * ms], [10 * ms, 0, 0, 7 * ms], [4 * ms, 0, 2 * ms], [1 * ms]]  # fmt: skip
