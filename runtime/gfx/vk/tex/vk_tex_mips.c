// MKW_TEX_MIP_CENSUS=1 (diagnosis, off by default): what dropping a texture's top one or two mip levels would save, the
// figure kart-recomp's HOST_TEX_SCALE idea (projects of rendimiento/kart-recomp) needs before any code. Counted at each
// image creation, in the game's own format sizes (nvn_fmt_bpb: an ASTC texture recompressed to BC7 or BC1 takes
// another size in VRAM), over every texture made, freed or not: an upper bound for a capture replay, which makes each
// of its textures once. Candidates as that plan lists them: 2D or 2D array, one sample, two levels or more, not depth,
// not SPARSE / LINEAR / DISPLAY / VIDEO_DECODE, and a side of 128 or more (64 after dropping one level). Uncompressed
// and block-compressed candidates are counted apart, since the plan leaves the compressed ones out. Printed at the end
// (vk_tex_pool_stop).
#include "vk_tex_internal.h"
#include "cfg.h"
#include "host.h"
#include "nvn_tex.h"

static int on = -1;
static PlatMutex mip_lock = PLAT_MUTEX_INIT;
typedef struct { uint64_t n, all, l0, l1; } MipSum;
static MipSum every, plain, packed;   // every texture; candidates uncompressed; candidates block-compressed

static uint64_t level_bytes(uint32_t w, uint32_t h, uint32_t dl, uint32_t l, int bpb, int bw, int bh) {
    uint64_t lw = w >> l ? w >> l : 1, lh = h >> l ? h >> l : 1;
    return (lw + (uint64_t)bw - 1) / (uint64_t)bw * ((lh + (uint64_t)bh - 1) / (uint64_t)bh) * (uint64_t)bpb * dl;
}

void vk_tex_mip_note(const nvn_texdesc *d, VkImageType type, uint32_t w, uint32_t h, uint32_t depth_layers,
                     uint32_t levels, uint32_t samples, int depth_stencil) {
    if (on < 0) {
        const char *v = cfg_get("MKW_TEX_MIP_CENSUS");
        on = v && *v && *v != '0';
        if (on) rt_log("vk: texture mip census on (MKW_TEX_MIP_CENSUS): top-level bytes of each texture made");
    }
    if (!on) return;
    int bw = 1, bh = 1, bpb = nvn_fmt_bpb(d->format, &bw, &bh);
    if (bpb <= 0) return;
    uint64_t all = 0;
    for (uint32_t l = 0; l < levels; l++) all += level_bytes(w, h, depth_layers, l, bpb, bw, bh);
    uint64_t l0 = level_bytes(w, h, depth_layers, 0, bpb, bw, bh);
    uint64_t l1 = levels > 1 ? level_bytes(w, h, depth_layers, 1, bpb, bw, bh) : 0;
    uint32_t side = w > h ? w : h;
    int cand = type == VK_IMAGE_TYPE_2D && samples == 1 && levels >= 2 && !depth_stencil && side >= 128 &&
               !(d->flags & (NVN_TEXTURE_FLAGS_SPARSE | NVN_TEXTURE_FLAGS_LINEAR | NVN_TEXTURE_FLAGS_DISPLAY |
                             NVN_TEXTURE_FLAGS_VIDEO_DECODE | NVN_TEXTURE_FLAGS_LINEAR_RENDER_TARGET));
    plat_mutex_lock(&mip_lock);
    every.n++, every.all += all, every.l0 += l0, every.l1 += l1;
    if (cand) {
        MipSum *s = bw > 1 || bh > 1 ? &packed : &plain;
        s->n++, s->all += all, s->l0 += l0, s->l1 += l1 * (levels >= 3 && side >= 256);
    }
    plat_mutex_unlock(&mip_lock);
}

void vk_tex_mip_log(void) {
    if (on <= 0) return;
    plat_mutex_lock(&mip_lock);
    MipSum e = every, p = plain, k = packed;
    plat_mutex_unlock(&mip_lock);
    const double M = 1048576.0;
    rt_log("vk: texture mip census: %llu textures made, %.0f MiB; uncompressed candidates %llu, %.0f MiB: one level "
           "less saves %.0f MiB, two %.0f MiB; compressed candidates %llu, %.0f MiB: one level less %.0f MiB, two %.0f MiB",
           (unsigned long long)e.n, e.all / M, (unsigned long long)p.n, p.all / M, p.l0 / M, (p.l0 + p.l1) / M,
           (unsigned long long)k.n, k.all / M, k.l0 / M, (k.l0 + k.l1) / M);
}
