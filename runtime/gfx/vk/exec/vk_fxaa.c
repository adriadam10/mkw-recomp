// MKW_FXAA: shaders/aa/fxaa.comp over the tonemapped race, written back into the game's image before its SMAA blend
// samples it (vk_temporal.c vk_tmp_draw, which follows that draw). The HUD is drawn later, into another target, so text
// is not smoothed. The shader writes an image of its own, blitted back: the game's formats need no storage support.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "fxaa_spv.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_fxaa.h"
#include "vk_rec.h"

static struct {
    int tried;
    VkDescriptorSetLayout dsl;
    VkPipelineLayout layout;
    VkPipeline pipe;
    VkSampler samp;
    PFN_vkCmdPushDescriptorSetKHR push;
    VkImage img;
    VmaAllocation mem;
    VkImageView view;
    uint32_t w, h;   // grows only: the game's dynamic resolution moves the size every few frames
} F;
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

static int fxaa_init(void) {
    if (F.tried) return F.pipe != VK_NULL_HANDLE;
    F.tried = 1;
    const VkCtx *c = vk_ctx();
    F.push = (PFN_vkCmdPushDescriptorSetKHR)vkGetDeviceProcAddr(c->device, "vkCmdPushDescriptorSetKHR");
    VkDescriptorSetLayoutBinding b[2] = {
        {0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL}};
    VkDescriptorSetLayoutCreateInfo dci = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
                                           .flags = VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR,
                                           .bindingCount = 2, .pBindings = b};
    VkSamplerCreateInfo si = {.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO, .magFilter = VK_FILTER_LINEAR,
                              .minFilter = VK_FILTER_LINEAR, .mipmapMode = VK_SAMPLER_MIPMAP_MODE_NEAREST,
                              .addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
                              .addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
                              .addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE};
    VkShaderModuleCreateInfo mi = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = sizeof fxaa_spv,
                                   .pCode = fxaa_spv};
    VkShaderModule m = VK_NULL_HANDLE;
    VkPipelineLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1,
                                     .pSetLayouts = &F.dsl};
    if (F.push && vkCreateDescriptorSetLayout(c->device, &dci, NULL, &F.dsl) == VK_SUCCESS &&
        vkCreatePipelineLayout(c->device, &li, NULL, &F.layout) == VK_SUCCESS &&
        vkCreateSampler(c->device, &si, NULL, &F.samp) == VK_SUCCESS &&
        vkCreateShaderModule(c->device, &mi, NULL, &m) == VK_SUCCESS) {
        VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
                                          .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                                                    .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = m, .pName = "main"},
                                          .layout = F.layout};
        if (vkCreateComputePipelines(c->device, VK_NULL_HANDLE, 1, &ci, NULL, &F.pipe) != VK_SUCCESS)
            F.pipe = VK_NULL_HANDLE;
        vkDestroyShaderModule(c->device, m, NULL);
    }
    if (!F.pipe) rt_log("fxaa: could not be set up: off");
    return F.pipe != VK_NULL_HANDLE;
}

typedef struct { VkImage img; VmaAllocation mem; VkImageView view; } Gone;
static void gone_free(void *arg) {   // completion thread
    Gone *g = arg;
    const VkCtx *c = vk_ctx();
    if (c) vkDestroyImageView(c->device, g->view, NULL), vmaDestroyImage(c->vma, g->img, g->mem);
    free(g);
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

// The pass's own image, at least w x h, in GENERAL.
static int scratch(VkExec *ex, uint32_t w, uint32_t h) {
    if (F.img && F.w >= w && F.h >= h) return 1;
    const VkCtx *c = vk_ctx();
    if (w < F.w) w = F.w;
    if (h < F.h) h = F.h;
    if (F.img) {
        Gone *g = malloc(sizeof *g);
        if (!g) rt_fatal("fxaa: out of memory");
        *g = (Gone){F.img, F.mem, F.view};
        vk_completion_add(ex->fence, gone_free, g);
        F.img = VK_NULL_HANDLE;
    }
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                            .format = VK_FORMAT_R16G16B16A16_SFLOAT, .extent = {w, h, 1}, .mipLevels = 1,
                            .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
                            .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    if (vmaCreateImage(c->vma, &ci, &ai, &F.img, &F.mem, NULL) != VK_SUCCESS) return F.img = VK_NULL_HANDLE, 0;
    VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = F.img,
                                .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = ci.format,
                                .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    if (vkCreateImageView(c->device, &vi, NULL, &F.view) != VK_SUCCESS) {
        vmaDestroyImage(c->vma, F.img, F.mem);
        return F.img = VK_NULL_HANDLE, 0;
    }
    F.w = w, F.h = h;
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                               .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstAccessMask = VK_ACCESS_2_MEMORY_WRITE_BIT,
                               .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                               .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .image = F.img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                           .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(ex->cb, &di);
    return 1;
}

int vk_fxaa_apply(VkExec *ex, VkImage img, VkImageView view, VkFormat fmt, VkImageUsageFlags usage, uint32_t w,
                  uint32_t h) {
    plat_mutex_lock(&lock);
    VkFormatProperties fp;
    vkGetPhysicalDeviceFormatProperties(vk_ctx()->phys, fmt, &fp);
    int ok = view && (usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT) &&
             (fp.optimalTilingFeatures & VK_FORMAT_FEATURE_BLIT_DST_BIT) && fxaa_init();
    if (ok) {
        vk_exec_pass_end(ex);
        vk_exec_barrier(ex);
        ok = scratch(ex, w, h);
    }
    static int told;
    if (!told) {
        told = 1;
        rt_log("fxaa: %ux%u picture of format %d: %s", w, h, (int)fmt, ok ? "on" : "cannot be smoothed here");
    }
    if (ok) {
        VkDescriptorImageInfo in = {F.samp, view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo out = {VK_NULL_HANDLE, F.view, VK_IMAGE_LAYOUT_GENERAL};
        VkWriteDescriptorSet wr[2] = {
            {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 0, .descriptorCount = 1,
             .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, .pImageInfo = &in},
            {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 1, .descriptorCount = 1,
             .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, .pImageInfo = &out}};
        vkCmdBindPipeline(ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, F.pipe);
        rec_push(F.push, ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, F.layout, 0, 2, wr);
        vkCmdDispatch(ex->cb, (w + 7) / 8, (h + 7) / 8, 1);
        memory_barrier(ex->cb);
        VkImageBlit bl = {{VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {{0, 0, 0}, {(int32_t)w, (int32_t)h, 1}},
                          {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, {{0, 0, 0}, {(int32_t)w, (int32_t)h, 1}}};
        vkCmdBlitImage(ex->cb, F.img, VK_IMAGE_LAYOUT_GENERAL, img, VK_IMAGE_LAYOUT_GENERAL, 1, &bl, VK_FILTER_NEAREST);
        memory_barrier(ex->cb);
        ex->recorded++;
        ex->dirty = VK_EXEC_DIRTY_ALL;
        // The draw that called this is still to be recorded and its pass was open: without this it went outside of any
        // (vkCmdDraw-renderpass) and the race was black under the HUD.
        vk_exec_pass_begin(ex);
    }
    plat_mutex_unlock(&lock);
    return ok;
}
