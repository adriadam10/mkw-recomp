// MKW_FXAA: shaders/aa/fxaa.comp over the tonemapped race, written back into the game's image before its SMAA blend
// samples it (vk_temporal.c vk_tmp_draw, which follows that draw). The HUD is drawn later, into another target, so text
// is not smoothed. The shader writes an image of its own (vk_picpass.c), blitted back: the game's formats need no
// storage support.
#include <string.h>

#include "cfg.h"
#include "fxaa_spv.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_fxaa.h"
#include "vk_picpass.h"
#include "vk_rec.h"

static VkPicPass F = {.name = "fxaa", .spv = fxaa_spv, .spv_size = sizeof fxaa_spv,
                      .format = VK_FORMAT_R16G16B16A16_SFLOAT, .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT};
static PlatMutex lock = PLAT_MUTEX_INIT;   // the chunk threads of MKW_REPLAY_PAR

int vk_fxaa_on(void) {
    static unsigned seen = ~0u;
    static int on;
    unsigned v = cfg_version();
    if (v != __atomic_load_n(&seen, __ATOMIC_ACQUIRE)) {
        __atomic_store_n(&on, !strcmp(cfg_value("MKW_FXAA"), "on"), __ATOMIC_RELAXED);
        __atomic_store_n(&seen, v, __ATOMIC_RELEASE);
    }
    return __atomic_load_n(&on, __ATOMIC_RELAXED);
}

static void memory_barrier(VkCommandBuffer cb) {
    VkMemoryBarrier2 mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2,
                           .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                           .srcAccessMask = VK_ACCESS_2_MEMORY_WRITE_BIT,
                           .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                           .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &mb};
    vkCmdPipelineBarrier2(cb, &di);
}

int vk_fxaa_apply(VkExec *ex, VkImage img, VkImageView view, VkFormat fmt, VkImageUsageFlags usage, uint32_t w,
                  uint32_t h) {
    plat_mutex_lock(&lock);
    VkFormatProperties fp;
    vkGetPhysicalDeviceFormatProperties(vk_ctx()->phys, fmt, &fp);
    int fresh = 0, ok = view && (usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT) &&
                        (fp.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_DST_BIT) && vk_picpass_init(&F);
    if (ok) {
        vk_exec_pass_end(ex);
        vk_exec_barrier(ex);
        ok = vk_picpass_image(&F, ex, w, h, &fresh);
        if (ok) {
            vk_picpass_run(&F, ex, view, NULL, (w + 7) / 8, (h + 7) / 8);
            memory_barrier(ex->cb);
            VkImageBlit bl = {{VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {{0, 0, 0}, {(int32_t)w, (int32_t)h, 1}},
                              {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {{0, 0, 0}, {(int32_t)w, (int32_t)h, 1}}};
            vkCmdBlitImage(ex->cb, F.img, VK_IMAGE_LAYOUT_GENERAL, img, VK_IMAGE_LAYOUT_GENERAL, 1, &bl,
                           VK_FILTER_NEAREST);
            memory_barrier(ex->cb);
        }
        // The draw that called this is still to be recorded and its pass was open: without this it went outside of any
        // (vkCmdDraw-renderpass) and the race was black under the HUD.
        vk_exec_pass_begin(ex);
    }
    static int told;
    if (!told) {
        told = 1;
        rt_log("fxaa: %ux%u picture of format %d: %s", w, h, (int)fmt, ok ? "on" : "cannot be smoothed here");
    }
    plat_mutex_unlock(&lock);
    return ok;
}
