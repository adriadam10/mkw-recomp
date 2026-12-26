// See vk_picpass.h.
#include "vk_picpass.h"

#include <stdlib.h>

#include "host.h"
#include "vk_rec.h"

int vk_picpass_init(VkPicPass *p) {
    if (p->tried) return p->pipe != VK_NULL_HANDLE;
    p->tried = 1;
    const VkCtx *c = vk_ctx();
    p->push = (PFN_vkCmdPushDescriptorSetKHR)vkGetDeviceProcAddr(c->device, "vkCmdPushDescriptorSetKHR");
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
    VkShaderModuleCreateInfo mi = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = p->spv_size,
                                   .pCode = p->spv};
    VkShaderModule m = VK_NULL_HANDLE;
    VkPushConstantRange pc = {VK_SHADER_STAGE_COMPUTE_BIT, 0, p->push_size};
    VkPipelineLayoutCreateInfo li = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1,
                                     .pSetLayouts = &p->dsl, .pushConstantRangeCount = p->push_size != 0,
                                     .pPushConstantRanges = &pc};
    if (p->push && vkCreateDescriptorSetLayout(c->device, &dci, NULL, &p->dsl) == VK_SUCCESS &&
        vkCreatePipelineLayout(c->device, &li, NULL, &p->layout) == VK_SUCCESS &&
        vkCreateSampler(c->device, &si, NULL, &p->samp) == VK_SUCCESS &&
        vkCreateShaderModule(c->device, &mi, NULL, &m) == VK_SUCCESS) {
        VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
                                          .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                                                    .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = m, .pName = "main"},
                                          .layout = p->layout};
        if (vkCreateComputePipelines(c->device, VK_NULL_HANDLE, 1, &ci, NULL, &p->pipe) != VK_SUCCESS)
            p->pipe = VK_NULL_HANDLE;
        vkDestroyShaderModule(c->device, m, NULL);
    }
    if (!p->pipe) rt_log("%s: could not be set up: off", p->name);
    return p->pipe != VK_NULL_HANDLE;
}

typedef struct { VkImage img; VmaAllocation mem; VkImageView view; } Gone;
static void gone_free(void *arg) {   // completion thread
    Gone *g = arg;
    const VkCtx *c = vk_ctx();
    if (c) vkDestroyImageView(c->device, g->view, NULL), vmaDestroyImage(c->vma, g->img, g->mem);
    free(g);
}

int vk_picpass_image(VkPicPass *p, VkExec *ex, uint32_t w, uint32_t h, int *fresh) {
    if (p->img && p->w >= w && p->h >= h) return 1;
    const VkCtx *c = vk_ctx();
    if (w < p->w) w = p->w;
    if (h < p->h) h = p->h;
    if (p->img) {
        Gone *g = malloc(sizeof *g);
        if (!g) rt_fatal("%s: out of memory", p->name);
        *g = (Gone){p->img, p->mem, p->view};
        vk_completion_add(ex->fence, gone_free, g);
        p->img = VK_NULL_HANDLE;
    }
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                            .format = p->format, .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 1,
                            .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_STORAGE_BIT | p->usage, .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    if (vmaCreateImage(c->vma, &ci, &ai, &p->img, &p->mem, NULL) != VK_SUCCESS) return p->img = VK_NULL_HANDLE, 0;
    VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = p->img,
                                .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = ci.format,
                                .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    if (vkCreateImageView(c->device, &vi, NULL, &p->view) != VK_SUCCESS) {
        vmaDestroyImage(c->vma, p->img, p->mem);
        return p->img = VK_NULL_HANDLE, 0;
    }
    p->w = w, p->h = h, *fresh = 1;
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                               .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstAccessMask = VK_ACCESS_2_MEMORY_WRITE_BIT,
                               .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                               .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .image = p->img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1,
                           .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(ex->cb, &di);
    return 1;
}

void vk_picpass_run(VkPicPass *p, VkExec *ex, VkImageView view, const void *push, uint32_t gx, uint32_t gy) {
    VkDescriptorImageInfo in = {p->samp, view, VK_IMAGE_LAYOUT_GENERAL};
    VkDescriptorImageInfo out = {VK_NULL_HANDLE, p->view, VK_IMAGE_LAYOUT_GENERAL};
    VkWriteDescriptorSet wr[2] = {
        {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 0, .descriptorCount = 1,
         .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, .pImageInfo = &in},
        {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 1, .descriptorCount = 1,
         .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, .pImageInfo = &out}};
    vkCmdBindPipeline(ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, p->pipe);
    rec_push(p->push, ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, p->layout, 0, 2, wr);
    if (push) vkCmdPushConstants(ex->cb, p->layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, p->push_size, push);
    vkCmdDispatch(ex->cb, gx, gy, 1);
    ex->recorded++;
    ex->dirty = VK_EXEC_DIRTY_ALL;
}
