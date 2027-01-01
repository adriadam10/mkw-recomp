"""The NVN sampler to Vulkan sampler translation of runtime/gfx/vk/tex/vk_tex_slots.c (make_sampler, compare_op), cut
from the real source with NVN's enums from runtime/gfx/nvn/procs/nvn.h and Vulkan's types stubbed:

- filters: the min filter's linear and mipmap halves; a sampler without mipmaps stays on its base level (maxLod is
  minLod + 0.25), a max LOD past 1000 is unclamped, and the bias is clamped to the device's limit.
- wrap modes: clamp and clamp to edge to edge; the mirror clamps to mirror clamp to edge only where the device has it
  (mirrored repeat otherwise); the border modes to the border, the three standard colours by name and any other as a
  custom colour only with customBorderColorWithoutFormat (transparent black otherwise).
- MKW_ANISO raises the anisotropy of linear mipmapped samplers only, capped at the device's limit, and never a compare
  sampler's (the shadow maps'); a compare sampler maps its function and takes no min/max reduction.
- the scene's samplers under a temporal upscaler (vk_sampler_scene_*): the bias is added to the game's on mipmapped
  samplers without a compare, and a new bias drops the kept ones once.
- a texture made ahead during a submission has its first use at that submission's lookup, single and batched: marked as
  checked already, it was drawn without waiting for the queue that made it (validation, 28/12/2026).
- a slot whose texture was made ahead and never used shows what one never made would: the live texture at its storage
  when there is one, itself otherwise; and a slot without its own texture never shows one made ahead for another.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_slots.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_slots.c"
PREFETCH = ROOT / "runtime/gfx/vk/tex/vk_tex_prefetch.c"
NVN = ROOT / "runtime/gfx/nvn/procs/nvn.h"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nvn_enums.inc"
typedef struct { uint8_t minf, magf, ws, wt, wr, cmp_mode, cmp_func, reduction; float lod_min, lod_max, lod_bias, aniso,
                 border[4], lod_snap; } samp_par;

typedef enum { VK_FILTER_NEAREST, VK_FILTER_LINEAR } VkFilter;
enum { VK_SAMPLER_MIPMAP_MODE_NEAREST, VK_SAMPLER_MIPMAP_MODE_LINEAR };
typedef enum { VK_SAMPLER_ADDRESS_MODE_REPEAT, VK_SAMPLER_ADDRESS_MODE_MIRRORED_REPEAT, VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
               VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_BORDER, VK_SAMPLER_ADDRESS_MODE_MIRROR_CLAMP_TO_EDGE } VkSamplerAddressMode;
typedef enum { VK_COMPARE_OP_NEVER, VK_COMPARE_OP_LESS, VK_COMPARE_OP_EQUAL, VK_COMPARE_OP_LESS_OR_EQUAL,
               VK_COMPARE_OP_GREATER, VK_COMPARE_OP_NOT_EQUAL, VK_COMPARE_OP_GREATER_OR_EQUAL, VK_COMPARE_OP_ALWAYS } VkCompareOp;
enum { VK_BORDER_COLOR_FLOAT_TRANSPARENT_BLACK = 0, VK_BORDER_COLOR_FLOAT_OPAQUE_BLACK = 2,
       VK_BORDER_COLOR_FLOAT_OPAQUE_WHITE = 4, VK_BORDER_COLOR_FLOAT_CUSTOM_EXT = 1000287003 };
enum { VK_SAMPLER_REDUCTION_MODE_MIN = 1, VK_SAMPLER_REDUCTION_MODE_MAX = 2 };
enum { VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO = 31, VK_STRUCTURE_TYPE_SAMPLER_CUSTOM_BORDER_COLOR_CREATE_INFO_EXT = 2,
       VK_STRUCTURE_TYPE_SAMPLER_REDUCTION_MODE_CREATE_INFO = 3, VK_SUCCESS = 0, VK_TRUE = 1 };
#define VK_LOD_CLAMP_NONE 1000.0f
typedef int VkResult;
typedef uint64_t VkSampler;
typedef struct { int sType; const void *pNext; int borderColor_unused; union { float float32[4]; } customBorderColor; } VkSamplerCustomBorderColorCreateInfoEXT;
typedef struct { int sType; const void *pNext; int reductionMode; } VkSamplerReductionModeCreateInfo;
typedef struct {
    int sType; const void *pNext; VkFilter magFilter, minFilter; int mipmapMode;
    VkSamplerAddressMode addressModeU, addressModeV, addressModeW; float mipLodBias; int anisotropyEnable;
    float maxAnisotropy; int compareEnable; VkCompareOp compareOp; float minLod, maxLod; int borderColor;
} VkSamplerCreateInfo;
typedef struct { void *device; struct { struct { float maxSamplerLodBias, maxSamplerAnisotropy; } limits; } props; } VkCtx;
static struct { int init, mirror_clamp_edge, minmax, border_no_format; } sf = {1};
static void sampler_features(VkCtx *c) { (void)c; }
static const char *aniso = "0";
static float vk_tex_aniso_min(void) { return (float)atof(aniso); }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static VkResult vkCreateSampler(void *d, const VkSamplerCreateInfo *s, const void *a, VkSampler *out) {
    (void)d, (void)a;
    const int *next = s->pNext;
    int custom = -1, reduction = 0;
    for (; next; next = ((const VkSamplerReductionModeCreateInfo *)next)->pNext) {
        if (*next == VK_STRUCTURE_TYPE_SAMPLER_CUSTOM_BORDER_COLOR_CREATE_INFO_EXT)
            custom = (int)(((const VkSamplerCustomBorderColorCreateInfoEXT *)next)->customBorderColor.float32[0] * 100);
        if (*next == VK_STRUCTURE_TYPE_SAMPLER_REDUCTION_MODE_CREATE_INFO)
            reduction = ((const VkSamplerReductionModeCreateInfo *)next)->reductionMode;
    }
    printf("filter %d %d mip %d wrap %d %d %d lod %g %g bias %g aniso %d %g cmp %d %d border %d custom %d red %d\n",
           s->magFilter, s->minFilter, s->mipmapMode, s->addressModeU, s->addressModeV, s->addressModeW, s->minLod,
           s->maxLod, s->mipLodBias, s->anisotropyEnable, s->maxAnisotropy, s->compareEnable, s->compareOp,
           s->borderColor, custom, reduction);
    *out = 1;
    return VK_SUCCESS;
}

#include "slots.inc"

int main(int argc, char **argv) {
    VkCtx c = {0};
    c.props.limits.maxSamplerLodBias = 15, c.props.limits.maxSamplerAnisotropy = 16;
    sf.mirror_clamp_edge = atoi(argv[1]), sf.minmax = 1, sf.border_no_format = atoi(argv[2]);
    aniso = argv[3];
    samp_par d = {0};
    int v[8];
    sscanf(argv[4], "%d,%d,%d,%d,%d,%d,%d,%d", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &v[6], &v[7]);
    d.minf = v[0], d.magf = v[1], d.ws = v[2], d.wt = v[3], d.wr = v[4], d.cmp_mode = v[5], d.cmp_func = v[6],
    d.reduction = v[7];
    sscanf(argv[5], "%f,%f,%f,%f", &d.lod_min, &d.lod_max, &d.lod_bias, &d.aniso);
    sscanf(argv[6], "%f,%f,%f,%f", &d.border[0], &d.border[1], &d.border[2], &d.border[3]);
    make_sampler(&c, &d, atoi(argv[7]));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    enums = "".join(
        srccut.between(NVN, f"typedef enum {{\n    {first}", f"}} {name};") + f"}} {name};\n"
        for first, name in (
            ("NVN_MIN_FILTER_NEAREST", "NVNminFilter"),
            ("NVN_MAG_FILTER_NEAREST", "NVNmagFilter"),
            ("NVN_WRAP_MODE_CLAMP", "NVNwrapMode"),
            ("NVN_COMPARE_FUNC_NEVER", "NVNcompareFunc"),
            ("NVN_SAMPLER_REDUCTION_AVERAGE", "NVNsamplerReduction"),
        )  # fmt: skip
    )
    cut = srccut.function(SOURCE, "static VkCompareOp compare_op(") + srccut.function(
        SOURCE, "static VkSampler make_sampler("
    )
    return srccut.build(tmp_path_factory.mktemp("samp"), HARNESS, {"nvn_enums.inc": enums, "slots.inc": cut})


def sampler(exe: Path, par: str, lod: str = "0,1001,0,1", border: str = "0,0,0,0", *, mirror: int = 1,
            custom: int = 1, aniso: str = "0", raised: int = 1) -> dict[str, str]:  # fmt: skip
    r = srccut.run(exe, str(mirror), str(custom), aniso, par, lod, border, str(raised))
    assert r.returncode == 0, r.stdout + r.stderr
    words = r.stdout.split()
    return {"filter": " ".join(words[1:3]), "mip": words[4], "wrap": " ".join(words[6:9]), "lod": " ".join(words[10:12]),
            "bias": words[13], "aniso": " ".join(words[15:17]), "cmp": " ".join(words[18:20]), "border": words[21],
            "custom": words[23], "red": words[25]}  # fmt: skip


# NVN: min 0 nearest, 1 linear, 2-5 mipmapped (3, 5 linear; 4, 5 linear between levels); wrap 0 clamp, 1 repeat,
# 2 mirror clamp, 3 mirror clamp to edge, 4 mirror clamp to border, 5 clamp to border, 6 mirrored repeat, 7 to edge
def test_filters_and_lod(exe: Path) -> None:
    s = sampler(exe, "5,1,1,1,1,0,0,0", "1,1001,20,1")
    assert (s["filter"], s["mip"], s["lod"], s["bias"]) == ("1 1", "1", "1 1000", "15")
    s = sampler(exe, "1,0,1,1,1,0,0,0", "2,8,-3,1")
    assert (s["filter"], s["mip"], s["lod"], s["bias"]) == ("0 1", "0", "2 2.25", "-3")
    assert sampler(exe, "4,0,1,1,1,0,0,0", "3,1,0,1")["lod"] == "3 3"  # a max under the min is the min
    assert sampler(exe, "2,0,1,1,1,0,0,0")["filter"] == "0 0"


def test_wrap_modes(exe: Path) -> None:
    assert sampler(exe, "0,0,0,7,1,0,0,0")["wrap"] == "2 2 0"
    assert sampler(exe, "0,0,2,3,6,0,0,0")["wrap"] == "4 4 1"
    assert sampler(exe, "0,0,2,3,6,0,0,0", mirror=0)["wrap"] == "1 1 1"


def test_border_colours(exe: Path) -> None:
    for colour, want in (("0,0,0,0", "0"), ("0,0,0,1", "2"), ("1,1,1,1", "4")):
        s = sampler(exe, "0,0,5,1,1,0,0,0", border=colour)
        assert (s["border"], s["custom"]) == (want, "-1")
    s = sampler(exe, "0,0,1,4,1,0,0,0", border="0.5,0,0,1")
    assert (s["wrap"], s["border"], s["custom"]) == ("0 3 0", "1000287003", "50")
    assert (sampler(exe, "0,0,5,1,1,0,0,0", border="0.5,0,0,1", custom=0)["border"]) == "0"
    assert sampler(exe, "0,0,1,1,1,0,0,0", border="0.5,0,0,1")["border"] == "0"  # no border mode: none set


def test_anisotropy(exe: Path) -> None:
    assert sampler(exe, "5,1,1,1,1,0,0,0", aniso="8")["aniso"] == "1 8"
    assert sampler(exe, "5,1,1,1,1,0,0,0", "0,1001,0,32", aniso="8")["aniso"] == "1 16"  # the device's cap
    assert sampler(exe, "1,1,1,1,1,0,0,0", aniso="8")["aniso"] == "0 0"  # not mipmapped
    assert sampler(exe, "4,1,1,1,1,0,0,0", aniso="8")["aniso"] == "0 0"  # mipmapped, nearest
    assert sampler(exe, "5,1,1,1,1,0,0,0")["aniso"] == "0 0"
    # the water's textures (vk_tex_water.c): what the game asks, whatever the setting (#1314)
    assert sampler(exe, "5,1,1,1,1,0,0,0", aniso="16", raised=0)["aniso"] == "0 0"
    assert sampler(exe, "5,1,1,1,1,0,0,0", "0,1001,0,4", aniso="16", raised=0)["aniso"] == "1 4"
    # the shadow maps' (compare on): what the game asks, whatever the setting (#1331)
    assert sampler(exe, "5,1,5,5,7,1,4,0", "0,15,0,1", aniso="16")["aniso"] == "0 0"
    assert sampler(exe, "5,1,5,5,7,1,4,0", "0,15,0,4", aniso="16")["aniso"] == "1 4"


def test_compare_and_reduction(exe: Path) -> None:
    for func, op in ((1, 0), (2, 1), (4, 3), (7, 6), (8, 7)):
        assert sampler(exe, f"1,1,1,1,1,1,{func},1")["cmp"] == f"1 {op}"
    assert sampler(exe, "1,1,1,1,1,1,4,1")["red"] == "0"  # a compare sampler takes no reduction
    assert sampler(exe, "1,1,1,1,1,0,0,1")["red"] == "1"
    assert sampler(exe, "1,1,1,1,1,0,0,2")["red"] == "2"


RW_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t VkSampler;
#define VK_NULL_HANDLE ((VkSampler)0)
typedef int PlatMutex;
typedef struct { uint32_t tag; } view_t;
typedef struct { uint8_t mirrored, gpu_owned; uint64_t addr; } VkTexImage;
typedef struct { void *mem; struct { uint64_t size; } L; } tex_t;
typedef struct Tex {
    VkTexImage pub;
    tex_t t;
    uint32_t wgen, checked, seen, n_up;
    int uploaded, last_ch, texpre_ticket;
    uint8_t pf, pf_init;
    uint64_t use;
    struct Tex *next_at;
} Tex;
typedef struct { uint64_t addr; } TexKey;
typedef struct {
    Tex *ce;
    uint32_t cgen, cepoch;
    view_t cview;
    uint8_t chas_view, used, has_view;
    view_t v;
    tex_t t;
} TexSlot;
typedef struct { int p; VkSampler s, sp, sg, ss; uint8_t used; } SampSlot;

static TexSlot tslot_buf[4];
static TexSlot *tslots = tslot_buf;
static int ntslots = 4;
static SampSlot sslot_buf[4];
static SampSlot *sslots = sslot_buf;
static int nsslots = 4;
static uint32_t agen[16];
static uint64_t sinfo_buf[4], schk_buf[4];
static uint64_t *sinfo = sinfo_buf, *schk = schk_buf;
static uint32_t submit_epoch = 5, vk_tex_reg_limit = 0, slots_gen = 1, reg_serial = 1;
static int tex_tt_on = 0;
static int renamed = -1;   // the slot whose next bind names a new texture (vk_tex_ahead.c)
static void vk_tex_named_reset(int id) { renamed = id; }
static int64_t tex_lead_n[6], tex_lead_bytes[6];
static uint64_t *tex_reg_ns = NULL;
static int n_shared_lock, n_excl_lock, n_slots_unlock, n_slots_relock, n_slots_sh_lock, n_fresh;
static int n_stripe_sh, n_stripe_ex;
static uint64_t n_checks;
static int rereg_on_fresh;
static Tex e_main, e_other;

static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; n_stripe_sh++; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; n_stripe_ex++; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint32_t agen_idx(uint64_t addr) { return (uint32_t)((addr >> 12) & 15u); }
static void rt_fatal(const char *fmt, ...) { (void)fmt; abort(); }
static int vk_guard_on(void) { return 0; }
static int vk_guard_test(void) { return 0; }
enum { GUARD_TEST_FREE = 1 };
static void vk_guard_note(uint64_t *u) { (void)u; }
static void vk_guard_test_free(uint64_t u) { (void)u; }
static uint64_t plat_now_ns(void) { return 0; }
static void unresolved_note(int id, const TexSlot *s) { (void)id, (void)s; }
static void late_note(int id, const TexSlot *s) { (void)id, (void)s; }
static int n_first_use;
static void tex_pf_first_use(Tex *e, uint32_t n) { (void)n; e->pf = 0, n_first_use++; }
static Tex *slot_resolve(TexSlot *s, view_t *view, int *has_view) {
    *view = s->v, *has_view = s->has_view;
    return &e_main;
}
static int n_batch_snap, batch_ch[8];
static void vk_mem_changed_snap_batch(const uint64_t *addrs, const uint64_t *sizes, const uint32_t *sinces,
                                      uint32_t ep, int n, uint32_t *now, int8_t *ch) {
    (void)addrs, (void)sizes, (void)sinces, (void)ep;
    n_batch_snap++;
    *now = 200;
    for (int i = 0; i < n; i++) ch[i] = (int8_t)batch_ch[i];
}
static uint32_t vk_texture_epoch(void) { return submit_epoch; }
static int vk_texture_checked(int id, uint32_t ep) {
    return id >= 0 && id < ntslots && (uint32_t)(schk[id] >> 32) == ep &&
           (uint32_t)schk[id] == agen[sinfo[id] & 0xffff];
}
static void vk_texture_lock_shared(void) { n_shared_lock++; }
static void vk_texture_unlock_shared(void) {}
static void vk_texture_lock(void) { n_excl_lock++; }
static void vk_texture_unlock(void) {}
static void unlock_slots(void) { n_slots_unlock++; }
static void lock_slots(void) { n_slots_relock++; }
static void lock_slots_shared(void) { n_slots_sh_lock++; }
static void unlock_slots_shared(void) {}
static void make_fresh_snap(Tex *e) {
    (void)e;
    n_fresh++;
    if (rereg_on_fresh) {
        tslots[0].ce = NULL;
        tslots[0].cepoch = 0;
        schk[0] = 0;
    }
}

const VkTexImage *vk_texture_by_id_locked(int id, view_t *view, int *has_view);
#include "rw_slots.inc"

// vk_tex_prefetch.c puts e_main in the tables
static int by_addr, by_key, taken;
static void lock(void) {}
static void unlock(void) {}
static int present_at(const TexKey *k) { (void)k; return taken; }
static void nvn_hm_put(int *m, const void *k, Tex *e) { (void)m, (void)k, (void)e; }
static void tex_gen_bump(uint64_t addr) { agen[agen_idx(addr)]++; }
static void tex_same_note(Tex *e) { (void)e; }
#include "pf_put.inc"

int main(void) {
    // 1. Shared hit: resolved slot in current agen + submit_epoch skips exclusive lock
    e_main = (Tex){.pub = {.mirrored = 0, .gpu_owned = 1}, .uploaded = 1, .checked = 5, .seen = 1};
    agen[3] = 9;
    sinfo[0] = (1ull << 16) | 3u;
    tslots[0] = (TexSlot){.ce = &e_main, .cgen = 9, .cepoch = 5, .cview = {77}, .chas_view = 1, .used = 1, .v = {11}};
    view_t v = {0};
    int hv = 0;
    const VkTexImage *img = vk_texture_by_id(0, &v, &hv);
    if (img != &e_main.pub || v.tag != 77 || hv != 1 || e_main.seen != 5 || n_shared_lock != 1 || n_excl_lock != 0)
        return 1;

    // 2. Epoch mismatch falls back to exclusive lock; non-mirrored GPU-owned does not drop slots_lock
    submit_epoch = 6;
    n_shared_lock = n_excl_lock = n_slots_unlock = n_slots_relock = n_fresh = 0;
    img = vk_texture_by_id(0, &v, &hv);
    if (img != &e_main.pub || n_shared_lock != 1 || n_excl_lock != 1 || n_fresh != 1 || n_slots_unlock != 0 ||
        tslots[0].cepoch != 6 || schk[0] != ((6ull << 32) | 9u))
        return 2;

    // 3. Mirrored non-GPU-owned drops slots_lock during make_fresh_snap and handles concurrent re-registration
    e_main = (Tex){.pub = {.mirrored = 1, .gpu_owned = 0}, .uploaded = 1, .checked = 5};
    submit_epoch = 7;
    tslots[0].ce = &e_main, tslots[0].cgen = 9, tslots[0].cepoch = 6, tslots[0].cview.tag = 88, tslots[0].chas_view = 1;
    schk[0] = (6ull << 32) | 9u;
    rereg_on_fresh = 1;
    n_slots_unlock = n_slots_relock = n_fresh = 0;
    img = vk_texture_by_id_locked(0, &v, &hv);
    if (img != &e_main.pub || v.tag != 88 || hv != 1 || n_fresh != 1 || n_slots_unlock != 1 || n_slots_relock != 1 ||
        tslots[0].ce != NULL || tslots[0].cepoch != 0 || schk[0] != 0)
        return 3;

    // 4. Shared sampler helpers: cached hit, empty-slot hit, uncached miss
    sslots[0] = (SampSlot){.s = (VkSampler)0x123, .sp = (VkSampler)0x456, .sg = (VkSampler)0x789, .used = 1};
    sslots[1] = (SampSlot){.s = VK_NULL_HANDLE, .sp = VK_NULL_HANDLE, .used = 1};
    sslots[2] = (SampSlot){.used = 0};
    VkSampler out = (VkSampler)999;
    if (!vk_sampler_by_id_shared(0, &out) || out != (VkSampler)0x123) return 4;
    if (!vk_sampler_point_by_id_shared(0, &out) || out != (VkSampler)0x456) return 5;
    if (!vk_sampler_game_by_id_shared(0, &out) || out != (VkSampler)0x789 || vk_sampler_game_by_id_shared(1, &out)) return 90;
    if (vk_sampler_by_id_shared(1, &out) != 0 || vk_sampler_point_by_id_shared(1, &out) != 0) return 6;
    if (!vk_sampler_by_id_shared(2, &out) || out != VK_NULL_HANDLE) return 7;
    if (!vk_sampler_point_by_id_shared(99, &out) || out != VK_NULL_HANDLE) return 8;
    // 5. vk_texture_register: fast path takes slots_lock shared + stripe lock; idempotent re-register takes only
    // shared stripe lock and skips invalidation (slots_gen, ce, schk unchanged).
    tex_t ta = {.mem = (void *)0x3000, .L = {.size = 4096}};
    tex_t tb = {.mem = (void *)0x4000, .L = {.size = 8192}};
    view_t va = {42};
    n_slots_sh_lock = n_slots_relock = n_stripe_sh = n_stripe_ex = 0;
    uint32_t sg0 = slots_gen;
    vk_texture_register(2, &ta, &va);
    if (n_slots_sh_lock != 1 || n_slots_relock != 0 || n_stripe_ex != 1 || slots_gen != sg0 + 1 || !tslots[2].used)
        return 10;
    renamed = -1;
    tslots[2].ce = &e_main, schk[2] = 0x1234;
    n_slots_sh_lock = n_slots_relock = n_stripe_sh = n_stripe_ex = 0;
    sg0 = slots_gen;
    vk_texture_register(2, &ta, &va);
    if (n_slots_sh_lock != 1 || n_slots_relock != 0 || n_stripe_sh != 1 || n_stripe_ex != 0 ||
        slots_gen != sg0 || tslots[2].ce != &e_main || schk[2] != 0x1234 || vk_tex_reg_same != 1 || renamed != -1)
        return 11;
    // Changing descriptor updates slot under stripe exclusive without taking slots_lock exclusive
    n_slots_sh_lock = n_slots_relock = n_stripe_sh = n_stripe_ex = 0;
    vk_texture_register(2, &tb, &va);
    if (n_slots_sh_lock != 1 || n_slots_relock != 0 || n_stripe_ex != 1 ||
        slots_gen != sg0 + 1 || tslots[2].ce != NULL || schk[2] != 0)
        return 12;
    // ... and its next bind names a new texture, which another thread reads from the slot (vk_tex_ahead.c)
    tex_t got = {0};
    if (renamed != 2 || !tex_slot_copy(2, &got) || memcmp(&got, &tb, sizeof got) || tex_slot_copy(3, &got) || tex_slot_copy(99, &got))
        return 14;

    // 6. Batched precheck: clean mirrored slot checked via batch without make_fresh_snap; dirty slot falls back
    e_main = (Tex){.pub = {.mirrored = 1, .gpu_owned = 0, .addr = 0x2000}, .t = {.L = {.size = 4096}}, .uploaded = 1, .checked = 7};
    static Tex e_dirty = {.pub = {.mirrored = 1, .gpu_owned = 0, .addr = 0x3000}, .t = {.L = {.size = 4096}}, .uploaded = 1, .checked = 7};
    submit_epoch = 9;
    sinfo[0] = (1ull << 16) | 3u, sinfo[1] = (1ull << 16) | 3u;
    tslots[0] = (TexSlot){.ce = &e_main, .cgen = 9, .cepoch = 8, .used = 1};
    tslots[1] = (TexSlot){.ce = &e_dirty, .cgen = 9, .cepoch = 8, .used = 1};
    schk[0] = schk[1] = 0;
    batch_ch[0] = 0, batch_ch[1] = 1, rereg_on_fresh = 0;
    n_batch_snap = n_fresh = n_excl_lock = 0;
    uint32_t tids[2] = {0, 1};
    uint32_t checked = vk_texture_precheck_batch(tids, 2);
    if (checked != 2 || n_batch_snap != 1 || n_fresh != 1 || tslots[0].cepoch != 9 || tslots[1].cepoch != 9)
        return 13;

    // 7. Made ahead during submission 9: that submission's lookup is its first use, and the only one; so is the batch's
    for (int batch = 0; batch < 2; batch++) {
        e_main = (Tex){.pub = {.mirrored = 1, .addr = 0x3000}, .uploaded = 1, .checked = 9};   // checked: as created
        const TexKey k = {0x3000};
        n_first_use = 0;
        taken = 1;
        if (pf_put(&e_main, &k, 0) || e_main.pf) return 15;
        taken = 0;
        if (!pf_put(&e_main, &k, 0) || !e_main.pf || e_main.seen != 9) return 16;
        tslots[0] = (TexSlot){.ce = batch ? &e_main : NULL, .cgen = agen[3], .used = 1};
        for (int i = 0; i < 2; i++)
            if (batch) vk_texture_precheck_batch(tids, 1);
            else vk_texture_by_id_locked(0, &v, &hv);
        if (n_first_use != 1 || e_main.pf) return 17 + batch;
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def rw_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(SOURCE, "#define SLOT_STRIPES", "void vk_texture_register(")
        + srccut.function(SOURCE, "void vk_texture_register(")
        + srccut.function(SOURCE, "int vk_texture_by_id_shared(")
        + srccut.function(SOURCE, "const VkTexImage *vk_texture_by_id(")
        + srccut.function(SOURCE, "uint32_t vk_texture_precheck_batch(")
        + srccut.function(SOURCE, "const VkTexImage *vk_texture_by_id_locked(")
        + srccut.function(SOURCE, "int vk_sampler_by_id_shared(")
        + srccut.function(SOURCE, "int vk_sampler_point_by_id_shared(")
        + srccut.function(SOURCE, "int vk_sampler_game_by_id_shared(")
    )
    put = srccut.function(PREFETCH, "static int pf_put(")
    return srccut.build(tmp_path_factory.mktemp("slots_rw"), RW_HARNESS, {"rw_slots.inc": cut, "pf_put.inc": put})


def test_shared_slot_and_sampler_fast_paths(rw_exe: Path) -> None:
    r = srccut.run(rw_exe)
    assert r.returncode == 0, f"rc={r.returncode} stdout={r.stdout} stderr={r.stderr}"


# The scene's samplers (vk_sampler_scene_*) over a sampler_for that only says which bias it was asked for.
SCENE = r"""
#include <stdint.h>
#include <stdio.h>
typedef uint64_t VkSampler;
typedef struct { int x; } VkCtx;
#define VK_NULL_HANDLE ((VkSampler)0)
#include "nvn_enums.inc"
typedef struct { uint8_t minf, cmp_mode; float lod_bias; } samp_par;
typedef struct { samp_par p; VkSampler s, sp, sg, ss; uint8_t used; } SampSlot;
static SampSlot buf[4], *sslots = buf;
static int nsslots = 4;
static uint32_t samp_gen;
static void lock_slots(void) {}
static void unlock_slots(void) {}
static VkCtx *vk_ctx(void) { static VkCtx c; return &c; }
static VkSampler sampler_for(VkCtx *c, const samp_par *s, int raise) {
    (void)c;
    return (VkSampler)(1000 + (int)(s->lod_bias * 100)) * (raise ? 1 : 0);
}
#include "scene.inc"
int main(void) {
    buf[0] = (SampSlot){.p = {NVN_MIN_FILTER_LINEAR_MIPMAP_LINEAR, 0, 0.5f}, .used = 1};
    buf[1] = (SampSlot){.p = {NVN_MIN_FILTER_LINEAR_MIPMAP_LINEAR, 1, 0}, .used = 1};   // a shadow map's
    buf[2] = (SampSlot){.p = {NVN_MIN_FILTER_LINEAR, 0, 0}, .used = 1};
    for (int k = 0; k < 3; k++) {
        VkSampler v = 7;
        vk_sampler_scene_bias(k ? -1.f : 0.f);
        printf("%u %d", samp_gen, vk_sampler_scene_by_id_shared(0, &v));
        for (int i = 0; i < 4; i++) printf(" %d", (int)vk_sampler_scene_by_id_locked(i));
        printf(" %d\n", vk_sampler_scene_by_id_shared(0, &v));
    }
    return 0;
}
"""


def test_the_scene_samplers_take_the_bias_on_top_of_the_games(tmp_path: Path) -> None:
    enums = srccut.between(NVN, "typedef enum {\n    NVN_MIN_FILTER_NEAREST", "} NVNminFilter;") + "} NVNminFilter;\n"
    cut = srccut.between(SOURCE, "static float scene_bias;", "int vk_sampler_game_by_id_shared(")
    exe = srccut.build(tmp_path, SCENE, {"nvn_enums.inc": enums, "scene.inc": cut})
    assert srccut.run(exe).stdout.splitlines() == [
        "0 0 1050 1000 1000 0 1",
        "1 0 950 1000 1000 0 1",  # a new bias: every kept sampler and descriptor is asked for again
        "1 1 950 1000 1000 0 1",  # the same one: nothing changes
    ]


RESOLVE_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int swizzle_r, swizzle_g, swizzle_b, swizzle_a, format; } nvn_texdesc;
typedef struct { nvn_texdesc d; void *mem; } tex_t;
typedef struct { uint8_t swz[4]; uint16_t format; uint8_t set_swizzle, set_format; } view_t;
typedef struct { uint64_t addr; int shape, swizzle; } TexKey;
typedef struct { int vk; } TexVkFormat;
typedef struct Tex { TexKey key; struct { uint8_t swz[4]; int format; } pub; uint8_t pf, released; struct Tex *next_at; } Tex;
typedef struct { tex_t t; view_t v; int has_view; } TexSlot;
enum { NVN_TEXTURE_SWIZZLE_R = 2, NVN_TEXTURE_SWIZZLE_G, NVN_TEXTURE_SWIZZLE_B, NVN_TEXTURE_SWIZZLE_A };
static int by_key, by_addr;
static Tex pool[8], *first_at, made;
static void make_key(const tex_t *t, TexKey *k) { *k = (TexKey){(uintptr_t)t->mem, t->d.format, 0}; }
static Tex *nvn_hm_get(int *m, const void *k) {
    if (m == &by_addr) return first_at;
    for (Tex *p = first_at; p; p = p->next_at) if (!memcmp(&p->key, k, sizeof p->key)) return p;
    return NULL;
}
static int same_but_swizzle(const TexKey *a, const TexKey *b) { return a->shape == b->shape && a->swizzle != b->swizzle; }
static Tex *released_newest(const TexKey *k) { (void)k; return NULL; }
static Tex *entry_of(const tex_t *t) { (void)t; return &made; }
static int tex_vk_format(int f, TexVkFormat *o) { o->vk = f; return 1; }
static int vk_srgb_twin(int f) { (void)f; return -1; }
#include "resolve.inc"

// the entries at the slot's address, newest first: SHAPE[s: another swizzle][p: made ahead][r: released]; the slot's is 1
int main(int argc, char **argv) {
    TexSlot s = {.t = {.d = {.format = 1}, .mem = (void *)0x1000}};
    for (int i = argc - 1; i > 0; i--) {
        Tex *e = &pool[i];
        *e = (Tex){.key = {0x1000, atoi(argv[i]), strchr(argv[i], 's') != NULL}, .pf = strchr(argv[i], 'p') != NULL,
                   .released = strchr(argv[i], 'r') != NULL, .next_at = first_at};
        first_at = e;
    }
    view_t v;
    int hv;
    Tex *e = slot_resolve(&s, &v, &hv);
    printf("%s\n", e == &made ? "made now" : e ? argv[e - pool] : "none");
    return 0;
}
"""


@pytest.fixture(scope="module")
def resolve_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static Tex *slot_resolve(")
    return srccut.build(tmp_path_factory.mktemp("resolve"), RESOLVE_HARNESS, {"resolve.inc": cut})


@pytest.mark.parametrize(
    ("there", "shows"),
    [
        ([], "made now"),
        (["2", "1"], "1"),  # its own, used before
        (["1p"], "1p"),  # its own, made ahead: nothing else is there
        (["2p", "1p"], "1p"),
        (["2", "1p"], "2"),  # a render target made there since the bind
        (["2", "1s", "1p"], "1s"),
        (["2p"], "made now"),  # another slot's, never used
        (["2p", "3", "1r"], "3"),  # finalized: the live one, not what was made ahead for another slot
        (["2p", "1r"], "1r"),
    ],
)
def test_what_a_slot_shows(resolve_exe: Path, there: list[str], shows: str) -> None:
    r = srccut.run(resolve_exe, *there)
    assert r.returncode == 0 and r.stdout.strip() == shows, r.stderr
