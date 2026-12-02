// Memory priorities (MKW_VK_MEM_PRIORITY: 0 off, 1 on, ab). When a card's VRAM is full, the driver and Windows keep in
// VRAM the allocations that matter most and move the others to system memory, where the GPU reads them over PCIe. A
// priority (VK_EXT_memory_priority) says which matter; pageable memory (VK_EXT_pageable_device_local_memory) lets it
// change while the game runs. A priority holds for a whole VkDeviceMemory, so it only means something for a block
// whose contents are of one kind:
// - the render target reserve's blocks, and a target too large for them in memory of its own: 0.9;
// - the texture pool's blocks: 0.5 while one of its textures was used lately, 0.2 when none was;
// - VMA's shared blocks (mirrors, sparse tile slots, textures outside the pool, buffers, mixed together) stay at the
//   Vulkan default 0.5: lowering one for its cold textures would push the hot mirrors and tiles beside them out too
//   (vc-1080-3, 02/12/2026: the 4 terrain arrays held 1 678 MiB of tile slots in those blocks).
// Never 0.0, which VMA gives a dedicated allocation or a pool that asks for none (vk_device.c turns it into 0.5).
// Why the targets first: on this PC as a 3.5 GB card (MKW_VRAM_SIM=3584) at 1080p, a race whose targets spilled out of
// the reserve into the shared blocks ran its 1920x1080 passes in 50-52 ms instead of 5-7. A larger reserve held 30 fps
// in 2 races of 2 (MKW_VK_RT_RESERVE=512, median 33.4 ms); the reserve's priority at 0.9 alone, in 1 of 2 (01/12/2026,
// qr-rt512-1080-a/b, qr-prio-1080-a/b).
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"

// The default when MKW_VK_MEM_PRIORITY is unset or not understood.
#define PRIO_DEFAULT VK_MEM_PRIO_ON

int vk_mem_prio_parse(const char *v, int has_priority, int has_pageable) {
    int m = PRIO_DEFAULT;
    if (v && *v) {
        if (!strcmp(v, "0")) m = VK_MEM_PRIO_OFF;
        else if (!strcmp(v, "1")) m = VK_MEM_PRIO_ON;
        else if (!strcmp(v, "ab")) m = VK_MEM_PRIO_AB;
        else rt_log("vk: MKW_VK_MEM_PRIORITY=%s is not 0, 1 or ab: default used", v);
    }
    if (!has_priority) return VK_MEM_PRIO_OFF;
    if (m == VK_MEM_PRIO_AB && !has_pageable) {
        // The priorities are set once, at allocation, without pageable memory: no side can change them later.
        rt_log("vk: MKW_VK_MEM_PRIORITY=ab needs VK_EXT_pageable_device_local_memory: on instead");
        m = VK_MEM_PRIO_ON;
    }
    return m;
}

// Read once the device exists (its extensions decide what the switch can do); OFF before, without caching that.
int vk_mem_prio_mode(void) {
    static int mode = -1;
    int m = __atomic_load_n(&mode, __ATOMIC_ACQUIRE);
    if (m >= 0) return m;
    VkCtx *c = vk_ctx();
    if (!c || !c->device) return VK_MEM_PRIO_OFF;
    m = vk_mem_prio_parse(cfg_get("MKW_VK_MEM_PRIORITY"), c->has_memory_priority, c->has_pageable);
    int expect = -1;
    if (!__atomic_compare_exchange_n(&mode, &expect, m, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) m = expect;
    return m;
}

float vk_mem_prio_block(int place, int hot, int on) {
    if (place == TEX_PLACE_RT) return on ? 0.9f : 0.5f;
    if (place == TEX_PLACE_POOL && !hot) return on ? 0.2f : 0.5f;
    return 0.5f;
}

// A discrete GPU's reserve has no cap unless MKW_VK_RT_RESERVE sets one: every render target of a GPU-only pool then
// gets a block of the reserve, and none spills into the shared blocks. Its blocks are made as targets ask
// (vk_tex_image.c rt_pool), so the reserve holds what the targets need and nothing more. An integrated GPU makes its
// reserve at start and has no cap past it (VMA's maxBlockCount 0), as before.
size_t vk_rt_reserve_max_blocks(int discrete, int set_by_user, int blocks) {
    return discrete && set_by_user && blocks > 0 ? (size_t)blocks : 0;
}
