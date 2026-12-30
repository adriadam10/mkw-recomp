"""The NVN to Vulkan pieces of runtime/gfx/vk/pipe/vk_pipeline.c that decide without a GPU, cut from the real source
(the NVN primitive enum from runtime/gfx/nvn/procs/nvn.h) against stand-in Vulkan enums in Vulkan's own order:

- vk_compute_shared_limit: MKW_VK_SHARED_LIMIT lowers the device's maxComputeSharedMemorySize, never raises it
  (78fe6d10, 7600d5d3: shared memory past the device limit is cut; 1.8.0's motion bake sized to it, #1059).
- depth_convert / depth_clip_next: without VK_EXT_depth_clip_control a -1..1 depth program is converted in its
  SPIR-V, and one that cannot be has no pipeline (#913); with it, the clip control rides in pNext instead.
- compare_op, stencil_op, polygon_mode, blend_factor, blend_op: NVN's numbering to Vulkan's.
- vk_pipeline_topology and topology_class: quads strips as triangle strips, polygons as fans, the classes a static
  topology fixes.
- vk_pipeline_set_dynamic: skips blend/mask array construction when target count, blend state, channel masks, colour
  formats, and fragment-shader output map are unchanged, while still updating write masks when a new fragment shader
  has a different output map or target count grows; with a dynamic feedback flag it sets a draw's aspects when they
  change (a pipeline holding the flag has no prewarmed libraries: such draws were missing on a new install).
- vertex_input and its use there: a layout holds every field of its entries whatever its memory held before, an
  attribute without a format reads the zeroed buffer as the type the shader wants, and a draw sets the layout when a
  used entry differs from the last one's and only then.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipeline.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipeline.c"
NVN_H = ROOT / "runtime/gfx/nvn/procs/nvn.h"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum {   // Vulkan's own order: compare_op and stencil_op subtract 1 from NVN's
    VK_COMPARE_OP_NEVER, VK_COMPARE_OP_LESS, VK_COMPARE_OP_EQUAL, VK_COMPARE_OP_LESS_OR_EQUAL, VK_COMPARE_OP_GREATER,
    VK_COMPARE_OP_NOT_EQUAL, VK_COMPARE_OP_GREATER_OR_EQUAL, VK_COMPARE_OP_ALWAYS,
} VkCompareOp;
typedef enum {
    VK_STENCIL_OP_KEEP, VK_STENCIL_OP_ZERO, VK_STENCIL_OP_REPLACE, VK_STENCIL_OP_INCREMENT_AND_CLAMP,
    VK_STENCIL_OP_DECREMENT_AND_CLAMP, VK_STENCIL_OP_INVERT, VK_STENCIL_OP_INCREMENT_AND_WRAP,
    VK_STENCIL_OP_DECREMENT_AND_WRAP,
} VkStencilOp;
typedef enum { VK_POLYGON_MODE_FILL, VK_POLYGON_MODE_LINE, VK_POLYGON_MODE_POINT } VkPolygonMode;
typedef enum {
    VK_BLEND_FACTOR_ZERO, VK_BLEND_FACTOR_ONE, VK_BLEND_FACTOR_SRC_COLOR, VK_BLEND_FACTOR_ONE_MINUS_SRC_COLOR,
    VK_BLEND_FACTOR_DST_COLOR, VK_BLEND_FACTOR_ONE_MINUS_DST_COLOR, VK_BLEND_FACTOR_SRC_ALPHA,
    VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA, VK_BLEND_FACTOR_DST_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA,
    VK_BLEND_FACTOR_CONSTANT_COLOR, VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_COLOR, VK_BLEND_FACTOR_CONSTANT_ALPHA,
    VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_ALPHA, VK_BLEND_FACTOR_SRC_ALPHA_SATURATE, VK_BLEND_FACTOR_SRC1_COLOR,
    VK_BLEND_FACTOR_ONE_MINUS_SRC1_COLOR, VK_BLEND_FACTOR_SRC1_ALPHA, VK_BLEND_FACTOR_ONE_MINUS_SRC1_ALPHA,
} VkBlendFactor;
typedef enum { VK_BLEND_OP_ADD, VK_BLEND_OP_SUBTRACT, VK_BLEND_OP_REVERSE_SUBTRACT, VK_BLEND_OP_MIN, VK_BLEND_OP_MAX }
    VkBlendOp;
typedef enum {
    VK_PRIMITIVE_TOPOLOGY_POINT_LIST, VK_PRIMITIVE_TOPOLOGY_LINE_LIST, VK_PRIMITIVE_TOPOLOGY_LINE_STRIP,
    VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_FAN,
    VK_PRIMITIVE_TOPOLOGY_LINE_LIST_WITH_ADJACENCY, VK_PRIMITIVE_TOPOLOGY_LINE_STRIP_WITH_ADJACENCY,
    VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST_WITH_ADJACENCY, VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP_WITH_ADJACENCY,
    VK_PRIMITIVE_TOPOLOGY_PATCH_LIST,
} VkPrimitiveTopology;
typedef struct { int unused; } VkPipelineViewportDepthClipControlCreateInfoEXT;
typedef struct { struct { struct { uint32_t maxComputeSharedMemorySize; } limits; } props; int has_depth_clip_control; }
    VkCtx;
typedef struct { int unused; } GfxShader;
#include "nvn_prim.inc"

static VkCtx ctx = {{{49152}}, 0};
static VkCtx *vk_ctx(void) { return &ctx; }
static struct { int f_fill_non_solid; } P = {1};
static const char *shared_env;
static const char *cfg_get(const char *k) { (void)k; return shared_env; }
static int logs;
static void rt_log(const char *fmt, ...) { (void)fmt; logs++; }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static int convertible = 1;
static uint32_t *spirv_depth_minus_w(const uint32_t *w, uint64_t n, uint64_t *out_n) {
    if (!convertible) return NULL;
    uint32_t *d = malloc((n + 1) * 4);
    memcpy(d, w, n * 4), d[n] = 0xdead;
    *out_n = n + 1;
    return d;
}
static const uint8_t *gfx_shader_key(const GfxShader *sh) { (void)sh; return NULL; }

#define LOG_ONCE(...) do { static volatile int32_t once_; if (!plat_xchg32(&once_, 1)) rt_log(__VA_ARGS__); } while (0)
#include "pieces.inc"

int main(void) {
    assert(vk_compute_shared_limit() == 49152);
    shared_env = "32768";
    assert(vk_compute_shared_limit() == 32768);
    shared_env = "65536";
    assert(vk_compute_shared_limit() == 49152);       // never past the device's
    shared_env = NULL;

    static const uint32_t spirv[2] = {0x07230203, 1};
    const uint32_t *code = spirv;
    uint64_t words = 2;
    uint32_t *owned = NULL;
    VkPipelineViewportDepthClipControlCreateInfoEXT clip = {0};
    assert(depth_convert(0, NULL, &code, &words, &owned) == 0 && code == spirv);   // 0..1 depth: as it is
    assert(depth_convert(1, NULL, &code, &words, &owned) == 1 && words == 3 && code[2] == 0xdead && owned == code);
    assert(depth_clip_next(&clip) == NULL);
    convertible = 0, code = spirv, words = 2;
    assert(depth_convert(1, NULL, &code, &words, &owned) == -1 && logs == 1);    // no pipeline (#913)
    ctx.has_depth_clip_control = 1, code = spirv;
    assert(depth_convert(1, NULL, &code, &words, &owned) == 0 && code == spirv && depth_clip_next(&clip) == &clip);
    free(owned);

    assert(compare_op(1) == VK_COMPARE_OP_NEVER && compare_op(4) == VK_COMPARE_OP_LESS_OR_EQUAL);
    assert(compare_op(8) == VK_COMPARE_OP_ALWAYS && compare_op(0) == VK_COMPARE_OP_ALWAYS);
    assert(stencil_op(3) == VK_STENCIL_OP_REPLACE && stencil_op(8) == VK_STENCIL_OP_DECREMENT_AND_WRAP);
    assert(stencil_op(9) == VK_STENCIL_OP_KEEP);
    assert(polygon_mode(0) == VK_POLYGON_MODE_POINT && polygon_mode(1) == VK_POLYGON_MODE_LINE);
    assert(polygon_mode(2) == VK_POLYGON_MODE_FILL && polygon_mode(3) == VK_POLYGON_MODE_FILL);
    P.f_fill_non_solid = 0;
    assert(polygon_mode(0) == VK_POLYGON_MODE_FILL);  // without fillModeNonSolid
    assert(blend_factor(6) == VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA && blend_factor(9) == VK_BLEND_FACTOR_DST_COLOR);
    assert(blend_factor(0x12) == VK_BLEND_FACTOR_SRC1_ALPHA && blend_factor(0x64) == VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_ALPHA);
    logs = 0;
    assert(blend_factor(0x50) == VK_BLEND_FACTOR_ONE && blend_factor(0x51) == VK_BLEND_FACTOR_ONE && logs == 1);
    assert(blend_op(1) == VK_BLEND_OP_ADD && blend_op(3) == VK_BLEND_OP_REVERSE_SUBTRACT && blend_op(5) == VK_BLEND_OP_MAX);

    assert(vk_pipeline_topology(NVN_DRAW_PRIMITIVE_QUAD_STRIP) == VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP);
    assert(vk_pipeline_topology(NVN_DRAW_PRIMITIVE_POLYGON) == VK_PRIMITIVE_TOPOLOGY_TRIANGLE_FAN);
    assert(vk_pipeline_topology(NVN_DRAW_PRIMITIVE_LINE_LOOP) == VK_PRIMITIVE_TOPOLOGY_LINE_STRIP);
    assert(vk_pipeline_topology(NVN_DRAW_PRIMITIVE_QUADS) == VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST);
    assert(vk_pipeline_topology(NVN_DRAW_PRIMITIVE_PATCHES) == VK_PRIMITIVE_TOPOLOGY_PATCH_LIST);
    assert(topology_class(VK_PRIMITIVE_TOPOLOGY_POINT_LIST) == 0);
    assert(topology_class(VK_PRIMITIVE_TOPOLOGY_LINE_STRIP_WITH_ADJACENCY) == 1);
    assert(topology_class(VK_PRIMITIVE_TOPOLOGY_TRIANGLE_FAN) == 2);
    assert(topology_class(VK_PRIMITIVE_TOPOLOGY_PATCH_LIST) == 3);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    prim = "typedef enum {\n" + srccut.between(NVN_H, "NVN_DRAW_PRIMITIVE_POINTS = 0x0", "} NVNdrawPrimitive;")
    pieces = "".join(
        srccut.function(SOURCE, head)
        for head in ("uint32_t vk_compute_shared_limit(", "int depth_convert(", "const void *depth_clip_next(")
    ) + srccut.between(SOURCE, "static VkBlendFactor blend_factor(", "// Optimal-tiling (o = 1)")
    cuts = {"nvn_prim.inc": prim + "} NVNdrawPrimitive;\n", "pieces.inc": pieces}
    return srccut.build(tmp_path_factory.mktemp("vk_pipeline"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


def test_pipeline_pieces(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


DYN_HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void *VkCommandBuffer;
typedef uint32_t VkBool32, VkCullModeFlags, VkColorComponentFlags, VkFormat, VkImageAspectFlags;
enum { VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_ASPECT_STENCIL_BIT = 4 };
typedef int VkFrontFace, VkPrimitiveTopology, VkCompareOp, VkStencilOp, VkPolygonMode, VkBlendFactor, VkBlendOp;
typedef struct { VkBlendFactor a, b; VkBlendOp c; VkBlendFactor d, e; VkBlendOp f; } VkColorBlendEquationEXT;
typedef void (*PFN_vkCmdSetDepthClampEnableEXT)(VkCommandBuffer, VkBool32);
enum {
    VK_STENCIL_FACE_FRONT_BIT = 1, VK_STENCIL_FACE_BACK_BIT = 2,
    VK_FRONT_FACE_COUNTER_CLOCKWISE = 0, VK_FRONT_FACE_CLOCKWISE = 1,
    NVN_FRONT_FACE_CW = 0, NVN_POLYGON_MODE_FILL = 2,
    NVN_BLEND_FUNC_SRC1_COLOR = 0x10, NVN_BLEND_FUNC_ONE_MINUS_SRC1_ALPHA = 0x13,
};
typedef struct { uint32_t out_mask; } GfxShader;
typedef struct { unsigned cull, front, mode, offset_en; } poly_st;
typedef struct { int dt, dw, df, st, fail_f, zpass_f, zfail_f, sf_f, fail_b, zpass_b, zfail_b, sf_b; } ds_st;
typedef struct { uint32_t blend_en; } color_st;
typedef struct { unsigned src_rgb, dst_rgb, eq_rgb, src_a, dst_a, eq_a; } blend_st;
typedef struct { uint32_t mask; } chmask_st;
typedef struct { int a2c; } ms_st;
typedef struct {
    const GfxShader *vs, *fs;
    poly_st poly;
    ds_st ds;
    color_st color;
    blend_st blend[8];
    chmask_st chmask;
    ms_st ms;
    uint32_t color_fmt[8];
    int prim, raster_discard, prim_restart, depth_clamp, feedback;
    int vattr[16], vstream[16];
} VkPipeState;
typedef struct { int n_bind, b, n_attr, a; } VtxInput;

static struct {
    int dyn_vi, dyn_clamp, dyn_poly, dyn_a2c, dyn_blend_en, dyn_blend_eq, dyn_wmask, dyn_fbl, f_dual_src;
    void *set_vi, *set_clamp, *set_poly, *set_a2c, *set_blend_en, *set_blend_eq, *set_wmask, *set_fbl;
} P = {.dyn_blend_en = 1, .dyn_blend_eq = 1, .dyn_wmask = 1};

static int blend_en_calls, blend_eq_calls, wmask_calls, wmask_last[8];
static int ensure_init(void) { return 1; }
static int mesh_pipe(const VkPipeState *s) { (void)s; return 0; }
static uint32_t gfx_shader_outputs(const GfxShader *s, void *io) { (void)io; return s->out_mask; }
static VkFormat target_format(uint32_t fmt, int *d, int *st) { (void)d, (void)st; return fmt; }
static int blendable(VkFormat f) { return f != 0; }
static VkBlendFactor blend_factor(unsigned v) { return (VkBlendFactor)v; }
static VkBlendOp blend_op(unsigned v) { return (VkBlendOp)v; }
static VkPrimitiveTopology vk_pipeline_topology(int p) { return p; }
static VkCompareOp compare_op(int v) { return v; }
static VkStencilOp stencil_op(int v) { return v; }
static VkPolygonMode polygon_mode(unsigned v) { return (VkPolygonMode)v; }
static void vertex_input(const VkPipeState *s, VtxInput *v) { (void)s; memset(v, 0, sizeof *v); }
static int same_vertex_input(const VtxInput *v, const VtxInput *w) { return v->n_attr == w->n_attr; }
static void vkCmdSetCullMode(VkCommandBuffer cb, VkCullModeFlags m) { (void)cb, (void)m; }
static void vkCmdSetFrontFace(VkCommandBuffer cb, VkFrontFace f) { (void)cb, (void)f; }
static void vkCmdSetPrimitiveTopology(VkCommandBuffer cb, VkPrimitiveTopology t) { (void)cb, (void)t; }
static void vkCmdSetDepthTestEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void vkCmdSetDepthWriteEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void vkCmdSetDepthCompareOp(VkCommandBuffer cb, VkCompareOp op) { (void)cb, (void)op; }
static void vkCmdSetStencilTestEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void vkCmdSetStencilOp(VkCommandBuffer cb, int f, VkStencilOp a, VkStencilOp b, VkStencilOp c, VkCompareOp d) {
    (void)cb, (void)f, (void)a, (void)b, (void)c, (void)d;
}
static void vkCmdSetDepthBiasEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void vkCmdSetRasterizerDiscardEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void vkCmdSetPrimitiveRestartEnable(VkCommandBuffer cb, VkBool32 e) { (void)cb, (void)e; }
static void rec_vertex_input(void *fn, VkCommandBuffer cb, int nb, int b, int na, int a) {
    (void)fn, (void)cb, (void)nb, (void)b, (void)na, (void)a;
}
static int bool_calls;
static uint32_t bool_last;
static void rec_bool(PFN_vkCmdSetDepthClampEnableEXT fn, VkCommandBuffer cb, VkBool32 e) {
    (void)fn, (void)cb;
    bool_calls++, bool_last = e;
}
static void rec_polygon_mode(void *fn, VkCommandBuffer cb, VkPolygonMode m) { (void)fn, (void)cb, (void)m; }
static void rec_blend_enable(void *fn, VkCommandBuffer cb, uint32_t first, uint32_t n, const VkBool32 *en) {
    (void)fn, (void)cb, (void)first, (void)n, (void)en;
    blend_en_calls++;
}
static void rec_blend_equation(void *fn, VkCommandBuffer cb, uint32_t first, uint32_t n, const VkColorBlendEquationEXT *eq) {
    (void)fn, (void)cb, (void)first, (void)n, (void)eq;
    blend_eq_calls++;
}
static void rec_write_mask(void *fn, VkCommandBuffer cb, uint32_t first, uint32_t n, const VkColorComponentFlags *wm) {
    (void)fn, (void)cb, (void)first;
    wmask_calls++;
    for (uint32_t i = 0; i < n; i++) wmask_last[i] = (int)wm[i];
}

#include "dyn.inc"

int main(void) {
    GfxShader fs_ab = {0x3}, fs_ab2 = {0x3}, fs_a = {0x1};
    VkPipeState a = {.fs = &fs_ab, .chmask = {0xff}, .color_fmt = {1, 1}};
    VkPipeState b = a;

    // 1. Initial call (last == NULL): sets all three
    vk_pipeline_set_dynamic(NULL, &a, NULL);
    assert(blend_en_calls == 1 && blend_eq_calls == 1 && wmask_calls == 1);
    assert(wmask_last[0] == 0xf && wmask_last[1] == 0xf);

    // 2. Same state: early-out, zero calls
    vk_pipeline_set_dynamic(NULL, &b, &a);
    assert(blend_en_calls == 1 && blend_eq_calls == 1 && wmask_calls == 1);

    // 3. Different FS with same output mask: still early-out
    b.fs = &fs_ab2;
    vk_pipeline_set_dynamic(NULL, &b, &a);
    assert(blend_en_calls == 1 && blend_eq_calls == 1 && wmask_calls == 1);

    // 4. Different FS with DIFFERENT output mask: must NOT early-out; write mask updates target 1 to 0
    b.fs = &fs_a;
    vk_pipeline_set_dynamic(NULL, &b, &a);
    assert(blend_en_calls == 1 && blend_eq_calls == 1 && wmask_calls == 2);
    assert(wmask_last[0] == 0xf && wmask_last[1] == 0x0);

    // 5. Target count grows (ln < n): must NOT early-out
    b.fs = &fs_ab;
    b.color_fmt[2] = 1;
    vk_pipeline_set_dynamic(NULL, &b, &a);
    assert(blend_en_calls == 2 && blend_eq_calls == 2 && wmask_calls == 3);

    // 6. The feedback flag: nothing without the dynamic state; with it, set first, then only when it changes
    VkPipeState f = a, g = a;
    f.feedback = 2;
    vk_pipeline_set_dynamic(NULL, &f, NULL);
    assert(bool_calls == 0);
    P.dyn_fbl = 1;
    vk_pipeline_set_dynamic(NULL, &a, NULL);
    assert(bool_calls == 1 && bool_last == 0);
    vk_pipeline_set_dynamic(NULL, &f, &a);
    assert(bool_calls == 2 && bool_last == 6);
    g.feedback = 2;
    vk_pipeline_set_dynamic(NULL, &g, &f);
    assert(bool_calls == 2);
    g.fs = NULL;   // no fragment stage: nothing sampled
    g.color_fmt[0] = g.color_fmt[1] = 0;
    vk_pipeline_set_dynamic(NULL, &g, &f);
    assert(bool_calls == 3 && bool_last == 0);

    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def dyn_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dyn = "".join(
        srccut.function(SOURCE, head)
        for head in (
            "static int target_count(",
            "static int is_src1(",
            "static int uses_src1(",
            "static uint32_t target_wmask(",
            "static void blend_arrays(",
            "static unsigned offset_enabled(",
            "static VkImageAspectFlags feedback_aspects(",
            "void vk_pipeline_set_dynamic(",
        )
    )
    return srccut.build(
        tmp_path_factory.mktemp("vk_pipeline_dyn"),
        DYN_HARNESS,
        {"dyn.inc": dyn},
        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"),
    )


def test_dynamic_blend_early_out(dyn_exe: Path) -> None:
    r = srccut.run(dyn_exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


VI_HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef int VkFormat, VkStructureType, VkVertexInputRate;
enum { VK_VERTEX_INPUT_RATE_VERTEX, VK_VERTEX_INPUT_RATE_INSTANCE };
enum { VK_FORMAT_UNDEFINED, VK_FORMAT_R32_UINT = 98, VK_FORMAT_R32_SINT, VK_FORMAT_R32_SFLOAT,
       VK_FORMAT_R32G32B32A32_SFLOAT = 109 };
enum { VK_STRUCTURE_TYPE_VERTEX_INPUT_BINDING_DESCRIPTION_2_EXT = 7, VK_STRUCTURE_TYPE_VERTEX_INPUT_ATTRIBUTE_DESCRIPTION_2_EXT };
typedef struct { VkStructureType sType; void *pNext; uint32_t binding, stride; VkVertexInputRate inputRate;
                 uint32_t divisor; } VkVertexInputBindingDescription2EXT;
typedef struct { VkStructureType sType; void *pNext; uint32_t location, binding; VkFormat format; uint32_t offset; }
    VkVertexInputAttributeDescription2EXT;
typedef struct {
    uint32_t n_attr, n_bind;
    VkVertexInputAttributeDescription2EXT a[32];
    VkVertexInputBindingDescription2EXT b[17];
} VtxInput;
enum { GFX_TYPE_FLOAT, GFX_TYPE_SINT, GFX_TYPE_UINT, VK_PIPE_ZERO_BINDING = 16, MESH_CS_VWORDS = 68 };
typedef struct { uint8_t type, comps, packed; } GfxShaderIo;
typedef struct { uint32_t used; uint8_t type; int mesh; } GfxShader;
typedef struct { uint32_t fmt : 8, offset : 19, stream : 5; } va_st;
typedef struct { uint32_t stride, divisor; } vs_st;
typedef struct { const GfxShader *vs; uint32_t vattr[16]; vs_st vstream[16]; } VkPipeState;
static uint32_t gfx_shader_inputs(const GfxShader *s, GfxShaderIo io[32]) {
    for (int i = 0; io && i < 32; i++) io[i].type = s->type;
    return s->used;
}
static int gfx_shader_is_mesh_cs_vs(const GfxShader *s) { return s->mesh; }
static VkFormat vk_vertex_format(int nvn, int *type) { (void)type; return nvn == 0xff ? VK_FORMAT_UNDEFINED : 1000 + nvn; }
#define LOG_ONCE(...) ((void)0)

#include "vi.inc"

// what vk_pipeline_set_dynamic does with two states' layouts
static int differs(const VkPipeState *s, const VkPipeState *last) {
    VtxInput v, w;
    memset(&v, 0x11, sizeof v), memset(&w, 0x22, sizeof w);   // what a stack holds
    vertex_input(s, &v), vertex_input(last, &w);
    return !same_vertex_input(&v, &w);
}
static uint32_t attr(uint32_t fmt, uint32_t offset, uint32_t stream) {
    uint32_t w;
    va_st a = {fmt, offset, stream};
    return memcpy(&w, &a, 4), w;
}

int main(void) {
    static VtxInput v;
    GfxShader vs = {.used = 1u << 0 | 1u << 3 | 1u << 5 | 1u << 20, .type = GFX_TYPE_UINT}, same = vs, more = vs, mesh = {.mesh = 1};
    VkPipeState s = {.vs = &vs, .vstream = {[2] = {24, 0}, [4] = {64, 1}}};
    s.vattr[0] = attr(1, 8, 2), s.vattr[3] = attr(2, 0, 4);   // 5 has no format, 20 is no attribute of NVN's
    memset(&v, 0xab, sizeof v);
    vertex_input(&s, &v);
    enum { A = VK_STRUCTURE_TYPE_VERTEX_INPUT_ATTRIBUTE_DESCRIPTION_2_EXT, B = VK_STRUCTURE_TYPE_VERTEX_INPUT_BINDING_DESCRIPTION_2_EXT };
    const uint32_t want_a[4][4] = {{0, 2, 1001, 8}, {3, 4, 1002, 0}, {5, 16, VK_FORMAT_R32_UINT, 0}, {20, 16, VK_FORMAT_R32_UINT, 0}};
    const uint32_t want_b[3][3] = {{2, 24, 0}, {4, 64, 1}, {16, 0, 0}};
    assert(v.n_attr == 4 && v.n_bind == 3);
    for (int i = 0; i < 4; i++)
        assert(v.a[i].sType == A && !v.a[i].pNext && v.a[i].location == want_a[i][0] && v.a[i].binding == want_a[i][1] &&
               (uint32_t)v.a[i].format == want_a[i][2] && v.a[i].offset == want_a[i][3]);
    for (int i = 0; i < 3; i++)
        assert(v.b[i].sType == B && !v.b[i].pNext && v.b[i].binding == want_b[i][0] && v.b[i].stride == want_b[i][1] &&
               (uint32_t)v.b[i].inputRate == want_b[i][2] && v.b[i].divisor == 1);

    // another shader with the same inputs, an attribute or a stream it does not read: the same layout
    VkPipeState t = s;
    t.vs = &same, t.vattr[1] = attr(9, 9, 9), t.vstream[7] = (vs_st){12, 1}, t.vstream[4].divisor = 3;
    assert(!differs(&t, &s));
    // each field it does read
#define CHANGE(...) (t = s, __VA_ARGS__, assert(differs(&t, &s)))
    CHANGE(t.vattr[0] = attr(3, 8, 2));
    CHANGE(t.vattr[0] = attr(1, 12, 2));
    CHANGE(t.vattr[0] = attr(1, 8, 4), t.vattr[3] = attr(2, 0, 2));   // the same streams, exchanged
    CHANGE(t.vattr[0] = attr(1, 8, 3), t.vstream[3] = t.vstream[2]);
    CHANGE(t.vattr[0] = attr(0xff, 8, 2));
    CHANGE(t.vstream[2].stride = 28);
    CHANGE(t.vstream[2].divisor = 1);
    more.used |= 1u << 6;
    CHANGE(t.vs = &more);
    more.used = vs.used ^ 1u << 20;   // one fewer, the others alike
    CHANGE(t.vs = &more);
    more = vs, more.used ^= 1u << 5 | 1u << 6;
    CHANGE(t.vs = &more);
    more = vs, more.type = GFX_TYPE_SINT;
    CHANGE(t.vs = &more);

    // task and mesh as compute: the 17 vectors of the mesh pass's vertices, one buffer
    VkPipeState m = {.vs = &mesh};
    memset(&v, 0xab, sizeof v);
    vertex_input(&m, &v);
    assert(v.n_attr == 17 && v.n_bind == 1 && v.a[16].offset == 256 && !v.a[16].pNext && v.b[0].stride == 272 && !v.b[0].pNext);
    assert(!differs(&m, &m) && differs(&m, &s));
    puts("ok");
    return 0;
}
"""


def test_a_vertex_layout_is_its_used_entries(tmp_path: Path) -> None:
    heads = ("static VkFormat zero_format(", "void vertex_input(", "static int same_vertex_input(")
    cut = "".join(srccut.function(SOURCE, h) for h in heads)
    exe = srccut.build(tmp_path, VI_HARNESS, {"vi.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
