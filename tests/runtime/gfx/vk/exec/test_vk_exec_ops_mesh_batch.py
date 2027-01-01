"""Runs of task/mesh draws with their compute passes together (MKW_MESH_BATCH, runtime/gfx/vk/exec/vk_exec_ops.c
vk_exec_mesh_batch), cut from the source with each step printing itself: every draw's task and mesh dispatch and the draw
itself see the state bound at that draw and its replay position, the steps are apart by one barrier each, the state after
the run is the one the draws one by one leave, and a run ends at the first op that is not a bind or fixed state.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_ops_mesh_batch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_ops.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ops.inc"
typedef struct { uint32_t op, size; } op_hdr;
static const op_hdr *nvn_op_next(const op_hdr *h) { return (const op_hdr *)((const uint8_t *)h + h->size); }
static const void *nvn_op_payload(const op_hdr *h) { return h + 1; }
typedef int prog_t, VkPipeState;
typedef struct { int task; } p_draw_mesh;
typedef struct {
    const prog_t *prog;
    int32_t prog_stages;
    int vbuf[1], ubo[1][1], ssbo[1][1], c24[1][1];
    uint64_t tex[1][1], samp[1][1], img[1][1];
    VkPipeState pipe;
    float point_size;
    uint32_t tex_serial, fs_tex_serial;
    int render_disabled;
} VkExec;
typedef struct { const void *tcs; int prog; } MeshCs;

static struct { uint64_t draws_seen; } vk_exec_frame;
static int knob = 1, vk_dump_armed;
static uint64_t pos = 10, bind_gen;
static prog_t progs[10];
static int skip_mode, block, rt_trace, secondary, timed;
#define RT_TRACE_DRAW 1
static int mesh_on(void) { return 1; }
static int vk_mesh_cs_on(void) { return 1; }
static int vk_exec_sec_wanted(void) { return secondary; }
static int vk_pt_draw_mode(void) { return timed; }
static int rt_knob(const char *n, const char *d) { (void)d; return !strcmp(n, "MESH_SKIP") ? skip_mode : knob; }
#define RT_KNOB_ON(m) ((m) == 2 ? block : (m))
#define rt_log(...) (void)0
#define rt_fatal(...) abort()
static int vk_st_planned(void) { return 0; }
static uint64_t vk_exec_op_pos(void) { return pos; }
static void vk_exec_op_pos_set(uint64_t p) { pos = p; }
static void cb_res(VkExec *ex) { (void)ex; }
static void dummies_init(void) {}
static void vk_exec_barrier(VkExec *ex) { (void)ex, printf("| "); }
static void dispatch_barrier(VkExec *ex) { vk_exec_barrier(ex); }
static int now(const VkExec *ex) { return (int)(ex->prog - progs); }
static int vk_exec_seg_bind(VkExec *ex, uint32_t op, const void *p) {
    if (op == OP_BIND_PROGRAM) ex->prog = progs + *(const int *)p;
    if (op == OP_BIND_TEX) ex->tex[0][0] = *(const uint64_t *)p, ex->tex_serial++;
    return 1;
}
static int mesh_cs_setup(VkExec *ex, const p_draw_mesh *d, MeshCs *m) { return *m = (MeshCs){d->task ? d : NULL, now(ex)}, now(ex) != 9; }
static void mesh_cs_mark(VkExec *ex, MeshCs *m) { (void)ex, (void)m; }
static void step(char s, const VkExec *ex, const MeshCs *m) {
    printf("%c%d@%d ", s, now(ex), (int)pos);
    if (now(ex) != m->prog) printf("(of %d) ", m->prog);
}
static void mesh_cs_task(VkExec *ex, const MeshCs *m) { step('T', ex, m); }
static void mesh_cs_compact(VkExec *ex, const MeshCs *m) { (void)ex, printf("C%d ", m->prog); }
static void mesh_cs_mesh(VkExec *ex, const MeshCs *m) { step('M', ex, m); }
static void mesh_cs_draw(VkExec *ex, const MeshCs *m) { step('D', ex, m); }
static int vk_exec_op(VkExec *ex, const op_hdr *h) { return pos++, vk_exec_seg_bind(ex, h->op, nvn_op_payload(h)), 0; }

#include "batch.inc"

static struct { op_hdr h; uint64_t v; } ops[32];
static int nops;
static void op(uint32_t o, uint64_t v) { ops[nops].h = (op_hdr){o, sizeof ops[0]}, ops[nops++].v = v; }

// argv: the ops as letters (m: a draw with a task stage, n: one without, 1-9: that program bound, t: a texture bound, s: the
// scissor, b: the game's barrier, e: the recording's end), the most ops to look at, MKW_MESH_BATCH, rendering disabled
int main(int argc, char **argv) {
    (void)argc;
    static VkExec ex;
    ex.prog = progs + 1, ex.tex[0][0] = 5;
    for (const char *c = argv[1]; *c; c++)
        *c == 'm' ? op(OP_DRAW_MESH, 1) : *c == 'n' ? op(OP_DRAW_MESH, 0) : *c == 't' ? op(OP_BIND_TEX, 7) : *c == 's' ? op(OP_SCISSOR, 0)
        : *c == 'b' ? op(OP_BARRIER, 0) : *c == 'e' ? op(OP_END, 0) : op(OP_BIND_PROGRAM, (uint64_t)(*c - '0'));
    knob = atoi(argv[3]), ex.render_disabled = atoi(argv[4]);
    if (argc > 5) {
        skip_mode = !strcmp(argv[5], "skip") ? 1 : !strncmp(argv[5], "ab", 2) ? 2 : 0;
        block = !strcmp(argv[5], "ab-B");
        rt_trace = !strcmp(argv[5], "trace");
        timed = !strcmp(argv[5], "draw");
        secondary = !strcmp(argv[5], "secondary");
    }
    const op_hdr *next = NULL;
    int n = vk_exec_mesh_run(&ex, &ops[0].h, strtoull(argv[2], NULL, 0), &next);
    int at = next ? (int)(((const uint8_t *)next - (const uint8_t *)ops) / (int)sizeof ops[0]) : 0;
    printf("= %d ops, next %d, program %d, texture %d, position %d, seen %d\n", n, at, now(&ex), (int)ex.tex[0][0], (int)pos,
           (int)vk_exec_frame.draws_seen);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = "#define MESH_BATCH 128\n" + "".join(
        srccut.function(SOURCE, name)
        for name in ("static int mesh_batch_op(", "static int mesh_skip(", "int vk_exec_mesh_batch(")
    )
    cut += srccut.function(ROOT / "runtime/gfx/vk/exec/vk_exec.c", "int vk_exec_mesh_run(")
    ops = srccut.between(ROOT / "runtime/gfx/nvn/api/nvn_obj.h", "    OP_END, OP_JUMP", "    OP_COUNT_")
    return srccut.build(
        tmp_path_factory.mktemp("batch"), HARNESS, {"batch.inc": cut, "ops.inc": f"enum {{\n{ops}}};\n"}
    )


def run(exe: Path, ops: str, left: str = "0xffffffffffffffff", knob: str = "1", off: str = "0") -> str:
    r = srccut.run(exe, ops, left, knob, off)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize("mode", ["skip", "ab-B", "trace", "draw", "secondary"])
def test_skip_timing_and_secondary_limits_keep_the_ordinary_walk(exe: Path, mode: str) -> None:
    result = srccut.run(exe, "m2me", "4", "1", "0", mode)
    assert result.returncode == 0
    assert result.stdout.strip() == "= 0 ops, next 0, program 1, texture 5, position 10, seen 0"


def test_mesh_skip_in_its_a_block_still_batches(exe: Path) -> None:
    result = srccut.run(exe, "m2me", "4", "1", "0", "ab-A")
    assert result.returncode == 0
    assert result.stdout.strip() == run(exe, "m2me")


def test_each_step_has_its_draws_state_and_position(exe: Path) -> None:
    assert run(exe, "m2smt3mbm") == (
        "| T1@11 T2@14 T3@17 | C1 C2 C3 | M1@11 M2@14 M3@17 | D1@11 D2@14 D3@17 "
        "= 7 ops, next 7, program 3, texture 7, position 17, seen 3"
    )


def test_draws_without_a_task_stage_need_no_compaction(exe: Path) -> None:
    assert (
        run(exe, "n2ne") == "| | M1@11 M2@13 | D1@11 D2@13 = 3 ops, next 3, program 2, texture 5, position 13, seen 2"
    )


def test_a_draw_that_cannot_be_made_is_left_out_of_every_step(exe: Path) -> None:
    assert run(exe, "m9m2me") == (
        "| T1@11 T2@15 | C1 C2 | M1@11 M2@15 | D1@11 D2@15 = 5 ops, next 5, program 2, texture 5, position 15, seen 3"
    )


def test_a_run_stays_inside_its_chunk(exe: Path) -> None:
    assert run(exe, "m2m3m", left="4").endswith("= 3 ops, next 3, program 2, texture 5, position 13, seen 2")


@pytest.mark.parametrize(("ops", "knob", "off"), [("m2bm", "1", "0"), ("m2m", "0", "0"), ("m2m", "1", "1")])
def test_nothing_is_touched_when_there_is_no_run(exe: Path, ops: str, knob: str, off: str) -> None:
    assert run(exe, ops, knob=knob, off=off) == "= 0 ops, next 0, program 1, texture 5, position 10, seen 0"
