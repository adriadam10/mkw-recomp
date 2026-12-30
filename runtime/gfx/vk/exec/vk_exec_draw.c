// Draws, binds and dispatches of the Vulkan op-stream replay: the strong
// vk_exec_op_draw (vk_exec_ops.c) behind vk_exec.c's weak hook. The bind ops fill the VkExec slots; a draw opens the pass, resolves the
// bound program to its prepared shaders (a vertex shader's integer inputs come from the bound attribute formats), asks
// vk_pipeline.c for the pipeline, pushes (or allocates) set 0 as VkPipeInfo.bindings says and records the dynamic
// state, vertex and index buffers and the draw. A dispatch ends the pass and does the same for the compute shader.
// UPDATE_UB is a buffer copy from transient memory between full barriers.
//
// This file resolves programs to shaders, finds feedback loops and prepares each draw; the other parts are listed in
// vk_draw_internal.h. Nothing here locks: it runs on the submitting thread under vk_sync_submit's lock.
//
// Provenance: the op semantics (bind ops, program and slot conventions, draw and dispatch flow, vertex streams with a
// zeroed buffer for unbound ones) follow MacNativeGames games/totk/third_party/d2r_gfx/gfx/nvn/nvn_mtl.m:7409-7460,
// 9365-9488, 9489-9921, 10013-10079 @ b75be8cf (MIT, Copyright (c) 2026 jhaizhou); the uniform-buffer spans, texture and
// sampler descriptor lookups and the dispatch flow follow LAS Recomp runtime/nvn/vulkan/exec.c:1851-1908, 2300-2516
// @ da35b83a (MIT, Copyright (c) 2026 Peiikai). The support buffer layout is Ryujinx's SupportBuffer.cs (MIT).
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "nvn_hmap.h"
#include "tex.h"
#include "vk_temporal.h"
#include "vk.h"
#include "vk_draw_internal.h"
#include "vk_exec.h"
#include "vk_stereo.h"
#include "vk_passhz.h"
#include "vk_reuse.h"
#include "vk_seg.h"
#include "platform/platform.h"

#define ONESHOT_WAIT_MS 30000u   // prepare_draw: how long a one-shot draw waits for its pipeline before it is skipped

void warn_once(int key, const char *fmt, ...) {
    static volatile int32_t seen[W_COUNT];
    // read first: called on every draw of some skipped states, the exchange alone wrote the shared line each time
    if (__atomic_load_n(&seen[key], __ATOMIC_RELAXED) || __atomic_exchange_n(&seen[key], 1, __ATOMIC_RELAXED)) return;
    char msg[256];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(msg, sizeof msg, fmt, ap);
    va_end(ap);
    rt_log("vk: %s (logged once)", msg);
}

// ---- the recording thread's state
// What belongs to the command buffer a thread records (bound pipeline and sets, memos of the last draw, the inline
// updates seen) lives per thread: MKW_REPLAY_PAR records one submission's chunks on several threads (vk_exec_par.c).
// The large blocks are allocated on a thread's first recording (vk_exec_draw_thread), not as _Thread_local storage,
// which every thread of the process would carry: B, DS, RS, UPD, SM, PM and BRA name this thread's, each through a
// pointer set there.

_Thread_local DrawB *dtl_b;
_Thread_local int pd_on;

void vk_exec_draw_new_cb(void) {
    vk_exec_draw_thread();
    ph_new_cb();
    memset(&B, 0, sizeof B);
    bind_gen++;   // the state may be another chunk's or queue's, which no bind op of this thread's brought (bind_sig)
}

// What is bound is not known any more (MKW_REUSE emitted packets of its own); the memos of this command buffer's
// transient buffers (c0, support) still hold.
void vk_exec_draw_forget(void) {
    vk_exec_draw_thread();
    B.pipe[0] = B.pipe[1] = VK_NULL_HANDLE;
    B.st_valid = B.dyn_valid = B.vb_valid = B.res_valid = 0;
    B.ds_layout = VK_NULL_HANDLE;
    B.ds_bound[0] = B.ds_bound[1] = VK_NULL_HANDLE;
    B.ds_pushed[0] = B.ds_pushed[1] = 0;
}

// ---- program to shaders

// (program, stage, answers) -> shader, 4-way set-associative, most recently used first. A miss costs a SHA-256 of the
// whole shader code (gfx_shader.c req_init), slow on CPUs without SHA instructions: a field frame looks up ~3000 and
// the 2048-slot direct-mapped table this replaced missed 3% of them on conflicts.
#define SHADER_SETS 2048
#define SHADER_WAYS 4
typedef struct { uint64_t serial; int stage; int used; GfxShaderAnswers a; const GfxShader *s; } ShaderEnt;
static _Thread_local ShaderEnt (*shader_tab)[SHADER_WAYS];   // per recording thread (vk_exec_draw_thread)

// The shader of p that serves each NVN stage 0-7 (6 task, 7 mesh), as its place in p->sd, -1 none. NVN2 (MKW) keeps the
// stage in the control block (nvn2.c). This read NVN1's control +0x714, past the 0xd8-byte NVN2 control: stages from
// garbage (run55: draws skipped as "no vertex stage", pipelines with a "stage mismatch").
static void stages_of(const prog_t *p, int8_t idx[8]) {
    memset(idx, -1, 8);
    for (uint32_t i = 0; i < p->nstage && i < 6; i++) {   // prog_t keeps 6 shaders
        if (!p->sd[i].control || !p->sd[i].data) continue;
        int st = nvn2_program_stage(p->sd[i].control, (const uint8_t *)(uintptr_t)p->sd[i].data);
        if (st >= 0 && st < 8 && idx[st] < 0) idx[st] = (int8_t)i;
    }
}

// stages_of per program serial (new at every nvnProgramSetShaders): it reads a word of every shader's control block,
// cold guest cache lines, and a draw asks two or more times. The four programs of a set are one cache line, the last
// one entered in front. The table before this one had 512 places for one program each, so the programs of a race frame
// kept pushing each other out: 0.22 ms of the replay thread a frame went into finding their shaders again (a 1.9.0 race
// at 60 fps on 4 processors, 30/12/2026).
#define STAGEM_SETS 512
#define STAGEM_WAYS 4
typedef struct { uint64_t serial; int8_t idx[8]; } StageM;
_Static_assert(sizeof(StageM) * STAGEM_WAYS == 64, "a set of programs is one cache line");
static _Thread_local StageM (*stagem)[STAGEM_WAYS];   // STAGEM_SETS per recording thread (vk_exec_draw_thread)

int find_stage(const prog_t *p, int nvn_stage, const uint8_t **ctl, const uint8_t **code) {
    if ((unsigned)nvn_stage >= 8) return 0;
    int8_t now[8];
    const int8_t *idx = now;
    if (!p->serial) {   // released: nothing names what it holds
        stages_of(p, now);
    } else {
        StageM *set = stagem[p->serial * 0x9E3779B97F4A7C15ull >> 55];
        int w = 0;
        while (w < STAGEM_WAYS && set[w].serial != p->serial) w++;
        if (w == STAGEM_WAYS) {
            memmove(&set[1], &set[0], (STAGEM_WAYS - 1) * sizeof *set);
            set[w = 0].serial = p->serial;
            stages_of(p, set[0].idx);
            uint32_t present = 0;
            for (int s = 0; s < 8; s++) present |= (uint32_t)(set[0].idx[s] >= 0) << s;
            nvn_progw_present(p->serial, present);   // MKW_EARLY_SUBMASK (nvn_subw.c)
        }
        idx = set[w].idx;
    }
    int i = idx[nvn_stage];
    if (i < 0) return 0;
    *ctl = p->sd[i].control, *code = (const uint8_t *)(uintptr_t)p->sd[i].data;
    return 1;
}

// Which TEX/IMG bindings of a compute program have an integer-format view bound: the translator reads them as float
// and takes the bits (floatBitsToUint), as SM86 does; in Vulkan a float image over an integer view is undefined
// (format-07753): AMD and NVIDIA return the bits, Intel Arc drew the race black (issue #64). Array and buffer
// bindings are left as they are. MKW_INT_IMAGES=0 keeps the float images (to compare). s: the program's base shader.
static void cs_answers(VkExec *ex, const GfxShader *s, GfxShaderAnswers *a) {
    static int on = -1;
    if (on < 0) on = !cfg_get("MKW_INT_IMAGES") || strcmp(cfg_get("MKW_INT_IMAGES"), "0") != 0;
    if (!on) return;
    for (int img = 0; s && img < 2; img++) {
        const GfxShaderRes *res;
        int n = gfx_shader_resources(s, img ? GFX_RES_IMG : GFX_RES_TEX, &res);
        for (int i = 0; i < n; i++) {
            const GfxShaderRes *r = &res[i];
            if (r->count > 1 || r->binding >= 64 || r->slot < 0 || (r->type & 0xff) == 2) continue;
            uint64_t h = img ? (r->slot < 32 ? ex->img[NVN_STAGE_CS][r->slot] : 0)
                             : (r->slot < 128 ? ex->tex[NVN_STAGE_CS][r->slot] : 0);
            int t = vk_exec_res_numeric(h, r, img);
            if (t == GFX_TYPE_UINT) a->img_uint |= 1ull << r->binding;
            else if (t == GFX_TYPE_SINT) a->img_sint |= 1ull << r->binding;
        }
    }
}

// The shader of stage st of the bound program for the answers a, from this thread's table: gfx_shader_get keys the
// program by hashing its whole code, too slow for every draw and dispatch.
static const GfxShader *cached_shader(VkExec *ex, int st, const uint8_t *ctl, const uint8_t *code, const GfxShaderAnswers *a0) {
    GfxShaderAnswers a = *a0;
    uint64_t serial = ex->prog->serial;
    ShaderEnt *set = NULL;
    if (serial) {
        uint64_t h = (serial * 0x9E3779B97F4A7C15ull ^ (uint64_t)st) ^ nvn_hm_hash(&a, sizeof a);   // a is zero-padded
        set = shader_tab[(h ^ h >> 29) & (SHADER_SETS - 1)];
        for (int w = 0; w < SHADER_WAYS && set[w].used; w++) {
            ShaderEnt *e = &set[w];
            if (e->serial != serial || e->stage != st || memcmp(&e->a, &a, sizeof a)) continue;
            if (w) {   // to the front
                ShaderEnt hit = *e;
                memmove(&set[1], &set[0], w * sizeof *set);
                set[0] = hit;
            }
            return set[0].s;
        }
    }
    const GfxShader *s = gfx_shader_get(ctl, code, &a);
    if (serial) nvn_progw_stage(serial, st, s ? vk_exec_ssbo_wbits(s, st) : 0);   // MKW_EARLY_SUBMASK (nvn_subw.c)
    if (!s) warn_once(W_SHADER, "a stage %d shader of program %llu has no prepared SPIR-V: draws with it are skipped", st,
                      (unsigned long long)serial);
    // in front, the least recently used way drops out. A program without prepared SPIR-V is kept too (s NULL): each of
    // its draws hashed its code and looked for the file again: 4.9 us each on the replay thread (a capture replayed
    // with a tenth of the programs removed, 11/11/2026), and a run with 19 programs missing did it 4 000 times a frame
    // (fg3, 11/11/2026)
    if (set) {
        memmove(&set[1], &set[0], (SHADER_WAYS - 1) * sizeof *set);
        set[0] = (ShaderEnt){.serial = serial, .stage = st, .used = 1, .a = a, .s = s};
    }
    return s;
}

// *present: the program has this stage. Returns NULL when it has not or it has no prepared SPIR-V.
const GfxShader *shader_for(VkExec *ex, int st, int *present) {
    const uint8_t *ctl, *code;
    *present = 0;
    if (!ex->prog || !find_stage(ex->prog, st, &ctl, &code)) return NULL;
    *present = 1;
    // the vertex stage's attribute types pick its integer-input variant (gfx_shader.c), the fragment stage's target
    // formats its integer-output variant, the compute stage's bound image formats its integer-image variant, read
    // from the base shader's resources; other stages have none
    GfxShaderAnswers a = {0};
    if (st == NVN_STAGE_VS) vk_pipeline_answers(&ex->pipe, GFX_STAGE_VS, &a);
    else if (st == NVN_STAGE_FS) vk_pipeline_answers(&ex->pipe, GFX_STAGE_FS, &a);
    else if (st == NVN_STAGE_CS) {
        const GfxShader *base = cached_shader(ex, st, ctl, code, &a);
        cs_answers(ex, base, &a);
        if (!(a.img_uint | a.img_sint)) return base;
    }
    return cached_shader(ex, st, ctl, code, &a);
}

// The values the GPU reads for s's fixed-address constant words idx[0..n) (all words when idx is NULL) in this draw
// (vk_spec.c), as ubo_info binds them: bank 1 from the program's own constants, banks 3-20 from the submission's
// uniform snapshot. Other banks, words past the bound range and bindings served from live memory are unknown.
typedef struct { VkExec *ex; const GfxShader *s; int st; } SpecCtx;

static void spec_read(void *ctx, const uint32_t *idx, int n, uint32_t *val, uint8_t *known) {
    const SpecCtx *c = ctx;
    VkExec *ex = c->ex;
    const uint32_t *w;
    gfx_shader_spec(c->s, &w);
    if (!__atomic_load_n(&LIM.ubo_max, __ATOMIC_ACQUIRE)) limits_init();
    const uint8_t *base[21];
    uint64_t len[21];
    uint32_t looked = 0;
    for (int j = 0; j < n; j++) {
        uint32_t word = w[idx ? idx[j] : (uint32_t)j], bank = word >> 16, byte = word & 0xffff;
        known[j] = 0;
        if (bank >= 21 || bank == 0 || bank == 2) continue;
        if (!(looked >> bank & 1)) {
            looked |= 1u << bank, base[bank] = NULL, len[bank] = 0;
            if (bank == 1 && ex->prog) {
                const uint8_t *ctl, *code;
                uint32_t c1_size, c1, total;
                if (find_stage(ex->prog, c->st, &ctl, &code)) {
                    memcpy(&c1_size, ctl + 0x3c, 4), memcpy(&c1, ctl + 0x40, 4), memcpy(&total, ctl + 0x44, 4);
                    if (c1_size && c1 < total && c1_size <= total - c1) base[1] = code + c1, len[1] = c1_size;
                }
            } else if (bank >= 3) {
                const p_bind_buf *b = &ex->ubo[c->st][bank - 3];
                uint64_t sz = b->size < LIM.ubo_max ? b->size : LIM.ubo_max;
                if (sz && (base[bank] = vk_usnap_peek(b->addr, sz, LIM.ubo_align))) len[bank] = sz;
            }
        }
        if (base[bank] && byte + 4 <= len[bank]) memcpy(&val[j], base[bank] + byte, 4), known[j] = 1;
    }
}

void spec_census(VkExec *ex, const GfxShader *s, int st) {
    static uint32_t val[4096];
    static uint8_t known[4096];
    const uint32_t *w;
    int n = s ? gfx_shader_spec(s, &w) : 0;
    if (!s || gfx_shader_mesh_kind(s) != GFX_MESH_NONE || n > 4096) return;
    SpecCtx c = {ex, s, st};
    spec_read(&c, NULL, n, val, known);
    vk_spec_observe(s, val, known);
}

// MKW_SPEC: s or its specialized variant (vk_spec.c).
static const GfxShader *spec_pick(VkExec *ex, const GfxShader *s, int st) {
    if (!s || gfx_shader_mesh_kind(s) != GFX_MESH_NONE) return s;
    SpecCtx c = {ex, s, st};
    return vk_spec_pick(s, __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED), spec_read, &c);
}

// ---- feedback loops (maxwell.md 1.9, vk.h VkCtx.feedback)
// TotK's G-buffer and terrain shaders sample targets of the pass that renders them, at their own pixel, after earlier
// draws of the pass wrote them (albedo, normals, R32F linear depth). Maxwell reads see those writes; in Vulkan the read
// is undefined without a barrier, and on the RX 9070 it showed as dark screen-aligned blocks on the island ground
// and hid Tulin's sage spirit. Before a draw whose fragment shader samples an attachment of
// the open pass that a draw or clear of the pass wrote since the pass began or the last barrier:
// - VK_FEEDBACK_LAYOUT: the image is learned (VkTexImage.fb_learned; it has the feedback usage since its creation), the
//   pass restarts once with it in ATTACHMENT_FEEDBACK_LOOP_OPTIMAL_EXT, and from then on its passes attach it in that
//   layout, its descriptors carry that layout, the draws that sample it use a pipeline with the feedback flag
//   (VkPipeState.feedback) and a by-region barrier precedes such a draw.
// - VK_FEEDBACK_RESTART: the pass ends and restarts behind the full barrier (vk_exec_pass_begin).

// The image and the levels [l0, l1) and layers [a0, a1) a texture's view covers.
typedef PhRange SubRange;   // vk_passhz.h

static SubRange sub_of(const VkTexImage *img, const view_t *v, int hv) {
    SubRange r = {img->image, 0, img->levels, 0, img->layers, img->bound};
    if (hv && v->set_levels) r.l0 = v->base_level, r.l1 = v->base_level + (v->nlevels ? v->nlevels : img->levels);
    if (hv && v->set_layers) r.a0 = v->min_layer, r.a1 = v->min_layer + (v->nlayers ? v->nlayers : img->layers);
    return r;
}

// Attachment slots of the open pass (bit 8 depth) whose subresource r covers.
static uint32_t attached_as(const VkExec *ex, const SubRange *r) {
    uint32_t m = 0;
    if (!r->image) return 0;
    for (uint32_t i = 0; i < 9; i++) {
        const VkExecTarget *t = i < 8 ? &ex->color[i] : &ex->depth;
        if ((i < 8 && i >= ex->pass_ncolor) || t->image != r->image) continue;
        if (t->level < r->l0 || t->level >= r->l1) continue;
        if (!t->is3d && (t->base_layer + t->layers <= r->a0 || t->base_layer >= r->a1)) continue;
        m |= 1u << i;
    }
    return m;
}

// The subresource a texture slot samples, per texture id (bits 0..19 of the handle; the sampler in the upper bits
// does not affect the sampled subresource), kept while its slot resolves the same (slot_still), and the ph_period in
// which it was noted for the passes to come (ph_sample). Direct-mapped, an entry a cache line.
#define FM_N 2048
#define FM_SHIFT 53
typedef struct { _Alignas(64) uint64_t tok; uint64_t noted; uint32_t id, gen; SubRange r; } FeedMemo;
_Static_assert(sizeof(FeedMemo) == 64, "a feedback memo entry is one cache line");
static _Thread_local FeedMemo *FM;   // FM_N per recording thread (vk_exec_draw_thread): its hits are read without a lock

// One lookup per texture lock: held over a draw's whole scan, the game's vk_texture_register waited for it (wlp2c,
// Windows: 54 ms per s of race, the scan holding it 71).
static SubRange sampled_sub(uint64_t h) {
    view_t v;
    int hv;
    const VkTexImage *img = NULL;
    vk_texture_lock_shared();
    int hit = vk_texture_by_id_shared((int)(h & 0xfffff), &v, &hv, &img);
    SubRange r = hit && img ? sub_of(img, &v, hv) : (SubRange){0};
    vk_texture_unlock_shared();
    if (hit) return r;
    vk_texture_lock();
    img = vk_texture_by_id_locked((int)(h & 0xfffff), &v, &hv);
    r = img ? sub_of(img, &v, hv) : (SubRange){0};
    vk_texture_unlock();
    return r;
}

// The memo's entry for handle h, looked up now unless its slot still resolves the same at slot generation gen.
static FeedMemo *range_of(uint64_t h, uint32_t gen) {
    uint32_t id = (uint32_t)(h & 0xfffff);
    FeedMemo *f = &FM[((uint64_t)id * 0x9E3779B97F4A7C15ull) >> FM_SHIFT];
    int memo = td_mode();
    if (memo && f->tok && f->id == id && slot_still(&f->gen, f->tok, h, gen)) {
        SubRange c;
        if (memo == 2 && (c = sampled_sub(h), memcmp(&c, &f->r, sizeof c)))
            rt_fatal("vk_exec: feedback memo of handle %#llx differs from a lookup", (unsigned long long)h);
        return f;
    }
    uint64_t tok = token_of(h);   // before the lookup; 0: the next one looks it up again
    *f = (FeedMemo){.tok = tok, .id = id, .gen = gen, .r = sampled_sub(h)};
    return f;
}

// Attachments of the open pass the fragment shader fs samples; kept while the shader, the FS texture bindings and the
// pass stay the same.
static uint32_t feedback_scan(VkExec *ex, const GfxShader *fs) {
    if (ex->fb_fs == fs && ex->fb_serial == ex->fs_tex_serial && ex->fb_pass == ex->pass_serial) return ex->fb_sampled;
    uint32_t nc = ex->pass_ncolor;
    VkImage dimg = ex->depth.image;
    if (!nc && !dimg) {
        ex->fb_fs = fs, ex->fb_serial = ex->fs_tex_serial, ex->fb_pass = ex->pass_serial, ex->fb_sampled = 0;
        return 0;
    }
    VkImage cimg[8];
    for (uint32_t i = 0; i < nc; i++) cimg[i] = ex->color[i].image;
    const GfxShaderRes *res;
    int n = gfx_shader_resources(fs, GFX_RES_TEX, &res);
    uint32_t m = 0, gen = vk_texture_slots_gen();   // before any lookup
    for (int r = 0; r < n; r++)
        for (int k = 0; k < (res[r].count ? res[r].count : 1); k++) {
            int slot = res[r].slot + k;
            uint64_t h = slot >= 0 && slot < 128 ? ex->tex[NVN_STAGE_FS][slot] : 0;
            if (!h) continue;
            const SubRange *sr = &range_of(h, gen)->r;
            if (!sr->image) continue;
            int hit = sr->image == dimg;
            if (!hit)
                for (uint32_t i = 0; i < nc; i++)
                    if (cimg[i] == sr->image) { hit = 1; break; }
            if (hit) m |= attached_as(ex, sr);
        }
    ex->fb_fs = fs, ex->fb_serial = ex->fs_tex_serial, ex->fb_pass = ex->pass_serial, ex->fb_sampled = m;
    return m;
}

// MKW_PASS_HAZARDS: 1 when a texture the draw's shader s (stage st) samples was rendered without a barrier since.
static int ph_textures(VkExec *ex, const GfxShader *s, int st) {
    const GfxShaderRes *res;
    int n = gfx_shader_resources(s, GFX_RES_TEX, &res), hit = 0, check = td_mode() == 2;
    uint32_t gen = vk_texture_slots_gen();
    for (int r = 0; r < n; r++)
        for (int k = 0; k < (res[r].count ? res[r].count : 1); k++) {
            int slot = res[r].slot + k;
            uint64_t h = slot >= 0 && slot < 128 ? ex->tex[st][slot] : 0;
            if (!h) continue;
            FeedMemo *f = range_of(h, gen);
            int known = f->noted == ph_period;
            if (known && !check) continue;
            int met = ph_sample(&f->r, &f->noted);
            if (known && met) rt_fatal("vk_exec: the texture of handle %#llx, noted since the last barrier, was written",
                                       (unsigned long long)h);
            hit |= met;
        }
    if (gfx_shader_resources(s, GFX_RES_IMG, &res)) hit |= ph_stores();
    n = gfx_shader_resources(s, GFX_RES_SSBO, &res);
    for (int r = 0; r < n; r++)
        if (res[r].flags & 1) hit |= ph_stores();
    return hit;
}

// The draw against the open pass's missing barrier; memo: the same shaders and texture bindings as the last draw checked
// in this pass.
static void ph_draw(VkExec *ex, const GfxShader *vs, const GfxShader *fs, const GfxShader *msh) {
    static _Thread_local struct { const GfxShader *vs, *fs, *msh; uint32_t serial, pass, gen; } m;
    if (!ex->in_pass) return;
    if (m.vs == vs && m.fs == fs && m.msh == msh && m.serial == ex->tex_serial && m.pass == ex->pass_serial &&
        m.gen == ph_gen)
        return;
    for (int round = 0; round < 2; round++) {
        int hit = vs ? ph_textures(ex, vs, NVN_STAGE_VS) : 0;
        if (fs) hit |= ph_textures(ex, fs, NVN_STAGE_FS);
        if (msh) hit |= ph_stores();   // its own stages' textures are not followed: a barrier before and after
        if (!hit || !ph_conflict()) break;
        vk_exec_pass_end(ex);
        vk_exec_pass_begin(ex);   // behind the barrier; the textures are noted again after it
    }
    ph_drew();
    m.vs = vs, m.fs = fs, m.msh = msh, m.serial = ex->tex_serial, m.pass = ex->pass_serial, m.gen = ph_gen;
}

// Before the pipeline lookup of a draw with fragment shader fs: learns and restarts as the mode says. Returns the
// sampled attachments in the feedback layout (the pipeline's feedback flag and feedback_barrier).
static uint32_t feedback_prepare(VkExec *ex, const GfxShader *fs) {
    int mode = vk_ctx()->feedback;
    if (mode == VK_FEEDBACK_OFF || !fs || !ex->in_pass) return 0;
    // No attachment written since the last barrier (!fb_dirty), none in the feedback layout (!fbl_mask), and depth not
    // in the optimal layout (!dopt_img): every check below is a no-op and the return is 0, so skip feedback_scan().
    if (!ex->fb_dirty && !ex->fbl_mask && !ex->dopt_img) return 0;
    uint32_t m = feedback_scan(ex, fs);
    if ((m >> 8 & 1) && ex->dopt_img && ex->dopt_img == ex->depth.image) {
        // The depth target in the optimal layout (VkCtx.depth_layout), sampled: its descriptor says GENERAL. Its passes
        // attach it in GENERAL from now on, and this one restarts so.
        ((VkTexImage *)ex->depth.img)->depth_sampled = 1;
        vk_exec_pass_end(ex);
        vk_exec_pass_begin(ex);
        vk_exec_frame.dopt_restarts++;
        m = feedback_scan(ex, fs);
    }
    uint32_t d = m & ex->fb_dirty;
    if (d) vk_exec_frame.fb_draws++;
    if (d & ~(mode == VK_FEEDBACK_LAYOUT ? ex->fbl_mask : 0)) {
        if (mode == VK_FEEDBACK_LAYOUT)
            for (uint32_t i = 0; i < 9; i++) {
                const VkExecTarget *t = i < 8 ? &ex->color[i] : &ex->depth;
                if ((d >> i & 1) && t->img && t->img->fb_usage) ((VkTexImage *)t->img)->fb_learned = 1;
            }
        vk_exec_pass_end(ex);
        vk_exec_pass_begin(ex);   // learned targets now in the feedback layout; the full barrier cleared fb_dirty
        vk_exec_frame.fb_restarts++;
    }
    return mode == VK_FEEDBACK_LAYOUT ? m & ex->fbl_mask : 0;
}

// MKW_PIPE_SKIP: which draws are skipped, rather than waited for, while their shaders or pipeline build.
// strict (0): only draws whose pass targets were all rendered in the last frames (RECENT_FRAMES); a pass with a target
//   that was not counts as one-shot and waits.
// any (1): also draws in a pass with at least one target rendered in the last frames (a per-frame depth
//   buffer or g-buffer with a colour target the frame before did not use: half-resolution effect buffers in fights).
//   Passes with none (volumes, LUTs, shadow layers seen for the first time) still wait.
// fullscreen (2, default): as any, and full-screen draws into such passes are skipped instead of waiting from their
//   budget. A full-screen pass whose stage libraries are cold in the driver cache took 86 ms on average (up to 194 ms)
//   in a fight on an RX 9070: three frames in a row each spent the 50 ms budget, and some of the draws were skipped
//   after all. Skipping costs the pass for the frames until the pipeline is ready.
static int pipe_skip_mode(void) {
    static int mode = -1;
    if (mode < 0) {
        const char *e = cfg_value("MKW_PIPE_SKIP");
        mode = !strcmp(e, "strict") || !strcmp(e, "0") ? 0 : !strcmp(e, "fullscreen") || !strcmp(e, "2") ? 2 : 1;
        static const char *const what[3] = {"only draws into per-frame passes (MKW_PIPE_SKIP=strict)",
                                            "draws into passes with a target the previous frame rendered",
                                            "those and full-screen draws (MKW_PIPE_SKIP=fullscreen)"};
        rt_log("vk_exec: draws skipped while their pipeline builds: %s", what[mode]);
    }
    return mode;
}

// MKW_SKIP_PROGRAMS=<hex>[,<hex>...] (diagnosis): draws whose vertex or fragment program key (the 64 hex digits of
// the breadcrumb and "last programs" lines) starts with one of these are left out, each one logged the first time.
// Why: issue #22's NVIDIA faults ("instruction pointer invalid") were each narrowed to one program by skipping it on a
// reporter's debug branch (c74a0d4e at Star High Sundae, 1c7a765b in the Shell Cup); in the release every reporter can.
#define SKIP_PROGS 16
static struct { int n; uint8_t key[SKIP_PROGS][32]; uint8_t len[SKIP_PROGS]; int logged[SKIP_PROGS]; } SP = {.n = -1};
static int hexval(char c) { return c >= '0' && c <= '9' ? c - '0' : (c | 32) >= 'a' && (c | 32) <= 'f' ? (c | 32) - 'a' + 10 : -1; }

static int skip_listed(const GfxShader *vs, const GfxShader *fs) {
    if (SP.n < 0) {
        int n = 0;
        for (const char *p = cfg_get("MKW_SKIP_PROGRAMS"); p && *p && n < SKIP_PROGS;) {
            int len = 0;
            memset(SP.key[n], 0, 32);
            for (; hexval(*p) >= 0 && len < 64; p++, len++) SP.key[n][len / 2] |= (uint8_t)(hexval(*p) << (len & 1 ? 0 : 4));
            if (len) SP.len[n++] = (uint8_t)len;
            while (*p && hexval(*p) < 0) p++;
        }
        __atomic_store_n(&SP.n, n, __ATOMIC_RELEASE);
        if (n) rt_log("vk_exec: draws with %d listed programs are skipped (MKW_SKIP_PROGRAMS, a diagnosis)", n);
    }
    for (int i = 0; i < SP.n; i++)
        for (int s = 0; s < 2; s++) {
            const GfxShader *g = s ? fs : vs;
            if (!g) continue;
            const uint8_t *k = gfx_shader_key(g);
            int len = SP.len[i], ok = !memcmp(k, SP.key[i], (size_t)len / 2);
            if (ok && len & 1) ok = (k[len / 2] >> 4) == (SP.key[i][len / 2] >> 4);
            if (!ok) continue;
            if (!__atomic_exchange_n(&SP.logged[i], 1, __ATOMIC_RELAXED))
                rt_log("vk_exec: frame %llu: first draw skipped by MKW_SKIP_PROGRAMS entry %d (%s program)",
                       (unsigned long long)__atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, i + 1,
                       s ? "fragment" : "vertex");
            return 1;
        }
    return 0;
}

// The previous draw's shaders, kept while its program and bound pipeline state stay the same: shader_for reads nothing
// else (the vertex attribute formats are in the state), so it would return the same shaders. MKW_SHADER_MEMO=0 turns
// it off; =check looks the shaders up on every hit too and stops on a difference.
typedef struct {
    const prog_t *prog;
    uint64_t serial;
    VkPipeState pipe;
} MemoKey;
typedef struct { int on, valid, has_fs; MemoKey k; const GfxShader *vs, *fs; } DrawSM;
static _Thread_local DrawSM *dtl_sm;
#define SM (*dtl_sm)

static void memo_key(const VkExec *ex, MemoKey *k) {
    k->prog = ex->prog, k->serial = ex->prog->serial;
    memcpy(&k->pipe, &ex->pipe, sizeof k->pipe);
}

static int memo_match(const VkExec *ex, const MemoKey *k) {
    return k->prog == ex->prog && k->serial == ex->prog->serial && !memcmp(&k->pipe, &ex->pipe, sizeof k->pipe);
}

static int shader_memo_on(void) {
    if (SM.on < 0) {
        const char *e = cfg_value("MKW_SHADER_MEMO");
        SM.on = !strcmp(e, "check") ? 2 : strcmp(e, "0") != 0;
    }
    return SM.on;
}

typedef struct { int on, valid; VkPipeState s; const VkPipeInfo *info; } DrawPM;
static _Thread_local DrawPM *dtl_pm;
#define PM (*dtl_pm)

static int pipe_memo_on(void) {
    if (PM.on < 0) PM.on = cfg_bool("MKW_PIPE_MEMO");
    return PM.on;
}

// MKW_SHADOW_DRAWS (default 1; auto, 0: none, "ab"): draws into the cascaded shadow map (D16, 3 layers, no colour
// target) skipped, which its clear leaves empty: no shadows. mp4_pdraws (Steam Deck, 4 players): 22 % of the ~11,000
// draws of a frame went there, 17 % with 2. "auto": skipped when the previous frame drew the shadow map in
// MKW_SHADOW_AUTO_RUNS (default 3) or more runs (one per player's view: 3-4 player split screen).
// Each frame's runs (stretches of shadow-map draws between other draws) and distinct shadow maps are counted, and
// logged every 600 frames with MKW_TRACE=perf: mp2_sa/mp4_sa (Steam Deck) exactly 2 runs and 2 maps a race frame with
// 2 players, 4 and 4 with 4.
// The census is written by the replay thread only, in op order: by the serial replay at each draw and, for a
// submission in chunks, by the walk (vk_exec_par.c plan, vk_exec_shadow_walk); the chunk threads only read the decision
// (sh_many, set at a frame's first draw, before any chunk is out). Counted by each chunk thread, a run split over two
// chunks counted twice and the threads raced on these statics at every draw (#600).
static int shadow_mode = -1, auto_runs = 3;
static uint64_t sh_hist[10], sh_frames;
static int sh_prev_maps;
static int qo_few;            // same sticky view census for MKW_QUEUE_WAITS=auto
static int sh_many, sh_few;   // auto: 3+ views seen (sticky), and frames since with 1 to auto_runs-1 runs
// The players' views logged when their count holds 60 frames in a row: a report's log then says it was split screen
// (#1094 had no line that told, and the bot could not send it to #600). Frames without the shadow map leave it as is.
static int views_now, views_for, views_logged = 1;
static VkExecShadow SH;       // this frame's census so far

static void shadow_init(void) {
    if (shadow_mode >= 0) return;
    const char *e = cfg_get("MKW_SHADOW_DRAWS");
    const char *r = cfg_get("MKW_SHADOW_AUTO_RUNS");
    if (r && atoi(r) > 0) auto_runs = atoi(r);
    int m = e && !strcmp(e, "auto") ? RT_KNOB_SPECIAL : rt_knob("SHADOW_DRAWS", "1");
    if (m != 1)
        rt_log("vk_exec: draws into the shadow map %s (MKW_SHADOW_DRAWS)",
               m == RT_KNOB_SPECIAL ? "skipped with 3 or more views (auto)"
               : m == 3 ? "skipped in the B blocks" : m >= 2 ? "skipped in the A blocks" : "skipped");
    shadow_mode = m;
}

static int shadow_is(const VkExec *ex) {
    if (!ex->rt.depth || ex->rt.depth->d.format != 0x32 || ex->rt.depth->d.depth != 3) return 0;
    for (int i = 0; i < ex->rt.n && i < 8; i++)
        if (ex->rt.color[i]) return 0;
    return 1;
}

// A new frame: the last one's counts decide this one.
static void shadow_frame(void) {
    if (vk_exec_presented == SH.frame) return;
    if (SH.frame) {
        int runs = SH.runs;
        sh_prev_maps = SH.nmaps;
        if (runs > 1) qo_few = 0, nvn_qorder_views(runs);
        else if (runs == 1 && ++qo_few >= 60) {
            qo_few = 60;
            nvn_qorder_views(1);
        }
        // A frame with fewer runs (a camera cut, a frame that does not redraw the map) must not draw the shadows for
        // one frame between frames without them: a flicker. Back to drawing them only after 60 frames in a row with 1
        // or 2 runs; frames without any leave it as it is.
        if (runs >= auto_runs) sh_many = 1, sh_few = 0;
        else if (runs > 0 && sh_many && ++sh_few >= 60) sh_many = 0;
        if (runs > 0) {
            views_for = runs == views_now ? views_for + 1 : 1, views_now = runs;
            if (views_for == 60 && runs != views_logged && runs <= 4) {
                views_logged = runs;
                if (runs > 1) rt_log("race: split screen with %d player views (shadow-map runs, 60 frames in a row)", runs);
                else rt_log("race: one player view (shadow-map runs, 60 frames in a row)");
            }
        }
        sh_hist[runs < 9 ? runs : 9]++;
        if (++sh_frames % 600 == 0 && (rt_trace & RT_TRACE_PERF)) {
            rt_log("vk_exec: shadow map runs per frame over 600 frames: 0:%llu 1:%llu 2:%llu 3:%llu 4:%llu 5:%llu 6:%llu "
                   "7:%llu 8:%llu 9+:%llu; last frame %d distinct maps (MKW_SHADOW_DRAWS)",
                   (unsigned long long)sh_hist[0], (unsigned long long)sh_hist[1], (unsigned long long)sh_hist[2],
                   (unsigned long long)sh_hist[3], (unsigned long long)sh_hist[4], (unsigned long long)sh_hist[5],
                   (unsigned long long)sh_hist[6], (unsigned long long)sh_hist[7], (unsigned long long)sh_hist[8],
                   (unsigned long long)sh_hist[9], sh_prev_maps);
            memset(sh_hist, 0, sizeof sh_hist);
        }
    }
    memset(&SH, 0, sizeof SH);
    SH.frame = vk_exec_presented;
}

// A draw counted into census c; a second view published as soon as observed, before the next present.
static void shadow_count(VkExecShadow *c, const VkExec *ex, int is_shadow, int publish) {
    if (is_shadow) {
        if (!c->was && ++c->runs > 1 && publish) qo_few = 0, nvn_qorder_views(c->runs);
        int k = 0;
        while (k < c->nmaps && c->maps[k] != (const void *)ex->rt.depth) k++;
        if (k == c->nmaps && c->nmaps < 8) c->maps[c->nmaps++] = ex->rt.depth;
    }
    c->was = is_shadow;
}

// The walk of a submission in chunks (vk_exec_par.c plan): VK_SHADOW_BEGIN takes the census so far into *c (the frame
// turned over first), VK_SHADOW_DRAW counts a draw of state w into it, VK_SHADOW_COMMIT makes it the census once the
// submission does go in chunks (left serial, its replay counts each draw itself).
void vk_exec_shadow_walk(VkExecShadow *c, const VkExec *w, int what) {
    if (what == VK_SHADOW_BEGIN) {
        shadow_init();
        shadow_frame();
        *c = SH;
    } else if (what == VK_SHADOW_DRAW) {
        shadow_count(c, w, shadow_is(w), 0);
    } else if (c->frame == SH.frame) {
        if (c->runs > 1 && c->runs != SH.runs) qo_few = 0, nvn_qorder_views(c->runs);
        SH = *c;
    }
}

// The replay thread, before vk_exec_frame_log moves vk_exec_presented on: a frame without a draw keeps the census of
// an older one, which is not its own.
int vk_exec_frame_views(void) { return SH.frame == vk_exec_presented ? SH.runs : 0; }

// The census of a draw on the replay thread (a chunk thread only reads the decision). 1: the draw is skipped.
static int shadow_note(VkExec *ex) {
    shadow_init();
    int is_shadow = shadow_is(ex);
    if (!vk_exec_in_chunk()) {
        shadow_frame();
        shadow_count(&SH, ex, is_shadow, 1);
    }
    return is_shadow && (shadow_mode == RT_KNOB_SPECIAL ? sh_many : !RT_KNOB_ON(shadow_mode));
}

// Pass, shaders, pipeline, fixed state and resources for a draw. 0: the draw is skipped.
// mesh: a DrawMeshTasks draw, whose stages are the task (NVN 6, optional) and mesh (7) programs instead of the vertex
// shader; VkPipeState.vs holds the first of them and .mesh the mesh program behind a task program.

static _Thread_local uint64_t pd_t;
_Thread_local uint64_t pd_tsc[PD_N], pd_n;
#define PD_MARK(i) do { if (pd_on) { uint64_t t_ = plat_cycles(); pd_tsc[i] += t_ - pd_t; pd_t = t_; } } while (0)

int prepare_draw_ex(VkExec *ex, int prim, int32_t count, int restart, int mesh) {
    pd_on = (rt_trace & RT_TRACE_DRAW) != 0;
    if (pd_on) pd_t = plat_cycles(), pd_n++;
    if (ex->render_disabled) {
        if (vk_cond_trace > 0) {
            int has_vs;
            const GfxShader *vs = shader_for(ex, NVN_STAGE_VS, &has_vs);
            const uint8_t *k = vs ? gfx_shader_input_id(vs) : NULL;
            vk_cond_trace--;
            rt_log("cond: f%llu skipped draw vs %02x%02x%02x%02x", (unsigned long long)vk_exec_presented, k ? k[0] : 0,
                   k ? k[1] : 0, k ? k[2] : 0, k ? k[3] : 0);
        }
        return vk_exec_frame.skip[VK_SKIP_OFF]++, 0;
    }
    if (shadow_note(ex)) return vk_exec_frame.skip[VK_SKIP_OFF]++, 0;
    cb_res(ex);
    dummies_init();
    if (ex->pass_noatt) {   // no attachment: the pass covers this draw's viewport or scissor, reopened when it needs more
        uint32_t w, h;
        vk_exec_noatt_dims(ex, &w, &h);
        if (ex->in_pass && (w > ex->pass_w || h > ex->pass_h)) vk_exec_pass_end(ex);
        if (!ex->in_pass) ex->rt_resolved = 0;
    }
    if (!ex->in_pass) ex->dirty |= VK_EXEC_DIRTY_VIEWPORT | VK_EXEC_DIRTY_SCISSOR;
    vk_exec_pass_begin(ex);
    VkRect2D sc = vk_exec_scissor(ex);
    if (!sc.extent.width || !sc.extent.height) return vk_exec_frame.skip[VK_SKIP_SCISSOR]++, 0;
    if (!ex->prog) return vk_exec_frame.skip[VK_SKIP_PROGRAM]++, warn_once(W_PROGRAM, "a draw without a bound program is skipped"), 0;
    PD_MARK(PD_HEAD);
    int has_vs, has_fs, memo = mesh ? 0 : shader_memo_on();
    const GfxShader *vs, *fs, *msh = NULL;
    if (mesh) {   // no memo: the memo key holds the vertex and fragment stages only
        vs = mesh_stages(ex, &msh, &has_vs);
        fs = shader_for(ex, NVN_STAGE_FS, &has_fs);
    } else if (memo && SM.valid && memo_match(ex, &SM.k)) {
        vs = SM.vs, fs = SM.fs, has_vs = 1, has_fs = SM.has_fs;
        if (memo == 2) {
            int hv, hf;
            const GfxShader *v2 = shader_for(ex, NVN_STAGE_VS, &hv), *f2 = shader_for(ex, NVN_STAGE_FS, &hf);
            if (v2 != vs || f2 != fs || hf != has_fs)
                rt_fatal("vk_exec: shader memo of program %llu differs from the lookup", (unsigned long long)ex->prog->serial);
        }
    } else {
        SM.valid = 0;
        vs = shader_for(ex, NVN_STAGE_VS, &has_vs);
        fs = shader_for(ex, NVN_STAGE_FS, &has_fs);
        if (memo && vs && (!has_fs || fs))
            memo_key(ex, &SM.k), SM.vs = vs, SM.fs = fs, SM.has_fs = has_fs, SM.valid = 1;
    }
    if (!has_vs) return vk_exec_frame.skip[VK_SKIP_NO_VS]++, warn_once(W_NO_VS, "a draw with a program that has no vertex stage is skipped"), 0;
    // A draw into a target not rendered in the last RECENT_FRAMES (vk_exec_rt.c; or into none) waits for a pending pipeline: one-shot
    // draws (volumes and LUTs generated once, later only sampled) would leave their target empty for the session. A
    // draw into per-frame targets is skipped until it is ready and comes back next frame.
    int oneshot = -1, skip = pipe_skip_mode();   // -1: not looked up
    if (!vs || (has_fs && !fs)) return vk_exec_frame.skip[VK_SKIP_SHADER_MISSING]++, 0;
    if (!vk_tmp_draw(ex, vs, has_fs ? fs : NULL)) return 0;   // the scene's camera and jitter; DLAA in SMAA's place
    if (SP.n && skip_listed(vs, has_fs ? fs : NULL)) return 0;
    PD_MARK(PD_SHADER);
    if (ph_following()) ph_draw(ex, vs, has_fs ? fs : NULL, msh);
    uint32_t fbl = feedback_prepare(ex, fs);
    if (ru_cap) ru_note_fbl(fbl);
    PD_MARK(PD_FEEDBACK);
    VkPipeState s = ex->pipe;
    s.vs = vs, s.fs = fs, s.mesh = msh;
    if (mesh == 2) {   // task/mesh as compute: the draw of the vertices its passes wrote (op_draw_mesh_cs)
        s.vstream[0].stride = gfx_shader_mesh_output(msh ? msh : vs).vertex_words * 4;
        if (!(s.vs = gfx_shader_mesh_cs_vs())) return 0;
        s.mesh = NULL;
    }
    int spec = 0;   // s holds a specialized variant (MKW_SPEC): the generic shaders while its pipeline is built
    if (vk_spec_mode() && !msh) {
        s.vs = spec_pick(ex, vs, NVN_STAGE_VS), s.fs = spec_pick(ex, fs, NVN_STAGE_FS);
        spec = s.vs != vs || s.fs != fs;
    }
    s.feedback = (uint8_t)((fbl & 0xff ? 1 : 0) | (fbl & 0x100 ? 2 : 0));
    s.prim = (uint8_t)prim;
    s.depth_minus_w = (uint8_t)(nvn_depth_minus_w() != 0);
    s.y_flip = 1;
    s.prim_restart = (uint8_t)(restart != 0);
    if (ex->eye && vk_st_keeps_near(&s)) s.depth_clamp = 1;
    if (ex->hud && vk_st_hud_apart(ex)) vk_st_hud_blend(&s.blend[0]);
    const VkPipeInfo *info = NULL;
    int pending;
    // A draw of at most 6 vertices over half the render area or more (a full-screen triangle or quad, a tile) waits for
    // its pipeline: skipping it can leave a black tile. The waits share 50 ms per presented frame
    // (MKW_PIPE_SKIP=fullscreen skips them instead). A one-shot draw waits without that budget. Everything else is
    // skipped while its pipeline is built.
    static _Thread_local uint64_t wait_frame;
    static _Thread_local uint64_t wait_left_ns;
    uint32_t wait_ms = 0;
    uint64_t t0 = 0;
    int full = count <= 6 && (uint64_t)sc.extent.width * sc.extent.height * 2 >= (uint64_t)ex->pass_w * ex->pass_h;
    if (oneshot > 0) {
        wait_ms = ONESHOT_WAIT_MS;
    } else if (skip < 2 && full) {
        uint64_t f = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED);
        if (f != wait_frame) wait_frame = f, wait_left_ns = 50000000;
        wait_ms = (uint32_t)(wait_left_ns / 1000000);
        if (wait_ms) t0 = kern_now_ns();
    }
    // The previous draw's pipeline while its state repeats (PM, MKW_PIPE_MEMO=0 turns it off): the cache key is made
    // from the state alone, and a pipeline once found only changes from its fast link to its optimised build, read
    // from the info the cache entry keeps.
    VkPipeline p;
    const char *why = NULL;
    uint64_t w0 = 0;
    if (pipe_memo_on() && PM.valid && !memcmp(&PM.s, &s, sizeof s)) {
        info = PM.info, pending = 0;
        p = __atomic_load_n(&info->pipeline, __ATOMIC_ACQUIRE);
    } else {
        w0 = t0 ? t0 : wait_ms ? kern_now_ns() : 0;   // the clock is read only for draws that may wait
        p = spec ? vk_pipeline_graphics_async_low(&s, &info, &pending) : vk_pipeline_graphics_async(&s, &info, &pending, wait_ms);
        if (pending && spec) {   // the variant's pipeline is being built: this draw goes with the generic shaders
            s.vs = vs, s.fs = fs;
            p = vk_pipeline_graphics_async(&s, &info, &pending, wait_ms);
        }
        if (t0) {
            uint64_t spent = kern_now_ns() - t0;
            wait_left_ns = spent < wait_left_ns ? wait_left_ns - spent : 0;
        }
        why = oneshot > 0 ? "one-shot, shader" : wait_ms ? "full-screen" : NULL;
        if (pending && oneshot < 0 && !vk_exec_targets_recent(ex, skip >= 1)) {
            perf_count(PERF_CNT_ONESHOT_WAIT);
            why = "one-shot";
            if (!w0) w0 = kern_now_ns();
            p = vk_pipeline_graphics_async(&s, &info, &pending, ONESHOT_WAIT_MS);
        }
        PM.valid = !pending && p && info;
        if (PM.valid) PM.s = s, PM.info = info;
    }
    uint64_t waited = w0 ? kern_now_ns() - w0 : 0;
    static int wait_logs;
    if (why && waited >= 2000000 && wait_logs < 200) {
        char tg[512];
        wait_logs++;
        vk_exec_targets_describe(ex, tg, sizeof tg);
        rt_log("vk_exec: frame %llu: a draw waited %.1f ms for its pipeline (%s%s): %u vertices, pass %ux%u, %s",
               (unsigned long long)__atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, waited / 1e6, why,
               pending ? ", skipped after all" : "", count, ex->pass_w, ex->pass_h, tg);
    }
    // A full-screen draw skipped (MKW_PIPE_SKIP=fullscreen) leaves its target as the last frame left it: named, so a
    // picture with the previous screen's UI still on it can be matched to one (#1070, gone with strict, which waits)
    static int full_logs;
    if (pending && full && skip == 2 && !why && full_logs < 64) {
        char tg[512];
        full_logs++;
        vk_exec_targets_describe(ex, tg, sizeof tg);
        rt_log("vk_exec: frame %llu: a full-screen draw skipped while its pipeline builds (MKW_PIPE_SKIP=fullscreen; "
               "strict waits for it): %u vertices, pass %ux%u, %s",
               (unsigned long long)__atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, count, ex->pass_w,
               ex->pass_h, tg);
    }
    // ... and a draw into a pass with a target the last frames did not render, which strict waits for as one-shot: in
    // #1070 the leftover UI stayed without strict while every full-screen draw skipped was at frame 162, so the draw
    // that leaves it is one of these. Looked up only for a skipped draw, and for the first 64.
    static int any_logs;
    if (pending && skip >= 1 && !why && !(full && skip == 2) && any_logs < 64 && !vk_exec_targets_recent(ex, 0)) {
        char tg[512];
        any_logs++;
        vk_exec_targets_describe(ex, tg, sizeof tg);
        rt_log("vk_exec: frame %llu: a draw skipped while its pipeline builds, into a pass with a target the last "
               "frames did not render (strict waits for it): %u vertices, pass %ux%u, %s",
               (unsigned long long)__atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, count, ex->pass_w,
               ex->pass_h, tg);
    }
    if (rt_trace & RT_TRACE_PRESENT) vk_present_tex_draw(ex->rt.n > 0 ? ex->rt.color[0] : NULL, pending || !p || !info);
    if (pending) return vk_exec_frame.skip[VK_SKIP_PIPE_WAIT]++, 0;   // a background worker is building it: the draw is skipped until it is ready
    if (!p || !info) return vk_exec_frame.skip[VK_SKIP_PIPE_FAILED]++, warn_once(W_PIPELINE, "a graphics pipeline could not be created: draws with it are skipped"), 0;
    PD_MARK(PD_PIPE);
    bind_pipeline(ex, VK_PIPELINE_BIND_POINT_GRAPHICS, p);
    recent_note(vs, fs);
    vk_crumb_draw(ex->cb, gfx_shader_key(vs), fs ? gfx_shader_key(fs) : NULL, (uint32_t)count);
    if (!B.st_valid || memcmp(&B.st, &s, sizeof s)) {
        // MKW_DYN_DIFF (default 1; "ab": in the B blocks): only the dynamic states whose value changed since they were
        // set in this command buffer, pipeline binds between them or not; 0: all of them after a bind or a change
        static int diff = -1;
        if (diff < 0) diff = rt_knob("DYN_DIFF", "1");
        vk_pipeline_set_dynamic(ex->cb, &s, RT_KNOB_ON(diff) && B.dyn_valid ? &B.st : NULL);
        ex->recorded++;
        B.st = s, B.st_valid = B.dyn_valid = 1;
    }
    record_fixed(ex);
    repeat_stats(ex, info);
    PD_MARK(PD_STATE);
    bind_resources(ex, info);
    PD_MARK(PD_RES);
    if (fbl & ex->fb_dirty) feedback_barrier(ex);
    feedback_written(ex, &s);
    bind_vertex_buffers(ex, msh ? 0xffff : vk_exec_streams(ex, info));
    if (vk_dump_armed) vk_dump_draw(ex, &s, p, info);
    vk_exec_oq_draw(ex);
    if (vk_pt_enabled() && vk_pt_draw_mode()) vk_pt_draw(ex->cb, s.vs, s.fs);
    if (vk_spec_census_on()) spec_census(ex, vs, NVN_STAGE_VS), spec_census(ex, fs, NVN_STAGE_FS);
    if (seg_cap) seg_cap_draw(ex, info, p, vs, has_fs ? fs : NULL, fbl, feedback_wmask(ex, &s));   // MKW_SEG
    PD_MARK(PD_VB);
    return 1;
}

// MKW_SEG (vk_exec_seg.c): what prepare_draw_ex and op_draw / op_draw_idx do for a draw of a segment replayed from its
// secondary, which recorded everything else: the census and memos the draw feeds, the feedback state, its rows.
int vk_exec_seg_fill(VkExec *ex, const SegDraw *d, uint32_t op, const void *payload, uint8_t *rows) {
    if (op == OP_DRAW) {
        const p_draw *p = payload;
        c0_binst = (uint32_t)p->base_instance;
        if (p->count <= 0) return 0;
    } else {
        const p_draw_idx *p = payload;
        c0_binst = (uint32_t)p->base_instance;
        if (p->count <= 0 || p->itype < 0 || p->itype > 2) return 0;
    }
    if (ex->render_disabled || !ex->in_pass || shadow_note(ex)) return 0;
    if (__atomic_load_n(&d->info->pipeline, __ATOMIC_ACQUIRE) != d->pipe) return 0;
    if (!vk_tmp_draw(ex, d->vs, d->fs)) return 0;
    int mode = vk_ctx()->feedback;
    if (mode != VK_FEEDBACK_OFF && d->fs) {   // feedback_prepare without its pass restart: a barrier or restart undoes
        uint32_t m = feedback_scan(ex, d->fs);
        if ((m & ex->fb_dirty) || ((m >> 8 & 1) && ex->dopt_img) ||
            (mode == VK_FEEDBACK_LAYOUT ? m & ex->fbl_mask : 0) != d->fbl)
            return 0;
    }
    uint8_t *dst[2] = {rows + 16u * d->row[0], rows + 16u * d->row[1]};
    vk_tmp_hl_seen(VK_NULL_HANDLE);   // as vk_exec_op_draw before a draw; one sampling the HUD-less source undoes
    if (!vk_exec_seg_rows(ex, d->info, dst, d->span) || vk_tmp_hl_pending()) return 0;
    recent_note(d->vs, d->fs);
    vk_exec_frame.draws++;
    if (mode != VK_FEEDBACK_OFF) ex->fb_dirty |= d->wmask;
    return 1;
}

struct DrawTls {
    _Alignas(64) StageM stagem[STAGEM_SETS][STAGEM_WAYS];   // a set is a cache line
    DrawB b;
    DrawSM sm;
    DrawPM pm;
    ShaderEnt shader_tab[SHADER_SETS][SHADER_WAYS];
    FeedMemo fm[FM_N];
};

// A recording thread's block of n bytes, zero, on a cache line (never freed: the replay threads live for the run).
void *vk_exec_thread_block(size_t n) {
    char *m = calloc(1, n + 63);
    if (!m) rt_fatal("vk: out of memory (replay thread state)");
    return (void *)(((uintptr_t)m + 63) & ~(uintptr_t)63);
}

// This thread's blocks, made at its first recording.
void vk_exec_draw_thread(void) {
    if (dtl_b) return;
    struct DrawTls *t = vk_exec_thread_block(sizeof *t);
    t->sm.on = t->pm.on = -1;
    dtl_b = &t->b, dtl_sm = &t->sm, dtl_pm = &t->pm;
    shader_tab = t->shader_tab, stagem = t->stagem, FM = t->fm;
    vk_exec_bind_thread();
}
