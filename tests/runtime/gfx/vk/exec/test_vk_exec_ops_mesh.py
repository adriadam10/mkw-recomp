"""The breadcrumbs of a task/mesh draw run as compute (runtime/gfx/vk/exec/vk_exec_ops.c), cut from the source: the draw's
dispatches lie between one start and end mark, and with MKW_GPU_CRUMBS_DRAW each has its own, naming its program.

Why: six device-lost reports of Intel Gen9 GPUs (#1278, #1193, #1002, #635, two in #1254) ended in a run of passes
drawn from these dispatches, and the dispatches had no mark: the report could not tell whether one of them hung.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_ops_mesh.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_ops.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stddef.h>

typedef void *VkCommandBuffer, *VkBuffer;
typedef uint64_t VkDeviceSize;
typedef int VkFormat;
typedef struct { VkCommandBuffer cb; } VkExec;
typedef struct GfxShader { uint8_t key[32]; } GfxShader;
typedef struct { int count; } p_draw_mesh;
enum { VK_CRUMB_DISPATCH = 2, VK_CRUMB_OP = 4 };

static int fine;
static int vk_crumb_draws(void) { return fine; }
static const uint8_t *gfx_shader_key(const GfxShader *s) { return s->key; }
static uint32_t vk_crumb_begin(VkCommandBuffer cb, int kind, uint32_t w, uint32_t h, uint32_t d, uint32_t n,
                               const VkFormat *color, VkFormat depth) {
    (void)cb, (void)n, (void)color, (void)depth;
    printf("begin %d %ux%ux%u\n", kind, w, h, d);
    return 7;
}
static uint32_t vk_crumb_op(VkCommandBuffer cb, const char *what, uint32_t w, uint32_t h) {
    (void)cb, (void)w, (void)h;
    printf("begin %d %s\n", VK_CRUMB_OP, what);
    return 8;
}
static void vk_crumb_cs(uint32_t id, const uint8_t *cs) { printf("program %u %02x\n", id, cs[0]); }
static void vk_crumb_end(VkCommandBuffer cb, int kind, uint32_t id) { (void)cb; if (id) printf("end %d %u\n", kind, id); }
static void vkCmdDispatch(VkCommandBuffer cb, uint32_t x, uint32_t y, uint32_t z) { (void)cb; printf("dispatch %ux%ux%u\n", x, y, z); }
static void vkCmdDispatchIndirect(VkCommandBuffer cb, VkBuffer b, VkDeviceSize o) { (void)cb, (void)b; printf("indirect +%d\n", (int)o); }

#include "mesh.inc"

int main(void) {
    static VkExec ex;
    GfxShader cs = {{0xbd}};
    mesh_dispatch(&ex, &cs, 5, NULL, 0);
    fine = 1;
    mesh_dispatch(&ex, &cs, 6, NULL, 0);
    mesh_dispatch(&ex, NULL, 1, NULL, 0);
    mesh_dispatch(&ex, &cs, 0, &ex, 64);
    return 0;
}
"""


def test_each_dispatch_between_its_marks(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"mesh.inc": srccut.function(SOURCE, "static void mesh_dispatch(")})
    assert srccut.run(exe).stdout.splitlines() == [
        "dispatch 5x1x1",
        *("begin 2 6x1x1", "program 7 bd", "dispatch 6x1x1", "end 2 7"),
        *("begin 4 mesh compaction dispatch", "dispatch 1x1x1", "end 4 8"),
        *("begin 2 0x0x0", "program 7 bd", "indirect +64", "end 2 7"),
    ]


def test_the_draws_dispatches_lie_in_one_mark() -> None:
    draw = srccut.function(SOURCE, "static void op_draw_mesh_cs(")
    at = [draw.index(f"mesh_cs_{s}(ex") for s in ("mark", "task", "compact", "mesh", "draw")]
    assert at == sorted(at)
    assert "return" not in draw[at[0] : at[3]]
    assert "vk_crumb_begin(" in srccut.function(SOURCE, "static void mesh_cs_mark(")
    steps = [srccut.function(SOURCE, f"static void mesh_cs_{s}(") for s in ("task", "compact", "mesh")]
    assert [s.count("mesh_dispatch(") for s in steps] == [1, 1, 1]
    assert not any("vkCmdDispatch" in s or "return" in s for s in (draw, *steps) if s is not draw)
    assert steps[2].index("mesh_dispatch(") < steps[2].index("vk_crumb_end(")  # the last step ends the mark
