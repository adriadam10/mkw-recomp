// VRAM headroom: the next VMA block of a memory type is allocated on a background thread, not on the render thread.
//
// VMA places an allocation in an existing block of its memory type and allocates a new block (vkAllocateMemory) only
// when none has room. On the render thread that took 8-19 ms per block (32 to 256 MiB then), several times in the first
// minute of play while VRAM grows (textures from create_tex, mirrors). Device memory of half a block or more made by
// any other thread (VMA's pfnAllocate callback) wakes this thread for its memory type, which it then checks every 125
// ms. VMA starts a type with smaller blocks (8, 16 MiB on a heap over 1 GiB), so one that only ever holds a few small
// buffers there gets no spare, unless a pool of its own has blocks of that type (the staging buffers). A check
// allocates half a block of that type, the largest size VMA still places in blocks, not in dedicated memory.
// When a block has that much room the allocation lands there and is freed at once. When none has, VMA allocates a new
// block here, and the allocation stays as that block's anchor: VMA deletes an empty block at the next free of its
// type (VmaBlockVector::Free, "we have another empty block"), so a spare block left empty lasted until the next
// texture went. The previous anchor is freed then, which gives its room to the render thread, so at most one anchor
// per memory type is held back.
// Under VRAM pressure no headroom is kept: the spare block counts against the budget that decides whether a pool gets
// its VRAM mirror (vk_memory.c), so a new one is allocated only while use plus two blocks stays under 85% of the budget.
// The one already held is part of that use, so it stays until the use itself passes the 85%: judged by the same two
// blocks it went at the next check, its block was deleted, and there was room for a new one again (a Steam Deck on
// 0.1.27: ~240 blocks of 256 MiB made in ten minutes, 24/12/2026).
// MKW_VRAM_HEADROOM=0 turns it off.
//
// A block is VK_MEM_BLOCK, 64 MiB, for every memory type on every card (a heap eighth on a heap of 1 GiB or less).
// With VMA's 256 the whole game stood still for some 20 ms when a new block of system memory was asked for, no thread
// of it running or waiting for a processor, whichever thread had asked. A probe that made and freed blocks of each size
// in turn during two races on a full 4 GB card (simulated on an RTX 3080 Ti, 30 fps, 30/12/2026): a frame of more than
// 40 ms followed 20 of 23 of 256 MiB (up to 79 ms), 5 of 22 of 128 and none of 65 of 64, 32 or 16. On a real 6 GB card
// (RTX 4050 Laptop, MKW_TEX_PREFETCH=1, 27/12/2026) a frame of 181-243 ms followed each of 256. Of the game's own
// blocks of 64, in four races on that 4 GB card, 6 of 30 came beside a frame of 41-67 ms, four of those as textures
// streamed in (such moments without a block would give about one); the game as a whole stood still there no longer than
// just before.
// Not these: the texture pool's blocks, 256 MiB of VRAM each (vk_tex_image.c TEX_POOL_BLOCK), and a request over half a
// block, which VMA gives memory of its own size on the thread that asks.
//
// VRAM the CPU also sees (NVIDIA's type 5) is another matter. The same probe on it (31/12/2026, 60 fps, about 12 blocks
// of each size a race): the longest frame around a new block was, in the median, 224 ms for 64 MiB, 168 for 32 and 22
// for 16 on 24 processors with 12 GB, and 95, 60 and 20 on 4 with 4 GB. The same moments without one gave 17-18, and
// blocks of 64 of system memory the CPU sees (type 4) 17 and 19. In play the 4 MiB buffers of the uniform copies asked
// for blocks of 64 of that VRAM, with a frame of 46 and 49 ms beside two of the three recorded: now they are made with
// the first (vk_usnap.c ARENAS). Anything else that grows in that VRAM in a race would still get these blocks.

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "platform/platform.h"

#define HR_PERIOD_MS ((int)(VK_MEM_BLOCK * 1000 / (512ull << 20)))   // 512 MiB a second of a type, whatever the block
#define HR_SMALL_HEAP (1ull << 30)   // VMA_SMALL_HEAP_MAX_SIZE: smaller heaps use blocks of a heap eighth

static struct {
    int on, stop;
    volatile int32_t drop;      // vk_headroom_drop: the anchors go at the next wake-up
    PlatMutex lock;             // held around each top-up; vk_headroom_stop takes it before the allocator goes
    int started;
    PlatEvent ev;               // auto-reset: another thread allocated, or stop
    volatile uint32_t tid;      // the headroom thread's id
    volatile int64_t types;    // memory types a thread other than this one allocated half a block or more of
    volatile int64_t made;     // blocks this thread brought in
    volatile int64_t other;    // how often that was (full blocks, large dedicated)
    VmaAllocation anchor[64]; // per memory type: the allocation that keeps the newest spare block from being deleted
} H;

// VMA's own block size for the type (CalcPreferredBlockSize), from its heap sizes: MKW_GPU_MEM_LIMIT caps them. With
// the device's, the 256 MiB BAR heap of an AMD integrated GPU capped to 233 MiB asked for 16 MiB where half a block is
// 14.6: VMA gave each one dedicated memory, no room for anyone, and every check made another (24/12/2026).
static VkDeviceSize block_size(VmaAllocator vma, uint32_t type) {
    const VkPhysicalDeviceMemoryProperties *mp;
    vmaGetMemoryProperties(vma, &mp);
    VkDeviceSize heap = mp->memoryHeaps[mp->memoryTypes[type].heapIndex].size;
    return heap <= HR_SMALL_HEAP ? (heap / 8 + 31) & ~31ull : VK_MEM_BLOCK;
}

static void VKAPI_PTR on_allocate(VmaAllocator a, uint32_t type, VkDeviceMemory m, VkDeviceSize size, void *user) {
    (void)m, (void)user;
    if (!H.on || type >= 64) return;
    if (plat_thread_id() == H.tid) {
        plat_inc64(&H.made);
        return;
    }
    if (size < block_size(a, type) / 2) return;   // one of the small blocks a type starts with: no spare for it yet
    plat_inc64(&H.other);
    plat_or64(&H.types, (int64_t)(1ull << type));
    plat_event_set(&H.ev);
}

const VmaDeviceMemoryCallbacks *vk_headroom_callbacks(void) {
    static const VmaDeviceMemoryCallbacks cb = {.pfnAllocate = on_allocate};
    H.on = !cfg_get("MKW_VRAM_HEADROOM") || cfg_bool("MKW_VRAM_HEADROOM");
    return H.on ? &cb : NULL;
}

// Whether `more` bytes on top of the heap's use stay under 85 % of its budget.
static int room(const VkCtx *c, uint32_t type, VkDeviceSize more) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    vmaGetHeapBudgets(c->vma, b);
    const VmaBudget *h = &b[c->mem_props.memoryTypes[type].heapIndex];
    return h->budget && h->usage + more <= h->budget / 100 * 85;
}

static void drop_anchor(const VkCtx *c, uint32_t type) {
    if (H.anchor[type]) vmaFreeMemory(c->vma, H.anchor[type]);
    H.anchor[type] = NULL;
}

// 0: checking this type again is no use until another thread allocates half a block or more of it.
static int top_up(const VkCtx *c, uint32_t type) {
    VkDeviceSize block = block_size(c->vma, type);
    int grow = room(c, type, 2 * block);
    if (!grow && (!H.anchor[type] || !room(c, type, 0))) {
        drop_anchor(c, type);
        return 1;
    }
    VkMemoryRequirements req = {.size = block / 2, .alignment = 256, .memoryTypeBits = 1u << type};
    VmaAllocationCreateInfo ai = {.flags = grow ? 0 : VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT,
                                  .usage = VMA_MEMORY_USAGE_UNKNOWN};
    VmaAllocation a;
    int64_t before = H.made;
    if (vmaAllocateMemory(c->vma, &req, &ai, &a, NULL) != VK_SUCCESS) {
        if (!grow) drop_anchor(c, type);   // the spare block is in use and no other may come: the anchor's room to them
        return 1;
    }
    if (H.made == before) {   // there was room
        vmaFreeMemory(c->vma, a);
        return 1;
    }
    VmaAllocationInfo2 info;
    vmaGetAllocationInfo2(c->vma, a, &info);
    if (info.dedicatedMemory) {   // VMA could not make a block: this memory has room for nobody else
        vmaFreeMemory(c->vma, a);
        return 0;
    }
    drop_anchor(c, type);
    H.anchor[type] = a;
    static volatile int32_t logged;
    int32_t k = plat_inc32(&logged);
    if (k <= 128 || !(k & (k - 1)))   // the first 8 GiB of them
        rt_log("vk: headroom: a %.0f MiB block of memory type %u allocated ahead (anchor %.0f MiB; %lld so far; %lld "
               "allocations of half a block or more on other threads)", (double)info.blockSize / 1048576.0,
               type, (double)req.size / 1048576.0, (long long)H.made, (long long)H.other);
    return 1;
}

static void headroom_main(void *arg) {
    plat_thread_background();   // off the frame's fast cores (MKW_FAST_CORES)
    (void)arg;
    __atomic_store_n(&H.tid, plat_thread_id(), __ATOMIC_RELEASE);
    plat_thread_priority(PLAT_PRIO_BELOW_NORMAL);
    uint64_t watch = 0;   // memory types seen so far
    for (;;) {
        if (watch) plat_event_wait_ns(&H.ev, (uint64_t)HR_PERIOD_MS * 1000000u);
        else plat_event_wait(&H.ev);
        watch |= (uint64_t)plat_xchg64(&H.types, 0);
        plat_mutex_lock(&H.lock);
        const VkCtx *c = H.stop ? NULL : vk_ctx();
        for (uint32_t t = 0; c && t < c->mem_props.memoryTypeCount && t < 64; t++)
            if (watch >> t & 1 && !top_up(c, t)) watch &= ~(1ull << t);
        if (plat_xchg32(&H.drop, 0) && c)   // after the top-ups: a block they made goes too
            for (uint32_t t = 0; t < 64; t++) drop_anchor(c, t);
        int stop = H.stop;
        if (stop && (c = vk_ctx()))
            for (uint32_t t = 0; t < 64; t++) drop_anchor(c, t);
        plat_mutex_unlock(&H.lock);
        if (stop) return;
    }
}

// The spare blocks held ahead go (MKW_TEX_RACE_PURGE: after its textures, so their blocks can empty and leave). On the
// headroom thread, so the replay thread that asks does not wait for its lock; new ones come only with room again.
void vk_headroom_drop(void) {
    if (!H.started) return;
    plat_xchg32(&H.drop, 1);
    plat_event_set(&H.ev);
}

// Before the allocator is destroyed: waits for a running top-up, frees the anchors, and the thread allocates no more.
void vk_headroom_stop(void) {
    if (!H.started) return;
    plat_mutex_lock(&H.lock);
    H.stop = 1;
    const VkCtx *c = vk_ctx();
    for (uint32_t t = 0; c && t < 64; t++) drop_anchor(c, t);
    plat_mutex_unlock(&H.lock);
    plat_event_set(&H.ev);
}

void vk_headroom_start(void) {
    if (!H.on || H.started) return;
    plat_mutex_init(&H.lock);
    plat_event_init(&H.ev, 0, 0);
    if (!plat_thread_spawn(headroom_main, NULL, "vk headroom", 0)) {
        H.on = 0;
        rt_log("vk: headroom: no thread, new VMA blocks stay on the allocating thread");
        return;
    }
    H.started = 1;
    rt_log("vk: headroom: the next VMA block of each memory type that grows is allocated on a background thread "
           "(MKW_VRAM_HEADROOM=0 turns it off)");
}

// Asked of the driver now (VK_EXT_memory_budget itself, not VMA's, which MKW_GPU_MEM_LIMIT and MKW_VRAM_MARGIN lower),
// on the largest device-local heap. 0 without the extension or a budget, and on an integrated GPU: its VRAM heap is a
// carve-out that spills into system memory as a matter of course.
int vk_vram_live(uint64_t *usage, uint64_t *budget) { return vk_vram_live_of(vk_ctx(), usage, budget); }

int vk_vram_live_of(const VkCtx *c, uint64_t *usage, uint64_t *budget) {
    if (!c || !c->has_memory_budget || c->props.deviceType != VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) return 0;
    VkPhysicalDeviceMemoryBudgetPropertiesEXT b = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT};
    VkPhysicalDeviceMemoryProperties2 p2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2, .pNext = &b};
    vkGetPhysicalDeviceMemoryProperties2(c->phys, &p2);
    uint32_t v = VK_MAX_MEMORY_HEAPS;
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++)
        if (c->mem_props.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT &&
            (v == VK_MAX_MEMORY_HEAPS || c->mem_props.memoryHeaps[h].size > c->mem_props.memoryHeaps[v].size))
            v = h;
    if (v == VK_MAX_MEMORY_HEAPS || !b.heapBudget[v]) return 0;
    *usage = b.heapUsage[v], *budget = b.heapBudget[v];
    return 1;
}

// The menu's note under the internal resolution (#880: a 4 GB RTX 3050 Ti at 1080p had the driver count 3735 MiB, its
// frames took 37 ms of GPU and the game ran at 0.11x; on the 4 GB 1050 Ti at 1080 lines the race reached 5380 MiB of a
// 3966 MiB heap, FSR 3.1's two contexts 170 of it). Full: on a discrete GPU, the driver's count of this process at or
// past its live budget (vk_vram_live); Windows then moves memory out of the GPU. Read at most once a second (the menu
// asks every frame).
int vk_vram_full(void) {
    static uint64_t next;
    static int full;
    uint64_t now = plat_now_ns(), usage, budget;
    if (now < __atomic_load_n(&next, __ATOMIC_RELAXED)) return __atomic_load_n(&full, __ATOMIC_RELAXED);
    __atomic_store_n(&next, now + 1000000000ull, __ATOMIC_RELAXED);
    int f = vk_vram_live(&usage, &budget) && usage >= budget;
    __atomic_store_n(&full, f, __ATOMIC_RELAXED);
    return f;
}
