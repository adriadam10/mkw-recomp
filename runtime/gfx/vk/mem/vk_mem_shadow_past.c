#include <stdlib.h>

#include "host.h"
#include "platform/platform.h"
#include "vk.h"
#include "vk_mem_internal.h"

// ---------------------------------------------------------------- a shadow copy past MKW_GPU_MEM_LIMIT
// VMA refuses a shadow over the memory cap (MKW_GPU_MEM_LIMIT) and the pool was imported instead. On Mesa under Linux an
// import is a kernel userptr: a submission that names one is refused when its guest pages changed under it, and RADV
// reports that as a lost device (import_needs_write, vk_mem_back.c). The pools that end there are small: over 25 runs on
// a Radeon 660M capped at 4096 MiB (22-26/12/2026), 1 to 43 pools each, 90 MiB at most in all and 29 MiB the largest. So they get their
// shadow outside VMA's account, in an allocation of their own, up to PAST_CAP_MIB in all; the pool of 2.4 GB that the
// cap is there for is still imported. The idea is FZFr's (GPL-3.0; none of its code).
#define PAST_CAP_MIB 256

static int64_t past_bytes;   // atomic

// Cached and coherent, as the shadow the CPU reads every frame wants: without such a type the pool is imported.
static int cached_type(const VkCtx *c, uint32_t bits) {
    const VkMemoryPropertyFlags want =
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT;
    for (uint32_t i = 0; i < c->mem_props.memoryTypeCount; i++)
        if ((bits >> i & 1) && (c->mem_props.memoryTypes[i].propertyFlags & want) == want) return (int)i;
    return -1;
}

int shadow_pool_past_cap(VkCtx *c, PoolRec *r, uint64_t addr, uint64_t size) {
    r->import_lo = addr & ~0xfffull;
    r->import_hi = (addr + size + 0xfff) & ~0xfffull;
    const int64_t n = (int64_t)(r->import_hi - r->import_lo);
    if (__atomic_add_fetch(&past_bytes, n, __ATOMIC_RELAXED) > (int64_t)PAST_CAP_MIB << 20) {
        __atomic_sub_fetch(&past_bytes, n, __ATOMIC_RELAXED);
        return 0;
    }
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = (VkDeviceSize)n, .usage = pool_usage(c),
                             .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer buf = VK_NULL_HANDLE;
    VkDeviceMemory mem = VK_NULL_HANDLE;
    void *map = NULL;
    VkResult res = vkCreateBuffer(c->device, &bi, NULL, &buf);
    if (res == VK_SUCCESS) {
        VkMemoryRequirements req;
        vkGetBufferMemoryRequirements(c->device, buf, &req);
        VkMemoryDedicatedAllocateInfo ded = {.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, .buffer = buf};
        VkMemoryAllocateFlagsInfo fl;
        VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = vk_bda_chain(&ded, &fl),
                                   .allocationSize = req.size};
        int type = cached_type(c, req.memoryTypeBits);
        ai.memoryTypeIndex = (uint32_t)type;
        res = type < 0 ? VK_ERROR_FEATURE_NOT_PRESENT : vkAllocateMemory(c->device, &ai, NULL, &mem);
        if (res == VK_SUCCESS) res = vkBindBufferMemory(c->device, buf, mem, 0);
        if (res == VK_SUCCESS) res = vkMapMemory(c->device, mem, 0, VK_WHOLE_SIZE, 0, &map);
    }
    if (res != VK_SUCCESS) {
        rt_log("vk: pool %#llx+%#llx: no shadow past the memory cap either (%d)", (unsigned long long)addr,
               (unsigned long long)size, (int)res);
        if (buf) vkDestroyBuffer(c->device, buf, NULL);
        if (mem) vkFreeMemory(c->device, mem, NULL);
        __atomic_sub_fetch(&past_bytes, n, __ATOMIC_RELAXED);
        return 0;
    }
    r->buf = buf, r->smem = mem, r->smap = map, r->snc = 0;
    shadow_fill(r);
    static int32_t count;
    int32_t k = plat_inc32(&count);
    if (k <= 4 || !(k & (k - 1)))
        rt_log("vk: pool %#llx+%#llx: its shadow goes past the memory cap (%d so far, %.0f MiB now)", (unsigned long long)addr,
               (unsigned long long)size, k, (double)__atomic_load_n(&past_bytes, __ATOMIC_RELAXED) / 1048576.0);
    return 1;
}

// destroy_rec, after the buffer went; freeing the memory unmaps it.
void shadow_past_release(VkCtx *c, PoolRec *r) {
    vkFreeMemory(c->device, r->smem, NULL);
    r->smem = VK_NULL_HANDLE;
    __atomic_sub_fetch(&past_bytes, (int64_t)(r->import_hi - r->import_lo), __ATOMIC_RELAXED);
}
