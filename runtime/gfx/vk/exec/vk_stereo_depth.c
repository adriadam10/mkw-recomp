// Stereoscopic 3D: how far away what each view shows is (st_depth.comp), measured on the left eye's finished depth buffer
// and read back once the GPU is done with the frame, for the automatic convergence (vk_stereo_auto.c). Nothing waits for
// it: a frame that finds every slot still in flight is not measured.
#include <string.h>

#include "host.h"
#include "vk_stereo.h"

#include "st_depth_spv.h"

enum { SLOTS = 6, SLOT_BYTES = VK_ST_VIEWS * ST_BINS * 4 };
enum { FREE, WAITING, READY };
static struct {
    int ok;   // 0 not tried, 1 made, -1 failed
    VkDescriptorSetLayout set;
    VkPipelineLayout layout;
    VkPipeline pipe;
    VkSampler sampler;
    PFN_vkCmdPushDescriptorSetKHR push;
    VkBuffer gpu, host;
    VmaAllocation gpu_mem, host_mem;
    const uint8_t *map;
    struct Slot { int state; uint64_t frame; uint32_t views; } slot[SLOTS];
} M;

static int make(void) {
    VkCtx *c = vk_ctx();
    M.push = (PFN_vkCmdPushDescriptorSetKHR)vkGetDeviceProcAddr(c->device, "vkCmdPushDescriptorSetKHR");
    VkDescriptorSetLayoutBinding b[2] = {
        {0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL}};
    VkDescriptorSetLayoutCreateInfo sl = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
                                          .flags = VK_DESCRIPTOR_SET_LAYOUT_CREATE_PUSH_DESCRIPTOR_BIT_KHR,
                                          .bindingCount = 2, .pBindings = b};
    if (!M.push || vkCreateDescriptorSetLayout(c->device, &sl, NULL, &M.set) != VK_SUCCESS) return 0;
    VkPushConstantRange pr = {VK_SHADER_STAGE_COMPUTE_BIT, 0, 28};
    VkPipelineLayoutCreateInfo pl = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1,
                                     .pSetLayouts = &M.set, .pushConstantRangeCount = 1, .pPushConstantRanges = &pr};
    VkSamplerCreateInfo si = {.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};   // nearest: the shader fetches texels
    VkShaderModuleCreateInfo mi = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = sizeof st_depth_spv,
                                   .pCode = st_depth_spv};
    VkShaderModule m = VK_NULL_HANDLE;
    if (vkCreatePipelineLayout(c->device, &pl, NULL, &M.layout) != VK_SUCCESS ||
        vkCreateSampler(c->device, &si, NULL, &M.sampler) != VK_SUCCESS ||
        vkCreateShaderModule(c->device, &mi, NULL, &m) != VK_SUCCESS)
        return 0;
    VkComputePipelineCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
                                      .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                                                .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = m, .pName = "main"},
                                      .layout = M.layout};
    VkResult r = vkCreateComputePipelines(c->device, VK_NULL_HANDLE, 1, &ci, NULL, &M.pipe);
    vkDestroyShaderModule(c->device, m, NULL);
    if (r != VK_SUCCESS) return 0;
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = SLOTS * SLOT_BYTES,
                             .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_SRC_BIT |
                                      VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    VmaAllocationCreateInfo gi = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    VmaAllocationCreateInfo hi = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_HOST,
                                  .flags = VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT};
    VmaAllocationInfo info;
    if (vmaCreateBuffer(c->vma, &bi, &gi, &M.gpu, &M.gpu_mem, NULL) != VK_SUCCESS) return 0;
    bi.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    if (vmaCreateBuffer(c->vma, &bi, &hi, &M.host, &M.host_mem, &info) != VK_SUCCESS) return 0;
    M.map = info.pMappedData;
    return 1;
}

static void done(void *arg) { __atomic_store_n(&((struct Slot *)arg)->state, READY, __ATOMIC_RELEASE); }

static void barrier(VkCommandBuffer cb, VkPipelineStageFlags2 from, VkAccessFlags2 wrote, VkPipelineStageFlags2 to, VkAccessFlags2 reads) {
    VkMemoryBarrier2 mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2, .srcStageMask = from, .srcAccessMask = wrote,
                           .dstStageMask = to, .dstAccessMask = reads};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &mb};
    vkCmdPipelineBarrier2(cb, &di);
}

void vk_st_measure(VkExec *ex, const VkStView *view, int n, uint64_t frame) {
    if (!M.ok && (M.ok = make() ? 1 : -1) < 0) rt_log("vk_stereo: the depth measurement could not be set up: no automatic convergence");
    if (M.ok < 0 || !n) return;
    // a free slot, or the oldest result: never the newest one, which vk_st_measured hands out
    int at = -1, newest = -1;
    for (int i = 0; i < SLOTS; i++)
        if (__atomic_load_n(&M.slot[i].state, __ATOMIC_ACQUIRE) == READY && (newest < 0 || M.slot[i].frame > M.slot[newest].frame))
            newest = i;
    for (int i = 0; i < SLOTS; i++)
        if (i != newest && __atomic_load_n(&M.slot[i].state, __ATOMIC_ACQUIRE) != WAITING && (at < 0 || M.slot[i].frame < M.slot[at].frame))
            at = i;
    if (at < 0) return;
    struct Slot *s = &M.slot[at];
    VkDeviceSize off = (VkDeviceSize)at * SLOT_BYTES;
    vk_exec_pass_end(ex);
    vk_exec_barrier(ex);
    vkCmdFillBuffer(ex->cb, M.gpu, off, SLOT_BYTES, 0);
    barrier(ex->cb, VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
            VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
    vkCmdBindPipeline(ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, M.pipe);
    s->views = 0;
    for (int i = 0; i < n; i++) {
        const VkTexImage *t = view[i].proj[1] != 0 ? vk_texture_get(view[i].depth) : NULL;
        if (!t || !(t->aspect & VK_IMAGE_ASPECT_DEPTH_BIT) || !(t->usage & VK_IMAGE_USAGE_SAMPLED_BIT)) continue;
        const float *r = view[i].rect;
        struct { float rect[4], proj[2]; uint32_t base; } pc = {
            {0, 0, (float)t->width, (float)t->height}, {view[i].proj[0], view[i].proj[1]}, (uint32_t)i * ST_BINS};
        if (r[0] >= 0 && r[1] >= 0 && r[2] >= 1 && r[3] >= 1 && r[0] + r[2] <= (float)t->width && r[1] + r[3] <= (float)t->height)
            memcpy(pc.rect, r, sizeof pc.rect);
        VkDescriptorImageInfo ii = {M.sampler, vk_exec_target_view(t, t->format, VK_IMAGE_VIEW_TYPE_2D, VK_IMAGE_ASPECT_DEPTH_BIT,
                                                                   0, 0, 1, 0), VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorBufferInfo bi = {M.gpu, off, SLOT_BYTES};
        VkWriteDescriptorSet w[2] = {
            {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 0, .descriptorCount = 1,
             .descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, .pImageInfo = &ii},
            {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstBinding = 1, .descriptorCount = 1,
             .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo = &bi}};
        rec_push(M.push, ex->cb, VK_PIPELINE_BIND_POINT_COMPUTE, M.layout, 0, 2, w);
        vkCmdPushConstants(ex->cb, M.layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, 28, &pc);
        vkCmdDispatch(ex->cb, 16, 9, 1);
        s->views |= 1u << i;
    }
    barrier(ex->cb, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT, VK_PIPELINE_STAGE_2_TRANSFER_BIT,
            VK_ACCESS_2_TRANSFER_READ_BIT);
    VkBufferCopy bc = {off, off, SLOT_BYTES};
    vkCmdCopyBuffer(ex->cb, M.gpu, M.host, 1, &bc);
    barrier(ex->cb, VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT, VK_ACCESS_2_HOST_READ_BIT);
    ex->recorded++;
    vk_exec_barrier(ex);
    vk_exec_draw_forget();   // the replay's own compute pipeline and descriptors are not bound any more
    s->frame = frame;
    __atomic_store_n(&s->state, WAITING, __ATOMIC_RELEASE);
    vk_completion_add(ex->fence, done, s);
}

const uint32_t *vk_st_measured(int view, uint64_t *frame) {
    const struct Slot *s = NULL;
    for (int i = 0; i < SLOTS; i++)
        if (__atomic_load_n(&M.slot[i].state, __ATOMIC_ACQUIRE) == READY && (M.slot[i].views >> view & 1) && (!s || M.slot[i].frame > s->frame))
            s = &M.slot[i];
    if (!s) return NULL;
    VkDeviceSize off = (VkDeviceSize)(s - M.slot) * SLOT_BYTES;
    vmaInvalidateAllocation(vk_ctx()->vma, M.host_mem, off, SLOT_BYTES);
    *frame = s->frame;
    return (const uint32_t *)(const void *)(M.map + off) + view * ST_BINS;
}

void vk_st_measure_shutdown(void) {   // the GPU is idle
    VkDevice d = vk_ctx()->device;
    if (M.pipe) vkDestroyPipeline(d, M.pipe, NULL);
    if (M.layout) vkDestroyPipelineLayout(d, M.layout, NULL);
    if (M.set) vkDestroyDescriptorSetLayout(d, M.set, NULL);
    if (M.sampler) vkDestroySampler(d, M.sampler, NULL);
    if (M.gpu) vmaDestroyBuffer(vk_ctx()->vma, M.gpu, M.gpu_mem);
    if (M.host) vmaDestroyBuffer(vk_ctx()->vma, M.host, M.host_mem);
    memset(&M, 0, sizeof M);
}
