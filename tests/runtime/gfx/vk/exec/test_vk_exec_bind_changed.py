"""What a draw's sets hold when only the bindings it changed are made again (runtime/gfx/vk/exec/vk_exec_bind.c
bind_resources, bind_sig, bind_changed), cut from the source with stand-ins for the lookups behind a descriptor and a
command buffer that keeps what each set number holds:

- over random draws (uniform blocks, storage buffers, textures, images, pushed constants, the viewport, the generations,
  the pipeline changed, dispatches and command buffers between) every draw's sets hold what its state gives, and the
  traffic census counts every draw's bytes, whether its descriptors were made whole, in part or kept; far fewer
  descriptors are made than with MKW_BIND_SKIP=0.
- pushed and allocated sets, one set or two, an empty second one, arrays, a storage buffer whose address a uniform block
  holds, layouts without update templates; with MKW_PUSH_SKIP=0 a push set is pushed for every draw.
- a draw that samples the upscaler's picture still says so (vk_tmp_hl_seen) when its uniform blocks change.
- MKW_BIND_SKIP=check stops when a binding whose inputs are the last draw's gets another descriptor, and not when the
  uniform snapshot's first batch gives way to the whole one between two draws.
- under the validation layer every push reaches the layer's own push set with the bindings of its layout, also when the
  layer takes two layouts for one (its compatibility ids meet); without the layer nothing is bound for it.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_bind_changed.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_bind.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_draw_internal.h"
DRAW = ROOT / "runtime/gfx/vk/exec/vk_exec_draw.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-variable"

typedef uint64_t VkBuffer, VkDeviceSize, VkImage, VkSampler, VkImageView, VkBufferView, VkDescriptorSet, VkDescriptorSetLayout,
    VkPipelineLayout, VkCommandBuffer, VkDevice, VkDescriptorUpdateTemplate;
typedef uint32_t VkShaderStageFlags;
#define VK_NULL_HANDLE 0
typedef struct { VkBuffer buffer; VkDeviceSize offset, range; } VkDescriptorBufferInfo;
typedef struct { VkSampler sampler; VkImageView imageView; int imageLayout; } VkDescriptorImageInfo;
typedef enum { VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,
               VK_DESCRIPTOR_TYPE_UNIFORM_TEXEL_BUFFER, VK_DESCRIPTOR_TYPE_STORAGE_TEXEL_BUFFER, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,
               VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER } VkDescriptorType;
typedef enum { VK_PIPELINE_BIND_POINT_GRAPHICS, VK_PIPELINE_BIND_POINT_COMPUTE } VkPipelineBindPoint;
enum { VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET = 35 };
typedef struct {
    int sType;
    VkDescriptorSet dstSet;
    uint32_t dstBinding, descriptorCount;
    VkDescriptorType descriptorType;
    const VkDescriptorImageInfo *pImageInfo;
    const VkDescriptorBufferInfo *pBufferInfo;
    const VkBufferView *pTexelBufferView;
} VkWriteDescriptorSet;
typedef union { VkDescriptorImageInfo image; VkDescriptorBufferInfo buffer; VkBufferView view; uint64_t w[3]; } VkDescSlot;

enum { GFX_STAGE_VS, GFX_STAGE_FS = 4, GFX_STAGE_CS };
enum { GFX_RES_UBO, GFX_RES_SSBO, GFX_RES_TEX, GFX_RES_IMG, GFX_RES_KINDS };
enum { VK_PIPE_SUPPORT = GFX_RES_KINDS };
#define VK_PIPE_STAGE_NVN 0x80
#define NVN_STAGE_VS 0
#define NVN_STAGE_FS 1
#define NVN_STAGE_CS 5
#define NVN_STAGE_TASK 6
#define NVN_STAGE_MESH 7
enum { NVN_C24_BYTES = 256, SUP_IN = 6 };
typedef struct { int16_t slot; uint16_t type, handle; uint8_t flags, separate; int8_t cbuf_slot; } GfxShaderRes;
typedef struct {
    uint16_t binding;
    uint8_t stage, kind;
    VkDescriptorType type;
    uint16_t count;
    const GfxShaderRes *res;
    uint8_t set, row;
} VkPipeBinding;
typedef struct {
    VkPipelineLayout layout;
    VkDescriptorSetLayout set_layout, set_layout1;
    int push, push1, bl;
    VkPipelineBindPoint bind_point;
    uint32_t n_bindings, n_sets;
    const VkPipeBinding *bindings;
    VkDescriptorUpdateTemplate tpl[2];
} VkPipeInfo;
typedef struct { int32_t stage, index; uint64_t addr, size; } p_bind_buf;
typedef struct { uint64_t serial; } prog_t;
typedef struct {
    VkCommandBuffer cb;
    const prog_t *prog;
    p_bind_buf ssbo[8][16], ubo[8][18];
    uint64_t tex[8][128], img[8][32];
    uint8_t c24[2][NVN_C24_BYTES];
    float sup[SUP_IN];
    int nfbl;
    VkImage fbl_img[9];
    uint64_t recorded;
} VkExec;
static struct {
    VkPipelineLayout ds_layout;
    VkDescriptorSet ds_bound[2], ds_last[2];
    VkDescriptorSetLayout ds_last_layout[2];
    uint32_t ds_cb_gen;
    int ds_pushed[2], res_valid;
} B;
typedef struct { int on; uint64_t draws, push, push_skip, set_new, set_reuse, bind_skip, bind_some, ubo_skip, miss[8]; } DrawBS;
enum { BR_SIG, BR_C0, BR_UBO, BR_SSBO, BR_TEX, BR_CHECK, BR_SETS, BR_N };
enum { VK_MCLS_SCRATCH, VK_MCLS_A, VK_MCLS_B, VK_MCLS_N };
enum { VK_MUSE_UBO, VK_MUSE_SSBO, VK_MUSE_N };
enum { RUK_SUP, SEGB_CLASSIC, SEGB_DESC, RT_TRACE_DRAW = 1 };
static struct { VkBufferView zview; } Z = {77};
static struct { VkDevice device; int validation; } ctx;
#define vk_ctx() (&ctx)

typedef struct { int klen, n; const void *k[32]; void *v[32]; } nvn_hmap;
static void nvn_hm_init(nvn_hmap *m, size_t klen) { m->klen = (int)klen; }
static void *nvn_hm_get(const nvn_hmap *m, const void *key) {
    const void *k;
    memcpy(&k, key, sizeof k);
    for (int i = 0; i < m->n; i++)
        if (m->k[i] == k) return m->v[i];
    return NULL;
}
static void nvn_hm_put(nvn_hmap *m, const void *key, void *v) {
    assert(m->n < 32);
    memcpy(&m->k[m->n], key, sizeof m->k[0]), m->v[m->n++] = v;
}
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static uint64_t plat_cycles(void) { return 0; }
#define rt_fatal(...) (printf(__VA_ARGS__), putchar('\n'), exit(9))
static void rt_log(const char *f, ...) { (void)f; }
static const char *mode = "1";
static const char *cfg_value(const char *name) { (void)name; return mode; }
static int push_keep = 1;
static int cfg_bool(const char *name) { return strcmp(name, "MKW_PUSH_SKIP") || push_keep; }
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return 1; }
#define RT_KNOB_ON(m) (m)
static uint32_t rt_trace;

static uint32_t slots_gen = 1, tex_epoch = 1, samp_gen = 1, mem_gen = 1, scene, c0_binst;
static uint64_t bind_gen = 1, hidden;
static void vk_exec_draw_thread(void) {}
static void ph_new_cb(void) {}
static int vk_lean;
static void vk_lean_reset(int *l) { *l = 0; }   // what the barriers keep count of (vk_lean.h)
static uint32_t vk_texture_slots_gen(void) { return slots_gen; }
static uint32_t vk_texture_epoch(void) { return tex_epoch; }
static uint32_t vk_sampler_gen(void) { return samp_gen; }
static uint64_t vk_mem_gen(void) { return mem_gen; }
static uint64_t usnap_gen = 5;
static int split;   // the snapshot's first batch answers until a lookup finds the whole one there
static uint64_t vk_usnap_gen(void) { return usnap_gen; }
static void vk_usnap_join(void) { if (split) split = 0, usnap_gen++; }
static int vk_tmp_scene_draw(void) { return (int)scene; }
static int glyph_seat(const VkExec *ex) { (void)ex; return 0; }
static void support_in(const VkExec *ex, float in[SUP_IN]) { memcpy(in, ex->sup, sizeof ex->sup); }
static int c0_on(void) { return 1; }
static int c24_on(void) { return 1; }
static uint64_t block[4096];   // what the uniform blocks hold where a pointer is read
static uint64_t ubo_ptr(const VkExec *ex, int st, const GfxShaderRes *r) {
    return block[(ex->ubo[st][r->cbuf_slot - 3].addr + r->handle) % 4096];
}

static uint64_t traffic[VK_MCLS_N][VK_MUSE_N], made;
static void vk_mem_count(int cls, int use, uint64_t n) { traffic[cls][use] += n; }
static int xb_mode(void) { return 0; }
static const VkDescSlot *xb_get(uint64_t k, const VkPipeInfo *i, uint32_t n) { (void)k, (void)i, (void)n; return NULL; }
static void xb_put(uint64_t k, const VkPipeInfo *i, const VkDescSlot *d, uint32_t n, const uint8_t *keep, const VkDescSlot *had) {
    (void)k, (void)i, (void)d, (void)n, (void)keep, (void)had;
}
static uint64_t xb_key(const VkExec *ex, const VkPipeInfo *i) { (void)ex, (void)i; return 0; }
static int ru_cap, seg_cap, ubo_kind;
static void ru_note_desc(uint32_t d, int kind, int st, int slot) { (void)d, (void)kind, (void)st, (void)slot; }
static void ru_note_slot(int what, int st, int slot) { (void)what, (void)st, (void)slot; }
static void seg_bad(int why) { (void)why; }
static int bind_stats_on(void) { return 0; }
static void bind_stats(const VkPipeInfo *info) { (void)info; }
static int ubo_skip_on(void) { return 0; }
static int ubo_rebind(VkExec *ex, const VkPipeInfo *info) { (void)ex, (void)info; return 0; }
static void vk_dcache_probe(const VkPipeInfo *info, const VkDescSlot *d, uint32_t nd) { (void)info, (void)d, (void)nd; }
static void trace_binds(const VkExec *ex, const VkPipeInfo *info, const VkDescSlot *d) { (void)ex, (void)info, (void)d; }
static void vk_exec_bl_rows(VkExec *ex, const VkPipeInfo *info, const VkDescSlot *d) { (void)ex, (void)info, (void)d; }
static int vk_pipeline_draw_cache(void) { return 0; }
static void dc_bind(VkExec *ex, const VkPipeInfo *info, uint32_t s, VkDescSlot *ds, uint32_t n, VkWriteDescriptorSet *w,
                    uint32_t i0, uint32_t i1) { abort(); }
static void vk_texture_unlock(void) {}
static void vk_texture_unlock_shared(void) {}
static int hl_saw;
static int vk_tmp_hl_pending(void) { return hl_saw; }

// ---- the command buffer: what each set number of a bind point holds, and the layout it was given with
enum { SLOTS = 64, SETS = 1 << 16 };
typedef struct { VkDescSlot d[SLOTS]; uint32_t n; } Data;
static Data sets[SETS], bound[2][2];
static VkPipelineLayout bound_layout[2][2];
static VkDescriptorSet bound_set[2][2];
static uint32_t nsets;

// What the validation layer keeps of the graphics sets (1.4.363, cmd_buffer_state.cpp PushDescriptorSetState and
// UpdateLastBoundDescriptorSets): the id of the layout each set was given with, and the push set with the layout it was
// made for. Any two pipeline layouts of two sets compare equal; their ids are equal as well when their hashes meet,
// which "meet" has all of them do. The neutral layout is not INDEPENDENT_SETS, so it has an id of its own.
enum { NEUTRAL = 99, NEUTRAL_SET = SETS - 1 };
static int meet;
static uint64_t neutral_binds;
static struct { uint64_t id[2]; VkPipelineLayout made; int at; } layer = {.at = -1};
static int pair_of_sets(VkPipelineLayout l) { return l != 2 && l != NEUTRAL; }   // infos[]: layout 2 has one set
static uint64_t layer_id(VkPipelineLayout l) { return meet && pair_of_sets(l) ? 1000 : l; }
static void layer_reset(void) { memset(&layer, 0, sizeof layer), layer.at = -1; }
static void layer_given(VkPipelineLayout l, uint32_t s) {
    for (uint32_t k = 0; k < s; k++)
        if (layer.id[k] != layer_id(l)) layer.id[k] = layer_id(l), layer.at = layer.at == (int)k ? -1 : layer.at;
    if (!s && layer.id[0] != layer_id(l)) layer.id[1] = 0, layer.at = layer.at == 1 ? -1 : layer.at;
    layer.id[s] = layer_id(l);
}
static void layer_push(VkPipelineLayout l, uint32_t s) {
    if (!ctx.validation) return;
    uint64_t id = layer.id[s];
    int equal = id && (id == layer_id(l) || (pair_of_sets(l) && id != 2 && id != NEUTRAL));
    if (layer.at < 0 || !equal) layer.made = l;
    layer_given(l, s);
    layer.at = (int)s;
    if (layer.made != l)
        rt_fatal("the layer writes the push of layout %d to the set it made for layout %d", (int)l, (int)layer.made);
}
static VkPipelineLayout vk_pipeline_neutral_layout(VkDescriptorSet *set) {
    neutral_binds++;
    return *set = NEUTRAL_SET, NEUTRAL;
}
static VkDescriptorSet alloc_set(VkExec *ex, VkDescriptorSetLayout l) {
    (void)ex, (void)l;
    nsets = nsets % (NEUTRAL_SET - 1) + 1;
    memset(&sets[nsets], 0xaa, sizeof sets[0]);
    return nsets;
}
static void put(Data *t, const void *d, uint32_t bytes) { memcpy(t->d, d, bytes), t->n = bytes / sizeof(VkDescSlot); }
static void rec_push_tpl(int fn, VkCommandBuffer cb, VkDescriptorUpdateTemplate tpl, VkPipelineLayout layout, uint32_t s,
                         const void *d, uint32_t bytes) {
    (void)fn, (void)cb, (void)tpl;
    put(&bound[0][s], d, bytes), bound_layout[0][s] = layout, bound_set[0][s] = 0;
    layer_push(layout, s);
}
static void unpack(Data *t, uint32_t n, const VkWriteDescriptorSet *w) {
    t->n = 0;
    for (uint32_t i = 0; i < n; i++)
        for (uint32_t k = 0; k < w[i].descriptorCount; k++) {
            VkDescSlot o = {.w = {0}};
            if (w[i].pBufferInfo) o.buffer = w[i].pBufferInfo[k];
            else if (w[i].pImageInfo) o = ((const VkDescSlot *)w[i].pImageInfo)[k];
            else o.view = w[i].pTexelBufferView[k];
            t->d[t->n++] = o;
        }
}
static void rec_push(int fn, VkCommandBuffer cb, VkPipelineBindPoint bp, VkPipelineLayout layout, uint32_t s, uint32_t n,
                     const VkWriteDescriptorSet *w) {
    (void)fn, (void)cb;
    unpack(&bound[bp][s], n, w), bound_layout[bp][s] = layout, bound_set[bp][s] = 0;
    if (bp == VK_PIPELINE_BIND_POINT_GRAPHICS) layer_push(layout, s);
}
static void update_tpl(VkDevice dev, VkDescriptorSet set, VkDescriptorUpdateTemplate tpl, const void *d) {
    (void)dev;
    put(&sets[set], d, (uint32_t)tpl);
}
static void rec_update_tpl(int fn, VkCommandBuffer cb, VkDevice dev, VkDescriptorSet set, VkDescriptorUpdateTemplate tpl,
                           const void *d, uint32_t bytes) {
    (void)fn, (void)cb;
    assert(bytes == (uint32_t)tpl);
    update_tpl(dev, set, tpl, d);
}
#define vk_pipeline_push_tpl_fn() 0
#define vk_pipeline_push_fn() 0
static void (*update_fn(void))(VkDevice, VkDescriptorSet, VkDescriptorUpdateTemplate, const void *) { return update_tpl; }
#define vk_pipeline_update_tpl_fn() update_fn()
#define rec_update_tpl(fn, ...) rec_update_tpl(0, __VA_ARGS__)
static void vkUpdateDescriptorSets(VkDevice dev, uint32_t n, const VkWriteDescriptorSet *w, uint32_t nc, const void *c) {
    (void)dev, (void)nc, (void)c;
    unpack(&sets[w->dstSet], n, w);
}
static void vkCmdBindDescriptorSets(VkCommandBuffer cb, VkPipelineBindPoint bp, VkPipelineLayout layout, uint32_t s, uint32_t n,
                                    const VkDescriptorSet *set, uint32_t nd, const uint32_t *dyn) {
    (void)cb, (void)nd, (void)dyn;
    assert(n == 1);
    bound[bp][s] = sets[*set], bound_layout[bp][s] = layout, bound_set[bp][s] = *set;
    if (bp == VK_PIPELINE_BIND_POINT_GRAPHICS) layer_given(layout, s), layer.at = layer.at == (int)s ? -1 : layer.at;
}
static int vk_guard_on(void) { return 1; }
static void vk_guard_pushed(VkCommandBuffer cb, VkPipelineBindPoint bp, uint32_t s) { (void)cb, (void)bp, (void)s; }
static void vk_guard_set_hit(VkCommandBuffer cb, VkPipelineBindPoint bp, uint32_t s, VkDescriptorSet set) {
    (void)cb;
    assert(bound_set[bp][s] == set && bound_layout[bp][s]);   // what the replay takes for bound is
}

#include "state.inc"

// ---- the lookups behind a descriptor, each from what bind_sig knows of
static uint64_t mix(uint64_t h, uint64_t v) { return (h ^ v) * 0x9E3779B97F4A7C15ull ^ h >> 29; }
static uint64_t mixn(uint64_t h, const void *p, size_t n) {
    for (size_t i = 0; i < n; i++) h = mix(h, ((const uint8_t *)p)[i]);
    return h;
}
static VkDescriptorBufferInfo ubo_info(VkExec *ex, int st, int slot) {
    made++;
    if (slot == 0) return (VkDescriptorBufferInfo){1, mix(mixn(c0_binst, ex->ssbo[st], sizeof ex->ssbo[st]), (uint64_t)st), 0x800};
    if (slot == 24) return (VkDescriptorBufferInfo){2, mixn(3, ex->c24[st == NVN_STAGE_CS], NVN_C24_BYTES), NVN_C24_BYTES};
    if (slot == 1) return (VkDescriptorBufferInfo){3, ex->prog->serial, 16};
    if (slot < 3 || slot >= 21 || !ex->ubo[st][slot - 3].addr) return (VkDescriptorBufferInfo){9, 0, 64};
    const p_bind_buf *b = &ex->ubo[st][slot - 3];
    count_use(b->addr & 1 ? VK_MCLS_A : VK_MCLS_SCRATCH, VK_MUSE_UBO, b->size);
    if (b->addr % 5 == 0) vk_usnap_join();
    return (VkDescriptorBufferInfo){4 + mem_gen + (split ? 1000 : 0), b->addr, b->size};
}
static VkDescriptorBufferInfo ssbo_info(VkExec *ex, int st, const GfxShaderRes *r, int written) {
    int ubo, slot = ssbo_slot(r, st, &ubo);
    made++;
    uint64_t addr = slot >= 0 ? (ubo ? &ex->ubo[st][slot] : &ex->ssbo[st][slot])->addr : ubo_ptr(ex, st, r);
    if (!addr) return (VkDescriptorBufferInfo){9, 0, 64};
    count_use(addr & 1 ? VK_MCLS_B : VK_MCLS_A, VK_MUSE_SSBO, 100 + addr % 7);
    return (VkDescriptorBufferInfo){5 + mem_gen, addr, 100 + addr % 7};
}
static VkDescriptorBufferInfo support_info(VkExec *ex) {
    made++;
    return (VkDescriptorBufferInfo){6, mixn(1, ex->sup, sizeof ex->sup), 1408};
}
enum { PICTURE = 999 };
static void tex_info(VkExec *ex, const GfxShaderRes *r, uint64_t h, int storage, int separate, VkDescriptorImageInfo *out, int *locked) {
    (void)ex, (void)storage, (void)locked;
    made++;
    if (h == PICTURE) hl_saw = 1;
    *out = (VkDescriptorImageInfo){mix(samp_gen, h) | 1, mix(mix(mix(slots_gen, h), r->type + separate), hidden) | 1, 1 + (int)scene};
}

#include "bind.inc"

// ---- the pipelines
#define N(a) (uint32_t)(sizeof(a) / sizeof *(a))
#define UB(st, set, res) {0, st, GFX_RES_UBO, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, res, set, 0}
#define SB(st, set, res) {0, st, GFX_RES_SSBO, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, res, set, 0}
#define TX(st, set, res) {0, st, GFX_RES_TEX, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, res, set, 0}
#define IM(st, set, res) {0, st, GFX_RES_IMG, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, res, set, 0}
#define VS GFX_STAGE_VS
#define FS GFX_STAGE_FS
#define CS GFX_STAGE_CS
static const GfxShaderRes u[21] = {{.slot = 0}, {.slot = 1}, {.slot = 2}, {.slot = 3}, {.slot = 4}, {.slot = 5}, {.slot = 6},
    {.slot = 7}, {.slot = 8}, {.slot = 9}, {.slot = 10}, {.slot = 11}, {.slot = 12}}, u24 = {.slot = 24};
static const GfxShaderRes tx[8] = {{.slot = 0, .type = 3}, {.slot = 1, .type = 3}, {.slot = 2, .type = 4}, {.slot = 3, .type = 5},
    {.slot = 9, .type = 3}, {.slot = 9, .type = 0x103}, {.slot = 20, .type = 3, .separate = 1}, {.slot = 200, .type = 3}};
static const GfxShaderRes im[2] = {{.slot = 0, .type = 3}, {.slot = 5, .type = 4}};
// storage slot n of a stage lies at c0 + the stage's table + 16 n (handle: words); a pointer read from block 4
static const GfxShaderRes vsb[2] = {{.handle = 0x110 / 4, .flags = 1}, {.handle = (0x110 + 48) / 4}}, ptr = {.cbuf_slot = 7, .handle = 12},
                          fsb = {.handle = (0x210 + 32) / 4}, csb = {.handle = (0x310 + 16) / 4, .flags = 1}, csu = {.handle = (0x210 + 16) / 4};
static const VkPipeBinding b0[] = {{0, VS, VK_PIPE_SUPPORT, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, 0, 0, 0}, UB(VS, 0, &u[0]), UB(VS, 0, &u[3]),
    UB(VS, 0, &u[4]), UB(VS, 0, &u[5]), SB(VS, 0, &vsb[0]), TX(VS, 0, &tx[2]), UB(FS, 1, &u[0]), UB(FS, 1, &u24), UB(FS, 1, &u[3]),
    UB(FS, 1, &u[4]), UB(FS, 1, &u[8]), TX(FS, 1, &tx[0]), TX(FS, 1, &tx[1]), TX(FS, 1, &tx[2]), TX(FS, 1, &tx[3]), TX(FS, 1, &tx[5]), IM(FS, 1, &im[1])};
static const VkPipeBinding b1[] = {{0, VS, VK_PIPE_SUPPORT, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, 0, 0, 0}, UB(VS, 0, &u[0]), UB(VS, 0, &u[5]),
    UB(VS, 0, &u[4]), UB(VS, 0, &u[6]), SB(VS, 0, &vsb[1]), TX(VS, 0, &tx[3]), UB(FS, 1, &u[0]), UB(FS, 1, &u24), UB(FS, 1, &u[5]),
    UB(FS, 1, &u[4]), UB(FS, 1, &u[8]), TX(FS, 1, &tx[4]), TX(FS, 1, &tx[1]), TX(FS, 1, &tx[7]), TX(FS, 1, &tx[3]), TX(FS, 1, &tx[6]), IM(FS, 1, &im[0])};
static const VkPipeBinding b2[] = {UB(VS, 0, &u[1]), UB(VS, 0, &u[3]), {0, VS, GFX_RES_TEX, VK_DESCRIPTOR_TYPE_UNIFORM_TEXEL_BUFFER, 1, &tx[0], 0, 0},
    {0, FS, GFX_RES_UBO, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 3, &u[4], 0, 0}, {0, FS, GFX_RES_TEX, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 4, &tx[0], 0, 0},
    SB(FS, 0, &fsb), UB(FS, 0, &u[2])};
static const VkPipeBinding b3[] = {UB(VS, 0, &u[3]), UB(VS, 0, &u[7]), SB(VS, 0, &ptr), UB(FS, 1, &u[3]), TX(FS, 1, &tx[0])};
static const VkPipeBinding b4[] = {UB(VS, 0, &u[3]), TX(VS, 0, &tx[0])};
static const VkPipeBinding c0[] = {UB(CS, 0, &u[0]), UB(CS, 0, &u[3]), SB(CS, 0, &csb), SB(CS, 0, &csu), TX(CS, 0, &tx[0]), IM(CS, 0, &im[0])};
#define T(n) ((n) * 24)   // a template's handle is the bytes it reads
static const VkPipeInfo infos[] = {
    {.layout = 1, .set_layout = 11, .set_layout1 = 12, .push = 1, .n_sets = 2, .n_bindings = N(b0), .bindings = b0, .tpl = {T(7), T(11)}},
    {.layout = 1, .set_layout = 11, .set_layout1 = 12, .push = 1, .n_sets = 2, .n_bindings = N(b1), .bindings = b1, .tpl = {T(7), T(11)}},
    {.layout = 2, .set_layout = 21, .push = 1, .n_sets = 0, .n_bindings = N(b2), .bindings = b2, .tpl = {T(12)}},
    {.layout = 3, .set_layout = 31, .set_layout1 = 32, .n_sets = 2, .n_bindings = N(b3), .bindings = b3, .tpl = {T(3), T(2)}},
    {.layout = 4, .set_layout = 31, .set_layout1 = 32, .push1 = 1, .n_sets = 2, .n_bindings = N(b4), .bindings = b4, .tpl = {T(2), 0}},
    {.layout = 5, .set_layout = 11, .set_layout1 = 12, .push1 = 1, .n_sets = 2, .n_bindings = N(b0), .bindings = b0},   // no templates
    {.layout = 6, .set_layout = 61, .bind_point = VK_PIPELINE_BIND_POINT_COMPUTE, .n_bindings = N(c0), .bindings = c0, .tpl = {T(6)}},
};
enum { GRAPHICS = 6 };

static uint32_t seed = 1;
static uint32_t rnd(uint32_t n) { return seed = seed * 1664525u + 1013904223u, (seed >> 8) % n; }
static VkExec ex, other;   // other: the state of the chunk the thread recorded before
static const prog_t progs[2] = {{100}, {200}};

// The sets a draw or dispatch leaves against what its state gives, and what it added to the census.
static void check(const VkPipeInfo *info, uint64_t was[VK_MCLS_N][VK_MUSE_N]) {
    uint64_t now[VK_MCLS_N][VK_MUSE_N], m = made;
    uint8_t cd[8];   // fill_binding notes what it counts, also here
    int hl = hl_saw;
    memcpy(cd, RS.cd, sizeof cd);
    memcpy(now, traffic, sizeof now), memcpy(traffic, was, sizeof traffic);
    uint32_t at[2] = {0, 0};
    for (uint32_t i = 0; i < info->n_bindings; i++) {
        const VkPipeBinding *b = &info->bindings[i];
        uint32_t s = info->n_sets == 2 ? b->set : 0;
        static uint8_t keep[MAX_DESC];
        static VkBufferView bv[MAX_DESC];
        VkDescSlot o[8];
        memset(o, 0, sizeof o);
        fill_binding(&ex, b, o, 0, 0, keep, NULL, 0, bv);
        for (int k = 0; k < b->count; k++, at[s]++)
            if (memcmp(&bound[info->bind_point][s].d[at[s]], &o[k], sizeof o[k]))
                rt_fatal("set %u descriptor %u of layout %d is not what the state gives", s, at[s], (int)info->layout);
    }
    for (uint32_t s = 0; s < 2; s++)
        assert(!at[s] || (bound[info->bind_point][s].n == at[s] && bound_layout[info->bind_point][s] == info->layout));
    for (int c = 0; c < VK_MCLS_N; c++)
        for (int m_ = 0; m_ < VK_MUSE_N; m_++)
            if (now[c][m_] != traffic[c][m_])
                rt_fatal("the census counted %d bytes too many of class %d, use %d", (int)(now[c][m_] - traffic[c][m_]), c, m_);
    made = m, hl_saw = hl;
    memcpy(RS.cd, cd, sizeof cd);
}

int main(int argc, char **argv) {
    static DrawDS ds;
    static DrawRS rs;
    static DrawBRA bra;
    dtl_ds = &ds, dtl_rs = &rs, dtl_bra = &bra, rs.on = -1;
    mode = argv[1], push_keep = argc < 3 || strcmp(argv[2], "push");
    int hide = argc > 2 && !strcmp(argv[2], "hidden");
    meet = argc > 2 && !strcmp(argv[2], "meet");
    ctx.validation = meet || (argc > 2 && !strcmp(argv[2], "layer"));
    uint64_t kept = 0, said = 0;
    for (int i = 0; i < 4; i++) ex.sup[i] = 1;
    const VkPipeInfo *info = &infos[0];
    for (int n = 0; n < 200000; n++) {
        if (rnd(100) < 25) info = &infos[rnd(GRAPHICS)], ex.prog = &progs[rnd(2)];
        if (!ex.prog) ex.prog = &progs[0];
        int st = rnd(2) ? NVN_STAGE_VS : rnd(8) ? NVN_STAGE_FS : NVN_STAGE_CS;
        if (rnd(10) < 9)   // most draws change a uniform block or two
            for (uint32_t k = 1 + rnd(3); k; k--) bind_gen++, ex.ubo[rnd(2)][rnd(6)] = (p_bind_buf){0, 0, rnd(9) ? 1 + rnd(4000) : 0, 16 + rnd(3)};
        if (rnd(100) < 5) bind_gen++, ex.ssbo[st][rnd(4)] = (p_bind_buf){0, 0, 1 + rnd(900), 64};
        if (rnd(100) < 12) bind_gen++, ex.tex[st][rnd(10)] = rnd(150) ? 1 + rnd(50) : PICTURE;
        if (rnd(100) < 4) bind_gen++, ex.img[st][rnd(6)] = 1 + rnd(50);
        if (rnd(100) < 4) bind_gen++, ex.c24[st == NVN_STAGE_CS][rnd(NVN_C24_BYTES)]++;
        if (rnd(100) < 3) ex.sup[rnd(4)] = (float)rnd(3);
        if (rnd(100) < 3) c0_binst = rnd(3);
        if (rnd(100) < 2) scene ^= 1;
        if (rnd(100) < 3) block[rnd(4096)] = rnd(1000);
        if (rnd(100) < 1) slots_gen++;
        if (rnd(100) < 1) samp_gen++;
        if (rnd(100) < 1) mem_gen++;
        if (rnd(100) < 1) {   // another command buffer, half the time of a chunk whose slots no bind op brought
            vk_exec_draw_new_cb(), memset(bound, 0x55, sizeof bound), memset(bound_layout, 0, sizeof bound_layout);
            layer_reset();
            if (rnd(2)) {
                VkExec was = ex;
                ex = other, other = was;
                if (!ex.prog) ex.prog = was.prog;
            }
        }
        if (rnd(100) < 10) {   // two materials in turn: what the other chunk's last draw had
            int k = rnd(10);
            bind_gen++, ex.tex[st][k] = other.tex[st][k];
        }
        if (*mode == 'c' && rnd(100) < 1) split = 1, usnap_gen++;   // a submission; its two copies of a block are alike
        if (hide && n > 1000)   // an input the signature knows nothing of, in draws that change a block too
            hidden = n, bind_gen++, ex.ubo[0][0].addr = ex.ubo[0][1].addr = 1 + (uint64_t)n;
        uint64_t was[VK_MCLS_N][VK_MUSE_N];
        if (rnd(100) < 5) {
            memcpy(was, traffic, sizeof was);
            bind_resources(&ex, &infos[GRAPHICS]);
            check(&infos[GRAPHICS], was);
        }
        memcpy(was, traffic, sizeof was);
        uint64_t skipped = BS.bind_skip;
        hl_saw = 0;
        bind_resources(&ex, info);
        check(info, was);
        int picture = 0;
        for (uint32_t i = 0; i < info->n_bindings; i++) {
            const VkPipeBinding *b = &info->bindings[i];
            if (b->kind == GFX_RES_TEX && b->type == VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER)
                for (int k = 0; k < b->count; k++)
                    picture |= b->res->slot + k < 128 && ex.tex[nvn_stage_of(b->stage)][b->res->slot + k] == PICTURE;
        }
        if (BS.bind_skip == skipped || *mode == 'c') assert(hl_saw == picture), said += (uint64_t)picture;
        kept += BS.bind_skip != skipped;
    }
    assert(ctx.validation ? neutral_binds > 10000 : !neutral_binds);
    printf("ok %llu %llu %llu %llu\n", (unsigned long long)made, (unsigned long long)kept, (unsigned long long)BS.bind_some,
           (unsigned long long)said);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    f = lambda head: srccut.function(SOURCE, head)  # noqa: E731
    state = srccut.between(SOURCE, "#define MAX_BINDINGS 128", "_Thread_local uint32_t c0_dim[3]")
    state += f("static int nvn_stage_of(") + f("static void count_use(") + f("static void count_sets(")
    state += srccut.function(HEADER, "static inline int c0_ssbo_base(") + f("static int ssbo_slot(") + f("static int ubo_ptr_res(")
    bind = f("static int push_skip_on(") + f("static int bind_skip_on(")
    bind += srccut.between(SOURCE, "typedef struct { RsRange r[MAX_DESC];", "// MKW_BIND_XF: the draw's inputs as one key")
    bind += f("static void write_set(")
    bind += srccut.between(SOURCE, "static _Thread_local uint64_t br_t;", "typedef struct { const VkPipeInfo *info; uint32_t s;")
    bind += srccut.between(SOURCE, "// The descriptors of binding b into o", "// MKW_SEG: a hit's draw resolves what its rows hold")
    bind += srccut.function(DRAW, "void vk_exec_draw_new_cb(")
    return srccut.build(tmp_path_factory.mktemp("changed"), HARNESS, {"state.inc": state, "bind.inc": bind},
                        flags=("-std=gnu11", "-O1", "-Wall", "-Werror"))


def counts(exe: Path, *args: str) -> list[int]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0 and r.stdout.startswith("ok "), r.stdout[-300:] + r.stderr[-300:]
    return [int(x) for x in r.stdout.split()[1:]]


def test_every_draws_sets_hold_what_its_state_gives(exe: Path) -> None:
    whole, _, none, said = counts(exe, "0")
    made, kept, some, told = counts(exe, "1")
    assert none == 0 and kept > 50000 and some > 40000
    assert made < whole * 0.55
    assert told > 1000 and said >= told


def test_without_the_push_memo_only_pipelines_without_a_push_set_are_kept(exe: Path) -> None:
    _, kept, some, _ = counts(exe, "1", "push")
    assert kept < 45000 and some < 20000   # two pipelines in six have no push set, or an empty one


@pytest.mark.parametrize("ids", ["layer", "meet"])
def test_the_validation_layer_makes_a_push_set_for_every_layout(exe: Path, ids: str) -> None:
    counts(exe, "1", ids)


def test_check_finds_a_descriptor_that_changed_with_the_same_inputs(exe: Path) -> None:
    _, kept, some, _ = counts(exe, "check")
    assert kept > 50000 and some > 60000
    r = srccut.run(exe, "check", "hidden")
    assert r.returncode == 9 and "gets another descriptor from the inputs of the previous draw" in r.stdout, r.stdout[-300:]
