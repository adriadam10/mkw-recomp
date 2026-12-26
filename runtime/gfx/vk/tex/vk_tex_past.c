#include <stdlib.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"

// ---------------------------------------------------------------- images past MKW_GPU_MEM_LIMIT
// An integrated GPU's memory cap is a limit of ours, not the driver's. At a load the heap sits at it while hundreds of
// textures the game let go of wait for the GPU to finish with them, and what is free lies in thousands of pieces: an
// image of 0.4 MiB found none, and vk_mem_relieve waited for the GPU, up to 490 ms in one frame (52 of 122 runs on a
// Radeon 660M at 4096 MiB, 14-26/12/2026). The room was on its way: only the wait was missing. So the image goes past the cap
// into an allocator of its own, MKW_TEX_PAST_MIB in all (default 256; 0: off, the wait as before), whose blocks go back
// to the driver as its images die. Full, the wait is still there. A discrete GPU has no such cap (its heaps stop below
// the driver's budget, and past that Windows moves memory out of VRAM).
#define PAST_MIB 256

static PlatMutex past_lock = PLAT_MUTEX_INIT;
static VmaAllocator past_vma;   // past_lock
static int past_tried;          // past_lock

// Its blocks are 1/8 of the size: VMA's rule for a small heap, which its limit makes of the heap here.
static VmaAllocator past_allocator(const VkCtx *c) {
    plat_mutex_lock(&past_lock);
    if (!past_tried) {
        past_tried = 1;
        const char *e = cfg_get("MKW_TEX_PAST_MIB");
        uint64_t mib = e && *e ? strtoull(e, NULL, 10) : PAST_MIB;
        int capped = c->mem_cap_mib && c->props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
        if (capped && mib) {
            VkDeviceSize limits[VK_MAX_MEMORY_HEAPS];
            for (uint32_t h = 0; h < VK_MAX_MEMORY_HEAPS; h++) limits[h] = mib << 20;
            VmaAllocatorCreateInfo ai = {.physicalDevice = c->phys, .device = c->device, .instance = c->instance,
                                         .vulkanApiVersion = VK_API_VERSION_1_3, .pHeapSizeLimit = limits};
            if (vmaCreateAllocator(&ai, &past_vma) != VK_SUCCESS) past_vma = NULL;
            rt_log("vk: images past the memory cap: %s (%llu MiB, MKW_TEX_PAST_MIB)", past_vma ? "ready" : "no allocator",
                   (unsigned long long)mib);
        }
    }
    VmaAllocator v = past_vma;
    plat_mutex_unlock(&past_lock);
    return v;
}

VkResult tex_past_image(VkCtx *c, const VkImageCreateInfo *ci, VkImage *img, VmaAllocation *alloc) {
    VmaAllocator v = past_allocator(c);
    if (!v) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE,
                                  .requiredFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT};
    VkResult r = vmaCreateImage(v, ci, &ai, img, alloc, NULL);
    static volatile int32_t n_made, n_full;
    int32_t k = plat_inc32(r == VK_SUCCESS ? &n_made : &n_full);
    if (!(k & (k - 1))) {
        VmaTotalStatistics s;
        vmaCalculateStatistics(v, &s);
        rt_log("vk: images past the memory cap: %d made, %d without room there either (%.0f MiB in use, blocks %.0f MiB)",
               n_made, n_full, s.total.statistics.allocationBytes / 1048576.0, s.total.statistics.blockBytes / 1048576.0);
    }
    return r;
}

// A texture's image goes, with its memory, to the allocator that made it.
void tex_defer_image(const Tex *e) {
    if (e->place == TEX_PLACE_PAST) vk_defer_image_in(past_vma, e->pub.image, e->alloc);
    else vk_defer_image(e->pub.image, e->alloc);
}

// vk_tex_pool_stop: all images are gone.
void tex_past_stop(void) {
    plat_mutex_lock(&past_lock);
    if (past_vma) vmaDestroyAllocator(past_vma);
    past_vma = NULL, past_tried = 0;
    plat_mutex_unlock(&past_lock);
}
