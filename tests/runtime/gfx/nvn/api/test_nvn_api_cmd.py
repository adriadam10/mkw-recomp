"""The command-buffer recording of runtime/gfx/nvn/api/nvn_api_cmd.c, cut from the real source with the guest CPU's
arguments, the recording copies' index and the recording buffer's allocator scripted:

- #961: a recording made without control memory keys its copy where it began in the command memory, and adding that
  command memory again releases it; before, its copy had no key and stayed live (1-2 MiB a frame on 1.8.0). With
  control memory the key is the control memory, and a pool without storage keys nothing.
- the game's memory callback is asked for only where the hardware would: a recording that starts without command
  memory, or ends without control memory.
- the command memory the game sees used is what the hardware would take (BEGIN and END count nothing), bounded by
  what it gave.
- push constants: compute ones go to stage 5 whatever stage the game passes (photo mode pushes them with stage 0),
  graphics ones keep the stage's low 3 bits, and offset and size are clamped to the 256 bytes of bank c24.
- #749: a recording buffer the system cannot give ends with a message that says the system is out of memory.
- cmd_rec_raw: inline bump-pointer allocation, trailing 8-byte alignment pad zeroing, and slow-path buffer growth.
- def_offs side-list: recorded for submit-time ops, propagated and shifted through CallCommands inlining, and used by
  resolve_deferred for both empty and non-empty lists (skipping full-buffer scans when no diagnostic is active).
- MKW_SUBMIT_FIRST: the walk after the submission is queued sees every op, with the program serials as they were before
  it was queued (the game may change a program once the replay is done with it), and lets the copies go at its end.
- MKW_SUBMIT_INDEX: on random recordings, one called from another, that walk finds the same writes from the ops the
  recordings listed as from every op; a kind of op left out of the list is caught.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_api_cmd.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/api/nvn_api_cmd.c"
INTERNAL_H = ROOT / "runtime/gfx/nvn/api/nvn_cmd_internal.h"
API_H = ROOT / "runtime/gfx/nvn/api/nvn_api.h"
OBJ_H = ROOT / "runtime/gfx/nvn/api/nvn_obj.h"

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[8]; } Cpu;
static uint64_t arg_x(const Cpu *c, int i) { return c->x[i]; }
static void *arg_p(const Cpu *c, int i) { return (void *)(uintptr_t)c->x[i]; }
static void ret_x(Cpu *c, uint64_t v) { c->x[0] = v; }
typedef void *PFNNVNCOMMANDBUFFERMEMORYCALLBACKPROC;
typedef struct NVNdevice NVNdevice;
typedef struct { void *mem; } pool_t;
typedef struct { uint32_t magic; volatile uint32_t *val; } ev_t;
enum { NVN_COMMAND_BUFFER_MEMORY_EVENT_OUT_OF_COMMAND_MEMORY, NVN_COMMAND_BUFFER_MEMORY_EVENT_OUT_OF_CONTROL_MEMORY };
enum { NVN_COUNTER_TYPE_TIMESTAMP = 0, NVN_COUNTER_TYPE_SAMPLES_PASSED = 1 };
enum { RT_TRACE_GFX = 1 };
#define RT_TICK_NS 52
static uint32_t rt_trace;
#define FITS(T, H)
#define NVN_API(n) __attribute__((unused)) static void n(Cpu *c)
#define NVN_LOG(...) ((void)0)
#define RT_KNOB_ON(k) (k)

#include "obj_ops.inc"
#include "obj_push.inc"
#include "obj_bind.inc"
#include "obj_cmd.inc"
typedef struct { volatile uint32_t *val; uint32_t mode, value; } p_signal_event;
typedef p_signal_event p_wait_event;
typedef struct { uint64_t type, addr; } p_report_counter;
typedef struct { uint64_t type; } p_reset_counter;
typedef struct { uint64_t src, dst, size; } p_copy_b2b;
typedef struct { uint64_t dst, size; uint8_t data[]; } p_update_ub;
typedef struct { int32_t prim, itype; uint64_t ibuf, ind, count; int32_t max, stride; uint32_t snap[5]; int32_t snapped; } p_draw_idx_ind;
typedef struct { uint64_t serial; } prog_t;
typedef struct { const prog_t *prog; int32_t stages; } p_bind_program;
typedef struct { int32_t bits, pad; } p_barrier;
typedef struct { uint64_t addr, size; uint32_t value, pad; } p_clear_buf;
typedef struct { int32_t stage, index; uint64_t addr, size; } p_bind_buf;
typedef struct { int x, y, z, width, height, depth; } NVNcopyRegion;
typedef struct { uint64_t src; const void *tex; uint8_t view[16]; uint8_t has_view; NVNcopyRegion r; int32_t flags; } p_copy_b2t;
typedef struct { uint64_t addr, size; int kind; } NvnEarlyDst;
#define NVN_EARLY_MAX 8192
#define NVN_SUB_EVOPS 64

static cmd_t *cmd_of(const Cpu *c) { return arg_p(c, 0); }
static const op_hdr *nvn_op_next(const op_hdr *h) { return (const op_hdr *)(const void *)((const uint8_t *)h + h->size); }
static int nvn_gpu_only(uint64_t a) { (void)a; return 0; }
static uint64_t rt_ticks(void) { return 12345; }
static void nvn_guest_written(uint64_t addr, uint64_t size) { (void)addr, (void)size; }
static const char *report;
static const char *cfg_get(const char *k) { return !strcmp(k, "MKW_REPORT_AT_SUBMIT") ? report : NULL; }
static int fake_index;   // MKW_SUBMIT_INDEX, changed between walks
#define rt_knob(key, def) (strcmp(key, "SUBMIT_INDEX") ? atoi(def) : 2)
#undef RT_KNOB_ON
#define RT_KNOB_ON(mode) ((mode) == 2 ? fake_index : (mode))

// the runtime around it: a log, the fatal error, the census hooks
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) {
    __builtin_va_list ap;
    __builtin_va_start(ap, f);
    printf("fatal: ");
    vprintf(f, ap);
    printf("\n");
    __builtin_va_end(ap);
    exit(3);
}
static int seqwatch_probe(void) { return 0; }
static uint64_t plat_now_ns(void) { return 0; }
static int fake_rc_on, fake_subw_on, fake_rs_on;
static int subw_ops_seen;
static int nvn_rc_on(void) { return fake_rc_on; }
static void nvn_rc_begin(const void *cmd) { (void)cmd; }
static void nvn_rc_inline(const void *cmd, uint64_t handle) { (void)cmd, (void)handle; }
static void nvn_rc_end(const void *cmd, const uint8_t *copy) { (void)cmd, (void)copy; }
static void nvn_rf_call(uint64_t handle) { (void)handle; }
static int nvn_subw_on(void) { return fake_subw_on; }
static void model_op(uint32_t op, const uint8_t *p);
static int modelled;
static uint64_t model_prog;
static void nvn_subw_op(uint32_t op, const uint8_t *p) {
    subw_ops_seen++;
    if (modelled) model_op(op, p);
}
static void nvn_subw_program(int known, uint64_t serial) {
    if (modelled) model_prog = known ? serial : ~0ull;
    else if (known) printf("program %llu\n", (unsigned long long)serial);
    else printf("program unknown\n");
}
static int holds;
static void cmd_copies_unhold(void) { holds--; }
static int nvn_rs_on(void) { return fake_rs_on; }
static void nvn_rs_op(const uint8_t *p) { (void)p; }
static uint64_t nvn_submit_count(void) { return 1; }

// Scripted copy table so CallCommands / resolve_deferred can inspect real flattened copies + def_offs.
typedef struct {
    uint64_t bytes;
    uint32_t *def_offs;
    uint32_t def_n, def_valid;
} FakeCopyPrefix;
static int no_memory;
static uint8_t *cmd_seg_resize(uint8_t *seg, size_t used, size_t cap, size_t *got) {
    (void)used;
    if (no_memory) return NULL;
    *got = cap;
    return realloc(seg, cap);
}
static int cmd_copy_takes(size_t n) { (void)n; return 0; }
static uint8_t *cmd_copy_take(uint8_t *seg, size_t n, size_t checked) { (void)seg, (void)n, (void)checked; return NULL; }
static void cmd_check_own(const uint8_t *seg, size_t checked, size_t at) { (void)seg, (void)checked, (void)at; }
static uint8_t *cmd_copy_flatten(const uint8_t *p, size_t n, size_t checked) {
    (void)checked;
    FakeCopyPrefix *pf = calloc(1, sizeof *pf + n);
    pf->bytes = n;
    memcpy(pf + 1, p, n);
    return (uint8_t *)(pf + 1);
}
static void cmd_copy_set_def_offs(uint8_t *copy, const uint32_t *offs, uint32_t n) {
    FakeCopyPrefix *pf = (FakeCopyPrefix *)(void *)copy - 1;
    free(pf->def_offs);
    pf->def_offs = NULL;
    pf->def_n = 0;
    if (n) {
        pf->def_offs = malloc((size_t)n * sizeof *pf->def_offs);
        memcpy(pf->def_offs, offs, (size_t)n * sizeof *pf->def_offs);
        pf->def_n = n;
    }
    pf->def_valid = 1;
}
static int cmd_copy_def_list(uint64_t handle, const uint32_t **offs, uint32_t *n) {
    const FakeCopyPrefix *pf = (const FakeCopyPrefix *)(uintptr_t)handle - 1;
    if (!pf->def_valid) return 0;
    *offs = pf->def_offs;
    *n = pf->def_n;
    return 1;
}
static uint64_t cmd_copy_touch(uint64_t handle, uint64_t now, const char *what) {
    (void)now, (void)what;
    return ((const FakeCopyPrefix *)(uintptr_t)handle - 1)->bytes;
}
static uintptr_t base;   // addresses printed relative to it
static int quiet_copies;
static void cmd_copy_add(int by_command, uintptr_t lo, uintptr_t hi, uint8_t *copy) {
    (void)copy;
    if (quiet_copies) return;
    if (hi <= lo) printf("add none\n");
    else printf("add %s %#lx %#lx\n", by_command ? "cmd" : "ctl", (unsigned long)(lo - base), (unsigned long)(hi - base));
}
static void cmd_copies_release(int by_command, uintptr_t lo, uintptr_t hi) {
    if (quiet_copies) return;
    printf("release %s %#lx %#lx\n", by_command ? "cmd" : "ctl", (unsigned long)(lo - base), (unsigned long)(hi - base));
}
static void memory_event(Cpu *c, cmd_t *o, int event, uint64_t min) {
    (void)c, (void)o;
    if (quiet_copies) return;
    printf("callback %s %llu\n", event == NVN_COMMAND_BUFFER_MEMORY_EVENT_OUT_OF_COMMAND_MEMORY ? "command" : "control",
           (unsigned long long)min);
}

#include "obj_draw.inc"
#include "internal.inc"
#include "reserve.inc"
#include "rec.inc"
#include "memory.inc"
#include "inline.inc"
#include "push.inc"
#include "submit.inc"

static cmd_t cmd;
static Cpu cpu(uint64_t a1, uint64_t a2, uint64_t a3, uint64_t a4) {
    Cpu c = {{(uintptr_t)&cmd, a1, a2, a3, a4}};
    return c;
}
static uint8_t storage[0x10000];
static pool_t pool = {storage}, bare = {NULL};

static void add_command(const pool_t *p, uint64_t off, uint64_t size) {
    Cpu c = cpu((uintptr_t)p, off, size, 0);
    nvnCommandBufferAddCommandMemory(&c);
}
static void add_control(uint64_t off, uint64_t size) {
    Cpu c = cpu((uintptr_t)storage + off, size, 0, 0);
    nvnCommandBufferAddControlMemory(&c);
}
static uint64_t record(int pushes) {   // one recording of n 16-byte graphics pushes
    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    uint8_t data[16] = {0};
    for (int i = 0; i < pushes; i++) {
        Cpu p = cpu(0, 0, 16, (uintptr_t)data);
        nvnCommandBufferPushGraphicsConstants(&p);
    }
    c = cpu(0, 0, 0, 0);
    nvnCommandBufferEndRecording(&c);
    return c.x[0];
}
static uint64_t used(void) {
    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferGetCommandMemoryUsed(&c);
    return c.x[0];
}
static void push(int compute, uint64_t stage, uint64_t off, uint64_t size) {
    static uint8_t data[512];
    for (int i = 0; i < 512; i++) data[i] = (uint8_t)i;
    uint8_t *at = cmd.cur;
    Cpu c = cpu(stage, off, size, (uintptr_t)data);
    if (compute) nvnCommandBufferPushComputeConstants(&c);
    else nvnCommandBufferPushGraphicsConstants(&c);
    if (cmd.cur == at) { printf("none\n"); return; }
    const op_hdr *h = (const op_hdr *)(const void *)at;
    const p_push_const *r = (const p_push_const *)(const void *)(h + 1);
    printf("op %d stage %d offset %d size %d first %d\n", h->op == OP_PUSH_CONST, r->stage, r->offset, r->size,
           r->size ? r->data[0] : -1);
}

static void test_rec_raw_case(void) {
    quiet_copies = 1;
    add_command(&pool, 0, 0x10000);
    add_control(0x4000, 0x400);
    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    // Fill remaining buffer with 0xAA so we can verify cmd_rec_raw zeroes only the trailing alignment pad, not payload.
    memset(cmd.cur, 0xaa, (size_t)(cmd.end - cmd.cur));
    uint8_t *p = cmd_rec_raw(&cmd, OP_BARRIER, 11);   // 8 + 11 = 19 -> aligned to 24 (5 bytes trailing pad)
    int payload_untouched = (p[0] == 0xaa && p[10] == 0xaa);
    int pad_zeroed = (p[11] == 0 && p[12] == 0 && p[13] == 0 && p[14] == 0 && p[15] == 0);
    op_hdr h;
    memcpy(&h, p - 8, sizeof h);
    // Force slow-path growth beyond 64 KiB
    uint8_t *big = cmd_rec_raw(&cmd, OP_UPDATE_UB, 70000);
    int grew = (big != NULL && (size_t)(cmd.end - cmd.seg) >= 70000 + CMD_OP_RESERVE);
    printf("raw op %u sz %u untouched %d pad0 %d grew %d\n", h.op, h.size, payload_untouched, pad_zeroed, grew);
}

static void test_def_offs_and_resolve_case(void) {
    quiet_copies = 1;
    add_command(&pool, 0, 0x10000);
    add_control(0x4000, 0x1000);

    // 1. Empty deferred list: recording with only non-deferred ops -> def_valid=1, def_n=0, resolve_deferred O(1).
    uint64_t h_empty = record(3);
    const uint32_t *offs = NULL;
    uint32_t n = 99;
    int v_empty = cmd_copy_def_list(h_empty, &offs, &n);
    // Corrupt an interior op header: fast path with def_n==0 must NOT even scan it!
    ((op_hdr *)(uintptr_t)(h_empty + 8))->op = OP_COUNT_;
    int nd_empty = resolve_deferred((const uint8_t *)(uintptr_t)h_empty, 0);
    printf("empty valid %d n %u nd %d\n", v_empty, n, nd_empty);

    // 2. Child recording with a deferred bind, a counter report, a signal event, and an indirect draw snap.
    static uint64_t handles_src[2] = {0x1111, 0x2222};
    static uint32_t ind_args[5] = {10, 2, 3, 4, 5};
    static volatile uint32_t ev_mem = 0;
    static uint64_t cnt_mem[2] = {99, 99};
    ev_t ev = {0, &ev_mem};

    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    // Add a non-deferred push first so offsets are > 8
    uint8_t pdata[16] = {0};
    Cpu pc = cpu(0, 0, 16, (uintptr_t)pdata);
    nvnCommandBufferPushGraphicsConstants(&pc);

    p_bind_handles *bh = RECN_RAW(&cmd, OP_BIND_TEX, p_bind_handles, h, 2);
    bh->stage = 4; bh->first = 0; bh->n = 2; bh->pad_ = 0;
    bh->src = (uint64_t)(uintptr_t)handles_src;
    bh->h[0] = 0xaaaa; bh->h[1] = 0xbbbb;
    cmd_def_note(&cmd, bh);

    p_draw_idx_ind *di = REC(&cmd, OP_DRAW_IDX_IND, p_draw_idx_ind);
    di->prim = 4; di->itype = 1; di->ind = (uint64_t)(uintptr_t)ind_args;
    cmd_def_note(&cmd, di);

    Cpu sc = cpu((uintptr_t)&ev, 0, 0, 0);
    sc.x[5] = 7;
    nvnCommandBufferSignalEvent(&sc);

    Cpu rc_cpu = cpu(NVN_COUNTER_TYPE_TIMESTAMP, (uintptr_t)cnt_mem, 0, 0);
    nvnCommandBufferReportCounter(&rc_cpu);

    c = cpu(0, 0, 0, 0);
    nvnCommandBufferEndRecording(&c);
    uint64_t h_child = c.x[0];
    int v_child = cmd_copy_def_list(h_child, &offs, &n);
    printf("child valid %d n %u\n", v_child, n);

    // 3. Parent recording that adds a push, then CallCommands(h_child) twice!
    c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    pc = cpu(0, 0, 16, (uintptr_t)pdata);
    nvnCommandBufferPushGraphicsConstants(&pc);
    uint64_t call_list[2] = {h_child, h_child};
    Cpu cc = cpu(2, (uintptr_t)call_list, 0, 0);
    nvnCommandBufferCallCommands(&cc);
    c = cpu(0, 0, 0, 0);
    nvnCommandBufferEndRecording(&c);
    uint64_t h_parent = c.x[0];

    int v_parent = cmd_copy_def_list(h_parent, &offs, &n);
    // Update source arrays before submit to prove resolve_deferred reads the submit-time values!
    handles_src[0] = 0xdead; handles_src[1] = 0xbeef;
    ind_args[0] = 42;
    nvn_sub_sp_reports = nvn_sub_reports = nvn_sub_events = nvn_sub_waits = 0;
    nvn_sub_nevop = 0;
    int nd_parent = resolve_deferred((const uint8_t *)(uintptr_t)h_parent, 0);

    // Inspect the second inlined copy's bind_handles & draw_idx_ind via offs[4] and offs[5]
    const p_bind_handles *bh2 = (const p_bind_handles *)(const void *)((const uint8_t *)(uintptr_t)h_parent + (offs[4] & ~DEF_WHO) + 8);
    const p_draw_idx_ind *di2 = (const p_draw_idx_ind *)(const void *)((const uint8_t *)(uintptr_t)h_parent + (offs[5] & ~DEF_WHO) + 8);
    printf("parent valid %d n %u nd %d rep %u ev %u evop %d bh2 %llx %llx snap %d %u cnt %llu\n",
           v_parent, n, nd_parent, nvn_sub_reports, nvn_sub_events, nvn_sub_nevop,
           (unsigned long long)bh2->h[0], (unsigned long long)bh2->h[1],
           di2->snapped, di2->snap[0], (unsigned long long)cnt_mem[1]);

    // 4. Full-walk fallback when a diagnostic (subw) is enabled: visits all ops including non-deferred pushes.
    fake_subw_on = 1;
    subw_ops_seen = 0;
    nvn_sub_sp_reports = nvn_sub_reports = nvn_sub_events = nvn_sub_waits = 0;
    nvn_sub_nevop = 0;
    int nd_walk = resolve_deferred((const uint8_t *)(uintptr_t)h_parent, 0);
    printf("walk nd %d subw_ops %d ev %u rep %u\n", nd_walk, subw_ops_seen, nvn_sub_events, nvn_sub_reports);
}

static void test_submit_first_case(void) {
    quiet_copies = 1;
    add_command(&pool, 0, 0x10000);
    add_control(0x4000, 0x1000);
    static prog_t a = {7}, b = {8};
    const prog_t *binds[3] = {&a, &b, NULL};
    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    for (int i = 0; i < 3; i++) {
        p_bind_program *r = REC(&cmd, OP_BIND_PROGRAM, p_bind_program);
        r->prog = binds[i];
        cmd_def_note(&cmd, r);
        push(0, 0, 0, 16);
    }
    nvnCommandBufferEndRecording(&c);
    uint64_t h = c.x[0];

    printf("off %d\n", walk_late_ok(&h, 1));   // nothing watches: the submit has no walk to put off
    fake_subw_on = 1;
    fake_rs_on = 1;
    printf("census %d\n", walk_late_ok(&h, 1));
    fake_rs_on = 0;
    subw_ops_seen = 0, holds = 1, late_n = 0;
    walk_late = walk_late_ok(&h, 1);
    resolve_deferred((const uint8_t *)(uintptr_t)h, 0);
    printf("late %d before %d\n", walk_late, subw_ops_seen);
    a.serial = b.serial = 99;   // queued, replayed, and the game gave the programs other shaders
    nvn_submit_walk_late(&h, 1);
    printf("after %d holds %d\n", subw_ops_seen, holds);
    nvn_submit_walk_late(&h, 1);   // nothing left to walk
    printf("again %d holds %d\n", subw_ops_seen, holds);
    walk_late = 1, late_n = 0, holds = 1;   // a bind the list lacks
    nvn_submit_walk_late(&h, 1);
}

// MKW_SUBMIT_INDEX against the walk over every op: what nvn_subw.c would take from either (its rules: a draw's and a
// dispatch's writes follow from the program, the storage buffers and compute's uniform buffers in force), as a set.
#define BUFS 3
static uint64_t m_ssbo[8][BUFS], m_ubo[BUFS], m_set[1 << 16];
static int m_n;
static void m_add(uint64_t v) {
    for (int i = 0; i < m_n; i++)
        if (m_set[i] == v) return;
    m_set[m_n++] = v;
}
static uint64_t m_mix(uint64_t h, uint64_t v) { return (h ^ v) * 0x9E3779B97F4A7C15ull ^ (h >> 29); }
static void model_op(uint32_t op, const uint8_t *p) {
    const p_bind_buf *b = (const p_bind_buf *)(const void *)p;
    uint64_t h = m_mix(op, model_prog);
    switch (op) {
    case OP_BIND_SSBO: m_ssbo[b->stage][b->index] = b->addr; break;
    case OP_BIND_UBO: if (b->stage == NVN_SUBW_CS) m_ubo[b->index] = b->addr; break;
    case OP_DRAW: case OP_DRAW_IDX: case OP_DRAW_MESH:
        h = m_mix(1, model_prog);
        for (int i = 0; i < 8 * BUFS; i++) if (i / BUFS != NVN_SUBW_CS) h = m_mix(h, m_ssbo[i / BUFS][i % BUFS]);
        m_add(h);
        break;
    case OP_DISPATCH:
        for (int i = 0; i < BUFS; i++) h = m_mix(m_mix(h, m_ssbo[NVN_SUBW_CS][i]), m_ubo[i]);
        m_add(h);
        break;
    case OP_UPDATE_UB: case OP_CLEAR_BUF: case OP_COPY_B2B: m_add(m_mix(op, *(const uint64_t *)(const void *)p)); break;
    default: break;
    }
}
static prog_t m_progs[4] = {{11}, {12}, {13}, {14}};
static uint64_t random_recording(uint64_t inner) {
    Cpu c = cpu(0, 0, 0, 0);
    nvnCommandBufferBeginRecording(&c);
    for (int i = 0, n = 20 + rand() % 200; i < n; i++) {
        int what = rand() % 100;
        uint64_t v = (uint64_t)(rand() % 9 + 1) << 12;
        if (what < 40) *REC_RAW(&cmd, OP_DRAW, p_draw) = (p_draw){0, i, 3, 0, 1};
        else if (what < 45) *REC_RAW(&cmd, OP_DRAW_MESH, p_draw_mesh) = (p_draw_mesh){0, 1};
        else if (what < 55) *REC(&cmd, OP_DISPATCH, p_dispatch) = (p_dispatch){1, 1, 1, 0};
        else if (what < 63) {
            p_bind_program *r = REC(&cmd, OP_BIND_PROGRAM, p_bind_program);
            r->prog = &m_progs[rand() % 4];
            cmd_def_note(&cmd, r);
        } else if (what < 85) {
            uint32_t op = what < 70 ? OP_BIND_SSBO : OP_BIND_UBO;
            p_bind_buf *r = REC_RAW(&cmd, op, p_bind_buf);
            *r = (p_bind_buf){rand() % 6, rand() % BUFS, v, 64};
            if (op == OP_BIND_UBO && !getenv("MISS_UBO")) cmd_walk_ubo(&cmd, r);
        } else if (what < 90) {
            uint8_t *r = cmd_rec_raw(&cmd, OP_UPDATE_UB, 40);
            memset(r, 0, 40), memcpy(r, &v, 8);
        } else if (what < 98) push(0, 0, 0, 16);
        else if (inner) inline_recording(&cmd, inner, "test");
    }
    nvnCommandBufferEndRecording(&c);
    return c.x[0];
}
// The ranges watched in this walk, each once, in order of address: what a watch makes of the list
static int by_range(const void *x, const void *y) { return memcmp(x, y, sizeof(NvnEarlyDst)); }
static int watched_set(NvnEarlyDst *d) {
    int n = 0;
    memcpy(d, nvn_sub_dst, sizeof *d * (size_t)nvn_sub_ndst);
    qsort(d, (size_t)nvn_sub_ndst, sizeof *d, by_range);
    for (int i = 0; i < nvn_sub_ndst; i++)
        if (!n || memcmp(&d[n - 1], &d[i], sizeof *d)) d[n++] = d[i];
    return n;
}
static void test_submit_index_case(void) {
    static NvnEarlyDst dst[2][NVN_EARLY_MAX];
    long ranges[2] = {0};
    quiet_copies = 1, fake_subw_on = modelled = 1;
    add_command(&pool, 0, 0x10000);
    add_control(0x4000, 0x4000);
    static uint64_t whole[1 << 16];
    long all = 0, listed = 0;
    for (unsigned seed = 1; seed <= 300; seed++) {
        srand(seed);
        uint64_t h[3] = {random_recording(0)};
        h[1] = random_recording(h[0]), h[2] = random_recording(h[1]);
        int nwhole = 0, ndst[2];
        for (fake_index = 0; fake_index < 2; fake_index++) {
            memset(m_ssbo, 0, sizeof m_ssbo), memset(m_ubo, 0, sizeof m_ubo), m_n = 0, model_prog = 0;
            late_n = 0, walk_late = 1, subw_ops_seen = 0, nvn_sub_ndst = 0, early_watch = 1, seen_sub++;
            memset(nvn_sub_dst, 0, sizeof nvn_sub_dst);   // (compared whole, padding too)
            for (int i = 0; i < 3; i++) resolve_deferred((const uint8_t *)(uintptr_t)h[i], 0);
            nvn_submit_walk_late(h, 3);
            *(fake_index ? &listed : &all) += subw_ops_seen;
            ndst[fake_index] = watched_set(dst[fake_index]), ranges[fake_index] += nvn_sub_ndst;
            if (!fake_index) memcpy(whole, m_set, sizeof *whole * (size_t)m_n), nwhole = m_n;
        }
        int same = nwhole == m_n;
        for (int i = 0; same && i < nwhole; i++) same = whole[i] == m_set[i];
        if (!same) { printf("\nseed %u: %d writes listed, %d in all\n", seed, m_n, nwhole); return; }
        if (ndst[0] != ndst[1] || memcmp(dst[0], dst[1], sizeof **dst * (size_t)ndst[0])) {
            printf("\nseed %u: %d ranges watched, %d in all\n", seed, ndst[1], ndst[0]);
            return;
        }
    }
    printf("\nsame ranges, fewer times %d", ranges[1] < ranges[0]);
    printf("\nsame writes, fewer ops %d\n", listed * 4 < all * 3);
}

int main(int argc, char **argv) {
    (void)argc;
    base = (uintptr_t)storage;
    const char *s = argv[1];
    if (!strcmp(s, "report")) {
        report = argv[2];
        printf("%d ", nvn_report_at_submit());
        report = "0";   // a later fence sees the same policy
        printf("%d", nvn_report_at_submit());
        return 0;
    }
    if (!strcmp(s, "no-control")) {   // the 1.8.0 buffer: command memory only, recorded every frame
        add_command(&pool, 0x200, 0x1000);
        record(1);
        record(2);
        add_command(&pool, 0x200, 0x1000);
    }
    if (!strcmp(s, "control")) {
        add_command(&pool, 0x200, 0x1000);
        add_control(0x4000, 0x400);
        record(1);
        record(1);
        add_control(0x4000, 0x400);
    }
    if (!strcmp(s, "bare-pool")) {
        add_command(&bare, 0x200, 0x1000);
        record(1);
    }
    if (!strcmp(s, "callbacks")) {    // no memory at all: both callbacks with the minimum sizes
        record(0);
        add_command(&pool, 0, 0x1000);
        add_control(0x4000, 0x400);
        record(0);
    }
    if (!strcmp(s, "used")) {
        add_command(&pool, 0, 0x30);
        add_control(0x4000, 0x400);
        printf("used %llu\n", (unsigned long long)used());
        record(0);
        printf("used %llu\n", (unsigned long long)used());
        record(1);
        printf("used %llu\n", (unsigned long long)used());
        record(1);
        printf("used %llu\n", (unsigned long long)used());
    }
    if (!strcmp(s, "push")) {
        add_command(&pool, 0, 0x1000);
        Cpu c = cpu(0, 0, 0, 0);
        nvnCommandBufferBeginRecording(&c);
        push(1, 0, 0, 32);     // photo mode: compute with stage 0
        push(0, 9, 16, 16);    // a graphics stage past 7: its low bits
        push(0, 0, 240, 64);   // past the bank's end: clamped to 16
        push(0, 0, 256, 16);   // at its end: nothing
    }
    if (!strcmp(s, "oom")) {
        add_command(&pool, 0, 0x1000);
        no_memory = 1;
        record(0);
    }
    if (!strcmp(s, "rec-raw")) test_rec_raw_case();
    if (!strcmp(s, "def-offs")) test_def_offs_and_resolve_case();
    if (!strcmp(s, "submit-first")) test_submit_first_case();
    if (!strcmp(s, "submit-index")) test_submit_index_case();
    return 0;
}
"""


@pytest.mark.parametrize(("mode", "value"), [("0", 0), ("1", 1), ("2", 2), ("ab", 1), ("ba", 1), ("ab2", 1), ("ab3", 1), ("2x", 1)])
def test_reports_use_the_same_fixed_mode_at_submit_and_completion(exe: Path, mode: str, value: int) -> None:
    r = srccut.run(exe, "report", mode)
    assert (r.returncode, r.stdout.strip()) == (0, f"{value} {value}")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "obj_ops.inc": srccut.between(OBJ_H, "typedef struct { uint32_t op, size; } op_hdr;", "// Payload"),
        "obj_push.inc": srccut.between(OBJ_H, "enum { NVN_C24_BYTES", "// src: NVN 55 *Deferred binds"),
        "obj_bind.inc": srccut.between(OBJ_H, "// src: NVN 55 *Deferred binds", "typedef struct { int32_t face"),
        "obj_cmd.inc": srccut.between(OBJ_H, "// Command records live in host memory", "FITS(cmd_t"),
        "obj_draw.inc": srccut.between(OBJ_H, "typedef struct { int32_t prim, first, count, base_instance", "typedef struct { int32_t prim, itype")
        + srccut.between(OBJ_H, "typedef struct { int32_t x, y, z; uint64_t caller; } p_dispatch;", "\n"),
        "internal.inc": srccut.between(API_H, "#define NVN_SUBW_CS", "\n")
        + "\n"
        + srccut.between(INTERNAL_H, "#define CMD_OP_RESERVE", "static inline cmd_t *cmd_of")
        + srccut.between(INTERNAL_H, "void cmd_reserve_slow(", "// nvn_rec_census.c"),
        "reserve.inc": srccut.between(SOURCE, "#define MIN_COMMAND_SIZE", "// ---------- memory callbacks")
        + srccut.between(SOURCE, "void cmd_reserve_slow(", "// A zeroed payload"),
        "rec.inc": srccut.function(SOURCE, "void *cmd_rec("),
        "memory.inc": srccut.between(
            SOURCE, "NVN_API(nvnCommandBufferAddCommandMemory)", "// NVNboolean nvnCommandBufferIsRecording"
        ),
        "inline.inc": srccut.between(SOURCE, "static void inline_recording(", "// void nvnCommandBufferCopyBufferToBuffer"),
        "push.inc": srccut.between(SOURCE, "#define PUSH_STAGE_CS", "// ---------- submit"),
        "submit.inc": srccut.between(SOURCE, "static uint64_t def_reads", "void nvn_submit_prepare(")
        + srccut.between(SOURCE, "// MKW_SUBMIT_FIRST (default 1", "// Asynchronous replay: copies"),
    }
    return srccut.build(tmp_path_factory.mktemp("nvn_api_cmd"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, case: str) -> list[str]:
    r = srccut.run(exe, case)
    return r.stdout.splitlines() + ([f"exit {r.returncode}"] if r.returncode else [])


def test_without_control_memory_the_copy_is_keyed_by_its_command_memory(exe: Path) -> None:
    # #961: each copy keyed where its recording began (the second after the first's 40-byte push record), both
    # released when the game adds that command memory again
    assert out(exe, "no-control") == [
        "release cmd 0x200 0x1200",
        "callback control 256",
        "add cmd 0x200 0x201",
        "callback control 256",
        "add cmd 0x228 0x229",
        "release cmd 0x200 0x1200",
    ]


def test_with_control_memory_the_copy_is_keyed_by_it(exe: Path) -> None:
    # each recording reported as 64 bytes of control memory; adding it again releases them
    assert out(exe, "control") == [
        "release cmd 0x200 0x1200",
        "release ctl 0x4000 0x4400",
        "add ctl 0x4000 0x4001",
        "add ctl 0x4040 0x4041",
        "release ctl 0x4000 0x4400",
    ]


def test_a_pool_without_storage_keys_nothing(exe: Path) -> None:
    assert out(exe, "bare-pool") == ["callback control 256", "add none"]


def test_the_memory_callbacks_where_the_hardware_asks(exe: Path) -> None:
    assert out(exe, "callbacks") == [
        "callback command 512",
        "callback control 256",
        "add none",
        "release cmd 0 0x1000",
        "release ctl 0x4000 0x4400",
        "add ctl 0x4000 0x4001",
    ]


def test_command_memory_used_counts_no_begin_or_end_and_stays_in_what_was_given(exe: Path) -> None:
    # a 16-byte push is a 40-byte record (header, its four fields, the data); the game gave 0x30
    used = [line for line in out(exe, "used") if line.startswith("used")]
    assert used == ["used 0", "used 0", "used 40", "used 48"]


def test_push_constants_stage_and_clamp(exe: Path) -> None:
    assert out(exe, "push")[1:] == [
        "op 1 stage 5 offset 0 size 32 first 0",
        "op 1 stage 1 offset 16 size 16 first 0",
        "op 1 stage 0 offset 240 size 16 first 0",
        "none",
    ]


def test_a_buffer_the_system_cannot_give_says_out_of_memory(exe: Path) -> None:
    lines = out(exe, "oom")
    assert lines[-1] == "exit 3"
    assert "the system is out of memory" in lines[-2]  # #749, #773


def test_cmd_rec_raw_zeroes_trailing_pad_and_grows(exe: Path) -> None:
    assert out(exe, "rec-raw") == ["raw op 28 sz 24 untouched 1 pad0 1 grew 1"]


def test_def_offs_propagation_and_resolve_deferred_fast_path(exe: Path) -> None:
    assert out(exe, "def-offs") == [
        "empty valid 1 n 0 nd 0",
        "child valid 1 n 4",
        "parent valid 1 n 8 nd 4 rep 2 ev 2 evop 2 bh2 dead beef snap 1 42 cnt 12345",
        "walk nd 4 subw_ops 12 ev 2 rep 2",
    ]


def test_the_walk_after_the_queueing_uses_the_serials_from_before_it(exe: Path) -> None:
    lines = [line for line in out(exe, "submit-first") if not line.startswith("op ")]  # (the pushes' own lines)
    assert lines == [
        "off 0",
        "census 0",
        "late 1 before 0",
        "program 7",
        "program 8",
        "program 0",
        "after 4 holds 0",  # OP_BEGIN and the three pushes
        "again 4 holds 0",
        *["program unknown"] * 3,
    ]


def test_the_listed_ops_give_the_writes_of_the_whole_walk(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert out(exe, "submit-index")[-2:] == ["same ranges, fewer times 1", "same writes, fewer ops 1"]
    monkeypatch.setenv("MISS_UBO", "1")
    assert "writes listed" in out(exe, "submit-index")[-1]


def test_every_deferred_op_recorder_calls_cmd_def_note() -> None:
    """Every recorder of a deferred op kind in runtime/gfx/nvn/api/ must call cmd_def_note so the side list is complete."""
    import re

    deferred = {
        "OP_REPORT_COUNTER",
        "OP_SIGNAL_EVENT",
        "OP_WAIT_EVENT",
        "OP_DRAW_IDX_IND",
        "OP_BIND_TEX",
        "OP_BIND_IMG",
        "OP_BIND_SAMP",
        "OP_BIND_PROGRAM",
    }
    api_dir = ROOT / "runtime/gfx/nvn/api"
    pat = re.compile(r"\bREC(?:N)?(?:_RAW)?\([^,]+,\s*(OP_[A-Z0-9_]+)\b")
    missing = []
    seen = set()
    for cfile in sorted(api_dir.glob("*.c")):
        lines = cfile.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines):
            for m in pat.finditer(line):
                op = m.group(1)
                if op not in deferred:
                    continue
                seen.add(op)
                window = "\n".join(lines[idx : idx + 8])
                if "cmd_def_note(" not in window:
                    missing.append(f"{cfile.name}:{idx + 1} ({op})")
    # OP_BIND_TEX / OP_BIND_IMG / OP_BIND_SAMP are recorded via rec_bind_handles(o, op, ...)
    state_text = (api_dir / "nvn_api_state.c").read_text(encoding="utf-8")
    assert "cmd_def_note(" in srccut.function(api_dir / "nvn_api_state.c", "static void bind_handles(")
    for op in ("OP_BIND_TEX", "OP_BIND_IMG", "OP_BIND_SAMP"):
        if op in state_text:
            seen.add(op)
    assert not missing, f"deferred op recorder(s) missing cmd_def_note: {missing}"
    assert seen == deferred, f"unrecorded deferred op(s): {deferred - seen}"
