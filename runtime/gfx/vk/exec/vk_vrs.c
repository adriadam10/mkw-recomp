// MKW_VRS: shaders/vrs/vrs_mask.comp reads the tonemapped race where the game's SMAA blend does (vk_temporal.c
// vk_tmp_draw follows that draw) and leaves a shading rate for each tile; the next frame's race passes take it as their
// shading rate attachment (vk_exec_pass_begin). Every pipeline is made to accept one (vk_pipeline.c, vk_pipe_gpl.c):
// without the attachment it shades every pixel. The idea of a mask from the frame's own contrast is Longshot's
// (4b504610, GPL-3.0: no code taken).
// A frame with two blends is a split screen, whose views share one size: no mask, for it would be another view's.
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_picpass.h"
#include "vk_stereo.h"
#include "vk_vrs.h"
#include "vrs_mask_spv.h"

#define SPARE 2           // tiles of the mask past the picture: the game's dynamic resolution may grow it next frame
#define SPLIT_FRAMES 60   // frames without a mask after a split screen's

typedef struct { VkImageView view; uint32_t w, h; } Mask;   // the picture it was made from; view NULL: none

static VkPicPass P = {.name = "vrs", .spv = vrs_mask_spv, .spv_size = sizeof vrs_mask_spv, .push_size = 20,
                      .format = VK_FORMAT_R8_UINT, .usage = VK_IMAGE_USAGE_FRAGMENT_SHADING_RATE_ATTACHMENT_BIT_KHR};
static struct {
    Mask now, next;     // this frame's passes read now; the blend writes next, vk_vrs_present moves it
    int blends, split;
    uint64_t passes, masks;
} V;
static PlatMutex lock = PLAT_MUTEX_INIT;   // the chunk threads of MKW_REPLAY_PAR

void vk_vrs_mask(VkExec *ex, VkImageView view, uint32_t w, uint32_t h) {
    const uint32_t tile = vk_ctx()->vrs_tile;
    if (!tile || !view) return;
    plat_mutex_lock(&lock);
    if (++V.blends > 1) V.next.view = VK_NULL_HANDLE, V.split = SPLIT_FRAMES;
    if (V.split || vk_st_planned() || !vk_picpass_init(&P)) {
        plat_mutex_unlock(&lock);
        return;
    }
    const uint32_t tw = (w + tile - 1) / tile + SPARE, th = (h + tile - 1) / tile + SPARE;
    vk_exec_pass_end(ex);
    vk_exec_barrier(ex);
    int fresh = !V.now.view || V.now.w != w || V.now.h != h;
    const VkImageView before = P.view;
    const int made = vk_picpass_image(&P, ex, tw, th, &fresh);
    if (P.view != before) V.now.view = VK_NULL_HANDLE;   // it goes with this submission: no later pass takes it
    if (made) {
        struct { int32_t w, h, tile; float limit; int32_t fresh; } pc = {
            (int32_t)w, (int32_t)h, (int32_t)tile, !strcmp(cfg_value("MKW_VRS"), "performance") ? 0.10f : 0.05f, fresh};
        vk_picpass_run(&P, ex, view, &pc, (tw + 7) / 8, (th + 7) / 8);
        vk_exec_barrier(ex);
        V.next = (Mask){P.view, w, h};
        if (!V.masks++) rt_log("vrs: the race at %ux%u shaded by its own contrast, tiles of %u pixels", w, h, tile);
    }
    vk_exec_pass_begin(ex);   // the caller's draw is still to come
    plat_mutex_unlock(&lock);
}

// Whether a mask made from a mw x mh picture serves a pass of w x h: the same size, or a step of the game's dynamic
// resolution away, which moves a tile's content by less than the tiles left over.
static int mask_fits(uint32_t mw, uint32_t mh, uint32_t w, uint32_t h, uint32_t tile) {
    const uint32_t dw = w > mw ? w - mw : mw - w, dh = h > mh ? h - mh : mh - h;
    return dw < SPARE * tile && dh < SPARE * tile;
}

// Whether a pass draws the race: into a depth buffer, or into several targets at once. The HUD's, which may be as large
// as the race, has one target and no depth.
static int race_pass(int depth, uint32_t ncolor, uint32_t layers) {
    return layers == 1 && ncolor && (depth || ncolor > 1);
}

const void *vk_vrs_attach(const VkExec *ex, VkRenderingFragmentShadingRateAttachmentInfoKHR *a, const void *next) {
    const uint32_t tile = vk_ctx()->vrs_tile;
    if (!tile || !V.now.view || !race_pass(ex->pass_depth != 0, ex->pass_ncolor, ex->pass_layers) ||
        !mask_fits(V.now.w, V.now.h, ex->pass_w, ex->pass_h, tile) || vk_exec_sec_wanted())
        return next;
    *a = (VkRenderingFragmentShadingRateAttachmentInfoKHR){
        .sType = VK_STRUCTURE_TYPE_RENDERING_FRAGMENT_SHADING_RATE_ATTACHMENT_INFO_KHR, .pNext = next,
        .imageView = V.now.view, .imageLayout = VK_IMAGE_LAYOUT_GENERAL, .shadingRateAttachmentTexelSize = {tile, tile}};
    __atomic_fetch_add(&V.passes, 1, __ATOMIC_RELAXED);
    return a;
}

void vk_vrs_present(void) {
    if (!vk_ctx() || !vk_ctx()->vrs_tile) return;
    plat_mutex_lock(&lock);
    V.now = V.next, V.next.view = VK_NULL_HANDLE;
    V.blends = 0;
    if (V.split) V.split--;
    static uint64_t frames;
    if (!(++frames % 1800))
        rt_log("vrs: %llu masks and %llu passes shaded by one in %llu frames", (unsigned long long)V.masks,
               (unsigned long long)V.passes, (unsigned long long)frames);
    plat_mutex_unlock(&lock);
}
