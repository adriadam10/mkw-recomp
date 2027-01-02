"""The walk that goes before the replay's chunks, made on another thread while the serial head is recorded
(MKW_REPLAY_PAR_SCAN, runtime/gfx/vk/exec/vk_exec_par.c), cut from the source with a submission of made-up ops.

It covers the whole submission where the one it replaces began at the head's end, so head_end must give the chunks the same
numbers either way: the draws in all, the queue switches still ahead, room for every uniform update and condition, at
least the same texture slots, and the same answer for a submission that has to stay serial. It waits for the scan alone: the
same thread lists the submission's writes next (MKW_EARLY_WALK), which the chunks do not need.

The thread itself is run too: the scan is there for the head while the list of writes is still being made, and the join of the
submission's end waits for both.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par_scan.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { OP_DRAW = 'd', OP_DRAW_IDX, OP_DRAW_IDX_IND, OP_DISPATCH, OP_DISPATCH_IND, OP_DRAW_MESH, OP_BIND_TEX = 't', OP_UPDATE_UB = 'u',
       OP_RENDER_COND = 'c', OP_QUEUE = 'q', OP_REPORT_COUNTER = 'r', OP_RESET_COUNTER = 'R', MAX_CHUNKS = 64, NVN_BIND_STAGES = 1 };
enum { NVN_COUNTER_TYPE_SAMPLES_PASSED = 1, WHY_REPORT = 0, WHY_RESET, WHY_QUEUE, WHYS, VK_SHADOW_BEGIN };
typedef struct { uint32_t op; } op_hdr;
typedef struct { const op_hdr *h; } Pos;
typedef struct { uint64_t h[32]; int n; } p_bind_handles;
typedef struct { int type; } p_report_counter, p_reset_counter;
typedef struct { uint64_t tex[1][128]; } VkExec;
typedef struct { Pos pos; int op0, upd0, cond0, dimg0; double pred0; VkExec *ex; } Chunk;
static VkExec at_head, chunk_ex;
static op_hdr ops[128];
static int nops;
static struct {
    Chunk ch[1];
    const uint64_t *handles;
    int n, plan_ops, nupd, ncond, dimg_over, depth_off, ndimg, head_now, head_at, precheck, pre_draws, qleft, qseen, scan_now, cupd, ccond;
    int upd_sz, *upd, *cond, shc;
    uint64_t fence, n_head, head_ndraws, head_ns, t_walk, prescan_ns, n_serial[WHYS];
    double cost_run;
} P = {.ch = {{.ex = &chunk_ex}}, .precheck = 1};
static struct { int all, nupd, ncond, nqueue; } EW;
static uint32_t noted[256];
static int nnoted, cost_draws, cost_from;
static void tid_reset(void) { nnoted = 0; }
static void tid_note(const uint64_t *h, int n) { for (int i = 0; i < n; i++) if (h[i]) noted[nnoted++] = (uint32_t)h[i]; }
static void precheck(void) {}
static int waited_scan, waited_all;
static void early_scan_join(void) { waited_scan++; }
static void early_walk_join(void) { waited_all++; }
static void chunk_fit(int draws) { (void)draws; }
static void cost_begin(int draws, int from) { cost_draws = draws, cost_from = from; }
static uint64_t kern_now_ns(void) { return 0; }
#define simtrace(...) ((void)0)
#define rt_fatal(...) abort()
#define vk_exec_shadow_walk(...) ((void)0)
static int settle_fast(Pos *p, const uint64_t *handles, int n) { (void)handles; (void)n; return p->h < ops + nops; }
static const op_hdr *nvn_op_next(const op_hdr *h) { return h + 1; }
static const void *nvn_op_payload(const op_hdr *h) {
    static p_bind_handles b;
    static p_report_counter c = {NVN_COUNTER_TYPE_SAMPLES_PASSED};
    b.n = 1, b.h[0] = (uint64_t)(h - ops) + 1;   /* each op's own slot */
    return h->op == OP_BIND_TEX ? (const void *)&b : (const void *)&c;
}
#include "scan.inc"
int main(int argc, char **argv) {   /* the ops, where the head ends, 1: scanned ahead */
    const char *s = argv[1];
    int end = atoi(argv[2]), draws = 0;
    P.scan_now = atoi(argv[3]);
    (void)argc;
    for (; s[nops]; nops++) ops[nops].op = (uint32_t)s[nops];
    const Pos first = {ops}, at = {ops + end};
    if (P.scan_now) tid_reset(), EW.all = prescan(&first, NULL, 0, &EW.nupd, &EW.ncond, &EW.nqueue);
    for (int i = 0; i < end; i++) {   /* the head */
        draws += s[i] == 'd', P.qseen += s[i] == 'q', P.nupd += s[i] == 'u', P.ncond += s[i] == 'c';
        if (s[i] == 't') at_head.tex[0][0] = (uint64_t)i + 1;
    }
    int r = head_end(&at, &at_head, draws), missing = 0;
    for (int i = end; i <= nops; i++)   /* every slot bound from there on, and the one bound there */
        if (i == nops ? at_head.tex[0][0] != 0 : s[i] == 't') {
            uint32_t want = i == nops ? (uint32_t)at_head.tex[0][0] : (uint32_t)i + 1;
            int k = 0;
            while (k < nnoted && noted[k] != want) k++;
            missing += k == nnoted;
        }
    if (!r) { printf("serial\n"); return 0; }
    int upd = 0, cond = 0;
    for (int i = 0; i < nops; i++) upd += s[i] == 'u', cond += s[i] == 'c';
    if (waited_all || waited_scan != P.scan_now) printf("waited for more than the scan\n");
    printf("draws %d from %d queues %d missing %d room %d\n", cost_draws, cost_from, P.qleft, missing, P.cupd >= upd && P.ccond >= cond);
}
"""


@pytest.fixture(scope="module")
def head_end(tmp_path_factory: pytest.TempPathFactory):
    cut = srccut.function(SOURCE, "static int prescan(const Pos *from, const uint64_t *handles, int n, int *nupd, int *ncond, int *nqueue) {")
    cut += srccut.function(SOURCE, "static int head_end(")
    exe = srccut.build(tmp_path_factory.mktemp("scan"), HARNESS, {"scan.inc": cut}, flags=("-std=gnu11", "-Wall"))
    return lambda ops, end, ahead: srccut.run(exe, ops, str(end), str(int(ahead))).stdout.strip()


WALK = r"""
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
#define plat_mutex_lock pthread_mutex_lock
#define plat_mutex_unlock pthread_mutex_unlock
#define plat_cond_wait pthread_cond_wait
#define plat_cond_broadcast pthread_cond_broadcast
#define rt_fatal(...) ((void)0)
typedef struct { int op; } op_hdr;
typedef struct { int i, j; const op_hdr *h; int k[1]; } Pos;
static const op_hdr one;
static const op_hdr *nvn_op_first(uint64_t h) { (void)h; return &one; }
static const op_hdr *nvn_op_next(const op_hdr *h) { return h + 1; }
static void vk_frame_thread(void) {}
static void vk_place_helper(void) {}
static int settle_fast(Pos *p, const uint64_t *handles, int n) { (void)handles; (void)n; return p->h == &one; }
static void *(*entry)(void *);
static void (*body)(void *);
static void *run(void *u) { body(u); return NULL; }
static int plat_thread_spawn(void (*fn)(void *), void *u, const char *name, size_t stack) {
    (void)name; (void)stack;
    pthread_t t;
    body = fn, entry = run;
    return !pthread_create(&t, NULL, entry, u);
}
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static int listed;
static void vk_exec_early_begin(uint64_t f) { (void)f; }
static void vk_exec_early_op(const op_hdr *h, uint64_t pos) { (void)h; (void)pos; pthread_mutex_lock(&gate); pthread_mutex_unlock(&gate); }
static void vk_exec_early_end(void) { __atomic_store_n(&listed, 1, __ATOMIC_RELEASE); }
typedef struct { uint64_t fence; } VkExec;
static void vk_exec_hoist_begin(const VkExec *ex) { (void)ex; }
static void vk_exec_hoist_op(const Pos *at, uint64_t pos) { (void)at; (void)pos; }
static void vk_exec_hoist_end(void) {}
#include "walk.inc"
static int prescan(const Pos *from, const uint64_t *handles, int n, int *nupd, int *ncond, int *nqueue) {
    (void)from; (void)handles; (void)n;
    return *nupd = 7, *ncond = 0, *nqueue = 0, 1;
}
int main(void) {
    uint64_t h[1] = {1};
    const VkExec ex = {1};
    for (int i = 0; i < 50; i++) {
        listed = 0;
        pthread_mutex_lock(&gate);   // the list of writes cannot end
        early_walk_start(&ex, h, 1, 1, 1);
        early_scan_join();
        printf("%d%d ", EW.nupd, __atomic_load_n(&listed, __ATOMIC_ACQUIRE));
        EW.nupd = 0;
        pthread_mutex_unlock(&gate);
        early_walk_join();
        printf("%d ", __atomic_load_n(&listed, __ATOMIC_ACQUIRE));
    }
    return 0;
}
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the harness stands on pthreads")
def test_the_head_waits_for_the_scan_alone(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    start = text.index("static struct {\n    PlatMutex m;\n    PlatCond cv;\n    const uint64_t *handles;")
    end = text.index("static void early_walk_join(void)")
    cut = text[start:end] + srccut.function(SOURCE, "static void early_walk_join(void)")
    exe = srccut.build(tmp_path, WALK, {"walk.inc": cut}, flags=("-std=gnu11", "-Wall", "-pthread"))
    assert srccut.run(exe).stdout.split() == ["70", "1"] * 50


@pytest.mark.parametrize(
    "ops,end,want",
    [
        ("tduqddtuddcqdu", 5, "draws 6 from 2 queues 1 missing 0 room 1"),
        ("qqtdtdd", 4, "draws 3 from 1 queues 0 missing 0 room 1"),
        ("tdddd", 0, "draws 4 from 0 queues 0 missing 0 room 1"),
        ("tddrdd", 2, "serial"),
        ("tdd" + "q" * 63 + "d", 2, "serial"),
    ],
)
def test_the_chunks_get_the_same_numbers(head_end, ops, end, want):
    assert head_end(ops, end, False) == want
    assert head_end(ops, end, True) == want
