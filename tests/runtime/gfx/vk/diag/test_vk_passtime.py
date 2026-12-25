"""How runtime/gfx/vk/diag/vk_passtime.c (MKW_PASS_TIMING) splits the GPU time outside passes, cut from the source with
a clock the test moves: the wait for the submission's next part, a part's start and what follows a pass count apart, by
the op being replayed, and the first line keeps their sum as "outside". An op that only sets state gets no marks (its
timestamps were a fifth of the GPU time they measured).

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_passtime.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_passtime.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex, VkCommandBuffer, VkQueryPool;
#define PLAT_MUTEX_INIT 0
typedef struct GfxShader GfxShader;
typedef struct { int device; } VkCtx;
enum { VK_SUCCESS = 0, VK_QUERY_RESULT_64_BIT = 1, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT = 1 };
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint64_t now = 1, stamp[65536];   // in ms: the period below makes a tick 1 ms
static void vkCmdResetQueryPool(int cb, int pool, uint32_t q, uint32_t n) { (void)cb, (void)pool, (void)q, (void)n; }
static void vkResetQueryPool(int dev, int pool, uint32_t q, uint32_t n) { (void)dev, (void)pool, (void)q, (void)n; }
static void vkCmdWriteTimestamp2(int cb, int stage, int pool, uint32_t q) { (void)cb, (void)stage, (void)pool, stamp[q] = now; }
static int vkGetQueryPoolResults(int dev, int pool, uint32_t q, int n, size_t size, void *out, size_t stride, int flags) {
    (void)dev, (void)pool, (void)n, (void)size, (void)stride, (void)flags;
    memcpy(out, &stamp[q], sizeof stamp[q]);
    return VK_SUCCESS;
}
static void vk_completion_add(uint64_t fence, void (*fn)(void *), void *arg) { (void)fence, fn(arg); }
#include "ops.inc"
static const char *nvn_op_name(uint32_t op) { return op == OP_BARRIER ? "BARRIER" : op == OP_COPY_B2T ? "COPY" : "?"; }
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f), vprintf(f, a), va_end(a);
    putchar('\n');
}
static void pt_pairs_log(uint64_t frame, uint64_t frames) { (void)frame, (void)frames; }

#include "state.inc"
#include "code.inc"

int main(void) {
    printf("%d%d%d%d\n", vk_pt_op(OP_BIND_UBO), vk_pt_op(OP_SCISSOR), vk_pt_op(OP_BARRIER), vk_pt_op(OP_COPY_B2T));
    pt_period = 1e6, pt_mask = ~0ull;
    vk_pt_submit_begin(0), now += 2;          // part start 2
    vk_pt_mark(0, 640u << 16 | 360), now += 10;   // a pass of 10
    vk_pt_op(OP_BARRIER), vk_pt_mark(0, 0), now += 5;      // ended by a barrier that takes 5
    vk_pt_part_end(0), now += 7;              // the GPU waits 7
    vk_pt_part_begin(0), now += 1;            // part start 1 more
    vk_pt_mark(0, 1u << 30 | OP_COPY_B2T), now += 4;    // a copy of 4
    vk_pt_op(OP_COPY_B2T), vk_pt_mark(0, 0), now += 3;  // 3 after it
    vk_pt_submit_end(0, 1);
    pt_log(600, 1);
    return 0;
}
"""


def test_the_time_outside_passes_is_split(tmp_path: Path) -> None:
    state = srccut.between(SOURCE, "#define PT_N", "int vk_pt_on(void)")
    code = "".join(
        srccut.function(SOURCE, head) + "\n"
        for head in (
            "int vk_pt_op(",
            "void vk_pt_mark(",
            "static void pt_add(",
            "static void pt_read(",
            "void vk_pt_submit_begin(",
            "void vk_pt_part_end(",
            "void vk_pt_part_begin(",
            "void vk_pt_submit_end(",
            "static int by_ns(",
            "static int pt_outside(",
            "static void pt_log(uint64_t frame, uint64_t frames) {",
        )
    )
    sub = "typedef struct { uint32_t first, n; } PtSub;\n#define rt_fatal(...) abort()\n"
    ops = srccut.between(ROOT / "runtime/gfx/nvn/api/nvn_obj.h", "    OP_END, OP_JUMP", "    OP_COUNT_")
    cuts = {"state.inc": state, "code.inc": sub + code, "ops.inc": f"enum {{\n{ops}}};\n"}
    exe = srccut.build(tmp_path, HARNESS, cuts)
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    marked, total, outside = r.stdout.splitlines()
    assert marked == "0011"
    assert (
        "(all 32.00; compute 0.00 in 0.0 dispatches); outside 18.00; 640x360 10.00 (1.0 passes); op COPY 4.00" in total
    )
    assert outside.endswith(
        ": idle until the next part 7.00 (1.0); after BARRIER 5.00 (1.0); part start 3.00 (2.0); after COPY 3.00 (1.0)"
    ) or outside.endswith(
        ": idle until the next part 7.00 (1.0); after BARRIER 5.00 (1.0); after COPY 3.00 (1.0); part start 3.00 (2.0)"
    )
