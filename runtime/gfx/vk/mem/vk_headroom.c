// VRAM headroom: the next VMA block of a memory type is allocated on a background thread, not on the render thread.
//
// VMA places an allocation in an existing block of its memory type and allocates a new block (vkAllocateMemory, 32 to
// 256 MiB) only when none has room. On the render thread that took 8-19 ms per block, several times in the first
// minute of play while VRAM grows (textures from create_tex, mirrors). A new VkDeviceMemory made by any other thread
// (VMA's pfnAllocate callback) wakes this thread for its memory type, which it then checks every 500 ms. A check
// allocates half a default block of that type (the largest size VMA still places in blocks, not in dedicated memory),
// or a sixteenth for a host-visible type on a discrete GPU that does not grow in bursts (anchor_size).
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

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_mem_internal.h"
#include "platform/platform.h"

#define HR_PERIOD_MS 500
#define HR_SMALL_HEAP (1ull << 30)   // VMA_SMALL_HEAP_MAX_SIZE: smaller heaps use blocks of a heap eighth

static struct {
    int on, stop;
    volatile int32_t drop;      // vk_headroom_drop: the anchors go at the next wake-up
    PlatMutex lock;             // held around each top-up; vk_headroom_stop takes it before the allocator goes
    int started;
    PlatEvent ev;               // auto-reset: another thread allocated, or stop
    volatile uint32_t tid;      // the headroom thread's id
    volatile int64_t types;    // memory types a thread other than this one allocated device memory of
    volatile int64_t made;     // blocks this thread brought in
    volatile int64_t other;    // device memory of 32 MiB or more other threads allocated (VMA blocks, large dedicated)
    VmaAllocation anchor[64]; // per memory type: the allocation that keeps the newest spare block from being deleted
} H;

static void VKAPI_PTR on_allocate(VmaAllocator a, uint32_t type, VkDeviceMemory m, VkDeviceSize size, void *user) {
    (void)a, (void)m, (void)size, (void)user;
    if (!H.on || type >= 64) return;
    if (plat_thread_id() == H.tid) {
        plat_inc64(&H.made);
        return;
    }
    if (size >= 32ull << 20) plat_inc64(&H.other);
    plat_or64(&H.types, (int64_t)(1ull << type));
    plat_event_set(&H.ev);
}

const VmaDeviceMemoryCallbacks *vk_headroom_callbacks(void) {
    static const VmaDeviceMemoryCallbacks cb = {.pfnAllocate = on_allocate};
    H.on = !cfg_get("MKW_VRAM_HEADROOM") || cfg_bool("MKW_VRAM_HEADROOM");
    return H.on ? &cb : NULL;
}

// VMA's own block size for the type (CalcPreferredBlockSize), from its heap sizes: MKW_GPU_MEM_LIMIT caps them. With
// the device's, the 256 MiB BAR heap of an AMD integrated GPU capped to 233 MiB asked for 16 MiB where half a block is
// 14.6: VMA gave each one dedicated memory, no room for anyone, and every check made another (24/12/2026).
static VkDeviceSize block_size(const VkCtx *c, uint32_t type) {
    const VkPhysicalDeviceMemoryProperties *mp;
    vmaGetMemoryProperties(c->vma, &mp);
    VkDeviceSize heap = mp->memoryHeaps[mp->memoryTypes[type].heapIndex].size;
    return heap <= HR_SMALL_HEAP ? (heap / 8 + 31) & ~31ull : 256ull << 20;   // VMA's default preferredLargeHeapBlockSize
}

// VRAM near its budget: what VMA cannot place there spills into system memory, a host-visible type on AMD and Intel,
// which then grows as VRAM did. The largest device-local heap is VRAM; a small one beside it is the BAR's.
static int vram_tight(const VkCtx *c) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    vmaGetHeapBudgets(c->vma, b);
    uint32_t v = VK_MAX_MEMORY_HEAPS;
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++)
        if (c->mem_props.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT &&
            (v == VK_MAX_MEMORY_HEAPS || c->mem_props.memoryHeaps[h].size > c->mem_props.memoryHeaps[v].size))
            v = h;
    return v < VK_MAX_MEMORY_HEAPS && b[v].budget && b[v].usage + 2 * (256ull << 20) > b[v].budget / 100 * 85;
}

// On a discrete GPU a host-visible type (system RAM, or VRAM behind the BAR) that does not grow in bursts is checked
// with a sixteenth of a block. Half of one made VMA create a whole 256 MiB block (it halves a new block, down to an
// eighth, only while the half outgrows every block it has and holds twice the request), resident or mapped in full,
// for users that on Windows are a few fixed-size buffers (merge tables, uniform snapshots, transient chunks): the spare
// blocks of types 3, 4 and 5 held 512 MiB of resident RAM and 768 MiB of commit at the title (RTX 3080 Ti, 23/11/2026).
// With a sixteenth VMA makes the block it would make for an allocation of up to 16 MiB anyway, 32-64 MiB, which keeps
// up with small allocations only. So half a block stays wherever host-visible memory grows in bursts: shadow copies
// (Linux's default, or a pool whose import failed; the title's load made ~98 MiB of them in 0.6 s) and VRAM spilling
// into system memory. VRAM keeps half a block too: the spare one then takes any allocation VMA places in blocks.
// System memory the CPU cannot see (NVIDIA's type 0) holds only what VRAM had no room for, textures mostly, and gets a
// sixteenth even then: each 256 MiB block of it made here during play was followed by a 181-243 ms frame the GPU stood
// still in (5 of 5 in two runs, RTX 4050 Laptop 6 GB, Windows, MKW_TEX_PREFETCH=1). With 32-128 MiB blocks the worst
// such frame in two runs was 122 ms, after a 128 MiB one (27/12/2026).
static VkDeviceSize anchor_size(const VkCtx *c, uint32_t type, VkDeviceSize block) {
    uint32_t flags = c->mem_props.memoryTypes[type].propertyFlags;
    int host = (flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) != 0;
    int spill = !host && !(flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    int small = c->props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU &&
                (spill || (host && !__atomic_load_n(&shadow_live, __ATOMIC_RELAXED) && !vram_tight(c)));
    return small ? block / 16 : block / 2;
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

// 0: checking this type again is no use until another thread allocates device memory of it.
static int top_up(const VkCtx *c, uint32_t type) {
    VkDeviceSize block = block_size(c, type);
    int grow = room(c, type, 2 * block);
    if (!grow && (!H.anchor[type] || !room(c, type, 0))) {
        drop_anchor(c, type);
        return 1;
    }
    VkMemoryRequirements req = {.size = anchor_size(c, type, block), .alignment = 256, .memoryTypeBits = 1u << type};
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
    if (k <= 32 || !(k & (k - 1)))
        rt_log("vk: headroom: a %.0f MiB block of memory type %u allocated ahead (anchor %.0f MiB; %lld so far; %lld "
               "allocations of 32 MiB or more on other threads)", (double)info.blockSize / 1048576.0,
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
    rt_log("vk: headroom: the next VMA block of each memory type in use is allocated on a background thread "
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
