#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "nvn_pool_index.h"
#include "vk.h"
#include "vk_exec.h"
#include "vk_mem_internal.h"
#include "platform/platform.h"

VkBufferUsageFlags pool_usage(const VkCtx *c) {
    VkBufferUsageFlags u = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT |
                           VK_BUFFER_USAGE_UNIFORM_TEXEL_BUFFER_BIT | VK_BUFFER_USAGE_STORAGE_TEXEL_BUFFER_BIT |
                           VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT | VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                           VK_BUFFER_USAGE_INDEX_BUFFER_BIT | VK_BUFFER_USAGE_VERTEX_BUFFER_BIT |
                           VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT;
    if (c->has_transform_feedback)
        u |= VK_BUFFER_USAGE_TRANSFORM_FEEDBACK_BUFFER_BIT_EXT | VK_BUFFER_USAGE_TRANSFORM_FEEDBACK_COUNTER_BUFFER_BIT_EXT;
    if (c->has_conditional_rendering) u |= VK_BUFFER_USAGE_CONDITIONAL_RENDERING_BIT_EXT;
    return u | vk_bda_usage();   // MKW_BINDLESS: banks and storage buffers by address
}

static int memory_type(const VkCtx *c, uint32_t bits, VkMemoryPropertyFlags want) {
    for (uint32_t i = 0; i < c->mem_props.memoryTypeCount; i++)
        if ((bits >> i & 1) && (c->mem_props.memoryTypes[i].propertyFlags & want) == want) return (int)i;
    for (uint32_t i = 0; i < c->mem_props.memoryTypeCount; i++)
        if (bits >> i & 1) return (int)i;
    return -1;
}

// Placed pool (VK_EXT_map_memory_placed): the pool's guest range becomes a cached host-visible allocation of the
// driver's, mapped by the driver at that very address, so the game's pages ARE the buffer's memory: no import (amdgpu
// revalidates imported userptrs at each submit) and no shadow copy (which doubles the pool in RAM and copies writes at
// every submit). The idea of smo-recomp perf/heap-placed (whole heap there; MKW's heap of ~8 GiB fits no Vulkan heap,
// so pool by pool). What the range holds is copied in before the placed map replaces its pages; a write another thread
// makes in between is lost (pools are set up before their contents are used). Undone in placed_release.
static PFN_vkGetMemoryHostPointerPropertiesEXT p_host_props;
static PFN_vkMapMemory2KHR p_map2;
int64_t placed_n, placed_bytes;   // live placed pools (vram_log)
static PFN_vkUnmapMemory2KHR p_unmap2;

static int placed_pool(VkCtx *c, PoolRec *r, uint64_t addr, uint64_t size) {
    if (!p_map2) {
        p_map2 = (PFN_vkMapMemory2KHR)vkGetDeviceProcAddr(c->device, "vkMapMemory2KHR");
        p_unmap2 = (PFN_vkUnmapMemory2KHR)vkGetDeviceProcAddr(c->device, "vkUnmapMemory2KHR");
        if (!p_map2 || !p_unmap2) return 0;
    }
    uint64_t lo = addr & ~0xfffull, hi = (addr + size + 0xfff) & ~0xfffull, n = hi - lo;
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = n, .usage = pool_usage(c),
                             .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer buf = VK_NULL_HANDLE;
    VkDeviceMemory mem = VK_NULL_HANDLE;
    const char *why = NULL;
    VkMemoryRequirements req = {0};
    int type = -1;
    if (vkCreateBuffer(c->device, &bi, NULL, &buf) != VK_SUCCESS) why = "no buffer";
    else {
        vkGetBufferMemoryRequirements(c->device, buf, &req);
        VkMemoryPropertyFlags want = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT |
                                     VK_MEMORY_PROPERTY_HOST_CACHED_BIT;   // the game's CPU reads this memory too
        for (uint32_t i = 0; i < c->mem_props.memoryTypeCount && type < 0; i++)
            if ((req.memoryTypeBits >> i & 1) && (c->mem_props.memoryTypes[i].propertyFlags & want) == want) type = (int)i;
        if (type < 0) why = "no cached host-visible memory type";
        else if (req.size != n) why = "the allocation would not be the pool's size";
    }
    if (!why) {
        VkMemoryDedicatedAllocateInfo ded = {.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, .buffer = buf};
        VkMemoryAllocateFlagsInfo fl;
        VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = vk_bda_chain(&ded, &fl), .allocationSize = n,
                                   .memoryTypeIndex = (uint32_t)type};
        if (vkAllocateMemory(c->device, &ai, NULL, &mem) != VK_SUCCESS) why = "no memory";
        else if (vkBindBufferMemory(c->device, buf, mem, 0) != VK_SUCCESS) why = "bind failed";
    }
    if (!why) {   // fill it through an ordinary map, then put it in place over the guest pages
        VkMemoryMapInfoKHR mi = {.sType = VK_STRUCTURE_TYPE_MEMORY_MAP_INFO_KHR, .memory = mem, .size = VK_WHOLE_SIZE};
        VkMemoryUnmapInfoKHR ui = {.sType = VK_STRUCTURE_TYPE_MEMORY_UNMAP_INFO_KHR, .memory = mem};
        void *p = NULL;
        if (p_map2(c->device, &mi, &p) != VK_SUCCESS) why = "map failed";
        else {
            memcpy(p, (const void *)(uintptr_t)lo, n);
            p_unmap2(c->device, &ui);
            VkMemoryMapPlacedInfoEXT pl = {.sType = VK_STRUCTURE_TYPE_MEMORY_MAP_PLACED_INFO_EXT,
                                           .pPlacedAddress = (void *)(uintptr_t)lo};
            mi.pNext = &pl, mi.flags = VK_MEMORY_MAP_PLACED_BIT_EXT, p = NULL;
            VkResult pr = p_map2(c->device, &mi, &p);
            if (pr != VK_SUCCESS || p != (void *)(uintptr_t)lo) {
                // The guest range may be gone: fresh pages get back the copy taken into mem above, marked as written
                if (pr == VK_SUCCESS) p_unmap2(c->device, &ui);
                mi.pNext = NULL, mi.flags = 0, p = NULL;
                if (!plat_mem_replace_anon(lo, n) || p_map2(c->device, &mi, &p) != VK_SUCCESS)
                    rt_fatal("vk: pool %#llx: placed map failed and the range is lost", (unsigned long long)lo);
                memcpy((void *)(uintptr_t)lo, p, n);
                p_unmap2(c->device, &ui);
                mem_mark(lo, n);
                why = "placed map failed";
            }
        }
    }
    if (why) {
        static volatile int32_t said;
        if (plat_inc32(&said) <= 4) rt_log("vk: pool %#llx+%#llx not placed (%s): shadow copy instead",
                                           (unsigned long long)addr, (unsigned long long)size, why);
        if (buf) vkDestroyBuffer(c->device, buf, NULL);
        if (mem) vkFreeMemory(c->device, mem, NULL);
        return 0;
    }
    mem_marks_covered(lo, n);   // the new map counts as written for the OS, with the same bytes and the GPU's own memory
    r->buf = buf, r->mem = mem, r->placed = 1, r->import_lo = lo, r->import_hi = hi;
    __atomic_add_fetch(&placed_n, 1, __ATOMIC_RELAXED), __atomic_add_fetch(&placed_bytes, (int64_t)n, __ATOMIC_RELAXED);
    plat_inc32(&n_imports);
    return 1;
}

// Before the allocation goes: the driver's map leaves a PROT_NONE reservation (unmap reserve), fresh anonymous
// pages replace it and get the pool's last contents back, so the game's memory outlives the pool as on the console.
static void placed_release(VkCtx *c, PoolRec *r) {
    uint64_t n = r->import_hi - r->import_lo;
    void *keep = malloc(n);
    if (!keep) rt_fatal("vk: out of memory releasing a placed pool");
    mem_thaw(r->import_lo, n);
    memcpy(keep, (const void *)(uintptr_t)r->import_lo, n);
    VkMemoryUnmapInfoKHR ui = {.sType = VK_STRUCTURE_TYPE_MEMORY_UNMAP_INFO_KHR, .flags = VK_MEMORY_UNMAP_RESERVE_BIT_EXT,
                               .memory = r->mem};
    if (p_unmap2(c->device, &ui) != VK_SUCCESS || !plat_mem_replace_anon(r->import_lo, n))
        rt_fatal("vk: pool %#llx: placed map could not be undone", (unsigned long long)r->import_lo);
    memcpy((void *)(uintptr_t)r->import_lo, keep, n);
    mem_mark(r->import_lo, n);   // fresh pages written by the host: the OS's write watch sees them (memory_marks.c)
    free(keep);
    __atomic_sub_fetch(&placed_n, 1, __ATOMIC_RELAXED), __atomic_sub_fetch(&placed_bytes, (int64_t)n, __ATOMIC_RELAXED);
}

static int import_host(VkCtx *c, PoolRec *r, uint64_t addr, uint64_t size);
static int import_needs_write(void);

// MKW_IMPORT_FAIL=N (a test): every Nth host memory import is refused as if the driver had, to check the shadow
// fallback below on pools the driver would take (with MKW_SHADOW=0, the import mode Windows runs in).
// MKW_SHADOW_FAIL=N (a test): every Nth shadow copy is refused as if it were over the memory cap.
typedef struct { const char *name; int32_t every, n, read; } Refusal;
static int refused(Refusal *t) {
    if (!__atomic_load_n(&t->read, __ATOMIC_ACQUIRE)) {
        const char *e = cfg_get(t->name);
        t->every = e && *e ? atoi(e) : 0;
        if (t->every > 0) rt_log("vk: 1 of every %d refused (%s, a test)", t->every, t->name);
        __atomic_store_n(&t->read, 1, __ATOMIC_RELEASE);
    }
    return t->every > 0 && plat_inc32(&t->n) % t->every == 0;
}
static Refusal import_fail = {.name = "MKW_IMPORT_FAIL"}, shadow_fail = {.name = "MKW_SHADOW_FAIL"};

// CPU-visible storage: the guest pages themselves become the buffer's memory (VK_EXT_external_memory_host), or a
// shadow copy of them (vk_mem_shadow.c).
int import_pool(VkCtx *c, PoolRec *r, uint64_t addr, uint64_t size) {
    if (c->has_placed && placed_pool(c, r, addr, size)) return 1;
    if (zc_pool(c, r, addr, size)) return 1;
    // A pool whose copy does not fit (MKW: one of 2.4 GB, flags 0x24, over MKW_GPU_MEM_LIMIT; run77-run78 died on it)
    // is imported instead: the other paths check each pool's smap, so imported and shadowed pools mix.
    // (Importing every CPU_NO_ACCESS pool too was tried, run82-run86: the pinned pages count in the process's memory
    // and it died sooner, frame 97-103 against 130.)
    if (shadow_on && !refused(&shadow_fail) && shadow_pool(c, r, addr, size)) return 1;
    if (shadow_on && import_needs_write() && shadow_pool_past_cap(c, r, addr, size)) return 1;
    if (import_host(c, r, addr, size)) return 1;
    // In import mode (Windows), a pool the driver refuses to import gets a shadow copy instead, and the shadow syncs and
    // write-backs start running for it (shadow_live). Without it the pool had no GPU storage: its addresses resolved as
    // unbacked and a zero buffer was bound in their place, so whatever the game drew from them vanished, more of it at
    // each course as new pools were refused (#438: RX 7600, AMD 26.x on Windows, 4 214 "no GPU storage" in one long
    // session, each after "host memory import failed (-1000072003)", VK_ERROR_INVALID_EXTERNAL_HANDLE, on pools of
    // 16-40 KiB flags 0x22 and 0x24, with VRAM to spare; #628 the same on an RX 5700 XT). RADV refuses the same pools
    // in import mode (MKW_SHADOW=0): the tt8 capture replayed had 57 without storage and died at a counter report "in
    // no memory pool"; with the fallback none, and the image the same as in the default shadow mode (0.0000, 6 frames;
    // with MKW_IMPORT_FAIL=3 too), RX 6700 XT, 19/11/2026.
    if (!shadow_on && shadow_pool(c, r, addr, size)) {
        if (!__atomic_exchange_n(&shadow_live, 1, __ATOMIC_ACQ_REL))
            rt_log("mem: shadow storage for the pools whose host memory import fails (first: %#llx+%#llx)",
                   (unsigned long long)addr, (unsigned long long)size);
        static int32_t nfall;
        int32_t k = plat_inc32(&nfall);
        if (k <= 4 || !(k & (k - 1)))
            rt_log("vk: pool %#llx+%#llx: a shadow copy instead of the import (%d so far)", (unsigned long long)addr,
                   (unsigned long long)size, k);
        return 1;
    }
    return 0;
}

// Mesa on Linux imports host memory as a kernel userptr, whose pages are looked up again for each submission after their
// protection changed, and asked for writing: with one of them read-only the kernel refuses the whole submission
// (-EPERM, hmm_vma_fault), RADV says "The CS has been rejected (-1)" and the run ends with "upload submit failed (-4)".
// A pool imported because its copy did not fit was in a region frozen 60 submissions later (memory.c mem_freeze;
// Radeon 660M, 25/12/2026, and the probe's frozen import, tex_probe.c). NVIDIA's own driver and Windows pin the pages
// once, and there the freeze stays; on Windows not until they are pinned (import_settle).
static int import_needs_write(void) {
#ifdef __linux__
    return vk_caps.driver_id != VK_DRIVER_ID_NVIDIA_PROPRIETARY;
#else
    return 0;
#endif
}

// Windows pins an import's pages after vkAllocateMemory returned: until the GPU is done with a submission made after it,
// their protection stays as it is (memory_settle.c, where what it costs otherwise is). The value recorded now may be in
// the queue already when another thread than the replay's imports, so the next one is waited for too; asked for when the
// first is done, for the completions run in the order they were added.
typedef struct { uint64_t lo, n; int seen; } Settling;
static void import_settled(void *arg) {
    Settling *s = arg;
    if (!s->seen++) {
        vk_completion_add(vk_sync_issued() + 1, import_settled, s);
        return;
    }
    mem_settle_end(s->lo, s->n, 1);
    free(s);
}

static int import_settles(void) {
#ifdef _WIN32
    return 1;
#else
    return 0;
#endif
}

static void import_settle(uint64_t lo, uint64_t n, int ok) {   // after the import: its end now if it was refused
    Settling *s = ok ? calloc(1, sizeof *s) : NULL;
    if (ok && !s) rt_fatal("vk: out of memory (an import's pages)");
    if (!ok) mem_settle_end(lo, n, 1);
    else s->lo = lo, s->n = n, vk_completion_add(vk_sync_issued() + 1, import_settled, s);
}

static int import_host(VkCtx *c, PoolRec *r, uint64_t addr, uint64_t size) {
    if (!c->has_emh) {
        rt_log("vk: pool %#llx+%#llx: no shadow and no VK_EXT_external_memory_host to import it", (unsigned long long)addr,
               (unsigned long long)size);
        return 0;
    }
    if (shadow_on) rt_log("vk: pool %#llx+%#llx: imported instead", (unsigned long long)addr, (unsigned long long)size);
    if (!p_host_props)
        p_host_props = (PFN_vkGetMemoryHostPointerPropertiesEXT)vkGetDeviceProcAddr(c->device, "vkGetMemoryHostPointerPropertiesEXT");
    // never below the host page (16 KiB on Apple silicon under Linux), whatever the driver says
    uint64_t al = c->min_imported_host_alignment > plat_page_size() ? c->min_imported_host_alignment : plat_page_size();
    r->import_lo = addr & ~(al - 1);
    r->import_hi = (addr + size + al - 1) & ~(al - 1);
    uint64_t n = r->import_hi - r->import_lo;
    mem_commit_range(r->import_lo, n);   // the driver pins the pages: they must exist (Windows' lazy commit, memory.c)
    VkMemoryHostPointerPropertiesEXT hp = {.sType = VK_STRUCTURE_TYPE_MEMORY_HOST_POINTER_PROPERTIES_EXT};
    VkResult res = p_host_props ? p_host_props(c->device, VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT,
                                               (void *)(uintptr_t)r->import_lo, &hp)
                                : VK_ERROR_EXTENSION_NOT_PRESENT;
    if (res != VK_SUCCESS || !hp.memoryTypeBits) {
        rt_log("vk: pool %#llx+%#llx: host pointer not importable (%d)", (unsigned long long)addr, (unsigned long long)size, (int)res);
        return 0;
    }
    VkExternalMemoryBufferCreateInfo eb = {.sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO,
                                           .handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT};
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .pNext = &eb, .size = n,
                             .usage = pool_usage(c), .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    if ((res = vkCreateBuffer(c->device, &bi, NULL, &r->buf)) != VK_SUCCESS) {
        rt_log("vk: pool %#llx: vkCreateBuffer for the import failed (%d)", (unsigned long long)addr, (int)res);
        return 0;
    }
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(c->device, r->buf, &req);
    int type = memory_type(c, req.memoryTypeBits & hp.memoryTypeBits,
                           VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if (type < 0 || req.size > n) {
        rt_log("vk: pool %#llx: no memory type for the import (buffer %#x, host %#x, size %#llx of %#llx)",
               (unsigned long long)addr, req.memoryTypeBits, hp.memoryTypeBits, (unsigned long long)req.size,
               (unsigned long long)n);
        vkDestroyBuffer(c->device, r->buf, NULL);
        r->buf = VK_NULL_HANDLE;
        return 0;
    }
    VkImportMemoryHostPointerInfoEXT im = {.sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_HOST_POINTER_INFO_EXT,
                                           .handleType = VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT,
                                           .pHostPointer = (void *)(uintptr_t)r->import_lo};
    VkMemoryAllocateFlagsInfo fl;
    VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = vk_bda_chain(&im, &fl), .allocationSize = n,
                               .memoryTypeIndex = (uint32_t)type};
    if (import_needs_write()) mem_freeze_hold(r->import_lo, n, 1), r->no_freeze = 1;   // before the driver takes them
    if (import_settles()) mem_settle_begin(r->import_lo, n, 1), mem_thaw(r->import_lo, n);
    uint64_t *had = mem_marks_pin(r->import_lo, n);
    res = refused(&import_fail) ? VK_ERROR_INVALID_EXTERNAL_HANDLE : vkAllocateMemory(c->device, &ai, NULL, &r->mem);
    if (res == VK_SUCCESS) res = vkBindBufferMemory(c->device, r->buf, r->mem, 0);
    mem_marks_pinned(had, r->import_lo, n);
    if (import_settles()) import_settle(r->import_lo, n, res == VK_SUCCESS);
    if (res != VK_SUCCESS) {
        rt_log("vk: pool %#llx+%#llx: host memory import failed (%d)", (unsigned long long)addr, (unsigned long long)size, (int)res);
        if (r->mem) vkFreeMemory(c->device, r->mem, NULL);
        vkDestroyBuffer(c->device, r->buf, NULL);
        r->buf = VK_NULL_HANDLE;
        r->mem = VK_NULL_HANDLE;
        if (r->no_freeze) mem_freeze_hold(r->import_lo, n, 0), r->no_freeze = 0;
        return 0;
    }
    plat_inc32(&n_imports);
    return 1;
}

// Physical pool: device-local memory that both buffers and optimal-tiling images can be bound to, in chunks of
// phys_chunk() bytes made the first time a MapVirtual request (or a direct resolve) reaches them. MKW reserves 12 pools
// of 1.1 GB with flags 0x18c (run93) and the whole of each did not fit: 46 pools failed, their MapVirtual requests were
// refused and those textures had no memory. MKW_PHYS_CHUNK=<MiB> (default 0 = the whole pool, at its first use). The
// game maps nearly all of it (run94-run95: 1 131 MiB), so chunks saved nothing, and an image larger than a chunk or
// across two could not be bound into the pool and got memory of its own: textures with own memory went from
// 427-643 MiB to 1 496-1 600 MiB (run104), which filled the heap.
static uint64_t phys_chunk_bytes;

uint64_t phys_chunk(void) {
    if (!phys_chunk_bytes) {
        const char *e = cfg_get("MKW_PHYS_CHUNK");
        long mib = e && *e ? atol(e) : phys_lazy() ? 4 : 0;
        phys_chunk_bytes = mib > 0 ? (uint64_t)mib << 20 : UINT64_MAX;
    }
    return phys_chunk_bytes;
}

// MKW_PHYS_LAZY (default 1; 0 off): a chunk gets memory when the GPU first resolves a virtual address over it, not at the
// MapVirtual that names it. The 1.1 GB the game maps backs its sparse textures, whose tiles get slots of their own here
// (vk_sparse.c): run114 still had 1 156 MiB of chunks with a full heap. With it the chunk size defaults
// to 4 MiB.
int phys_lazy(void) {
    static int v = -1;
    if (v < 0) v = !(cfg_get("MKW_PHYS_LAZY") && !atoi(cfg_get("MKW_PHYS_LAZY")));   // default on
    return v;
}

uint64_t chunk_len(const PoolRec *r, uint32_t i) {
    uint64_t ch = phys_chunk(), lo = (uint64_t)i * ch;
    return r->size - lo < ch ? r->size - lo : ch;
}

int64_t phys_backed_n, phys_backed_bytes, phys_failed_n, phys_host_n;   // phys_lock

// Serializes chunk allocation: made outside pool_lock (the zero fill records an upload) and published under it.
PlatMutex phys_lock = PLAT_MUTEX_INIT;

// 1: backed; 0: failed (logged); -1: out of device memory with quiet set, nothing logged (phys_back relieves and retries).
// anywhere: device-local preferred, else any type the buffer and images allow (system memory over PCIe).
static int alloc_chunk(VkCtx *c, uint64_t size, PhysChunk *out, int quiet, int anywhere) {
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size, .usage = pool_usage(c),
                             .sharingMode = VK_SHARING_MODE_EXCLUSIVE};
    VkResult res = vkCreateBuffer(c->device, &bi, NULL, &out->buf);
    if (res != VK_SUCCESS) {
        *out = (PhysChunk){0};
        if (quiet && res == VK_ERROR_OUT_OF_DEVICE_MEMORY) return -1;
        rt_log("vk: physical pool: vkCreateBuffer failed (%d)", (int)res);
        return 0;
    }
    VkMemoryRequirements rb;
    vkGetBufferMemoryRequirements(c->device, out->buf, &rb);
    VkImageCreateInfo ii = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D,
                            .format = VK_FORMAT_R8G8B8A8_UNORM, .extent = {256, 256, 1}, .mipLevels = 1, .arrayLayers = 1,
                            .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT};
    VkDeviceImageMemoryRequirements di = {.sType = VK_STRUCTURE_TYPE_DEVICE_IMAGE_MEMORY_REQUIREMENTS, .pCreateInfo = &ii};
    VkMemoryRequirements2 ri = {.sType = VK_STRUCTURE_TYPE_MEMORY_REQUIREMENTS_2};
    vkGetDeviceImageMemoryRequirements(c->device, &di, &ri);
    uint32_t bits = rb.memoryTypeBits & ri.memoryRequirements.memoryTypeBits;
    if (!bits) bits = rb.memoryTypeBits;
    VkDeviceSize align = NVN_VPOOL_PAGE;
    if (rb.alignment > align) align = rb.alignment;
    if (ri.memoryRequirements.alignment > align) align = ri.memoryRequirements.alignment;
    VkMemoryRequirements req = {.size = (rb.size + align - 1) & ~(align - 1), .alignment = align, .memoryTypeBits = bits};
    // Chunks share VMA blocks; a pool taken whole (MKW_PHYS_CHUNK=0) gets memory of its own as before.
    VmaAllocationCreateInfo aci = {.flags = size > (64ull << 20) ? VMA_ALLOCATION_CREATE_DEDICATED_MEMORY_BIT : 0,
                                   .requiredFlags = anywhere ? 0 : VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
                                   .preferredFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT};
    res = vmaAllocateMemory(c->vma, &req, &aci, &out->alloc, NULL);
    // NVIDIA gives a buffer and an optimal image no common type outside VRAM (GTX 1050 Ti: buffer and image types of
    // heap 1 differ), so with VRAM full the chunk failed anywhere and its range stayed unbacked (wmem0/wmem1: 52 chunks
    // in a 25 min Grand Prix; --probe-vkmem with heap 0 capped, 29/11/2026). A chunk of the buffer's types alone still
    // backs the pool; an image over it gets memory of its own (bind_pool_memory checks the type).
    if (res != VK_SUCCESS && anywhere && bits != rb.memoryTypeBits) {
        static volatile int32_t n_buffer_only;
        if (plat_inc32(&n_buffer_only) <= 4)
            rt_log("vk: physical pool chunk of %#llx bytes: no memory a buffer and an image share (types %#x of buffer %#x, "
                   "image %#x); buffer types only, images over it get their own", (unsigned long long)size, bits,
                   rb.memoryTypeBits, ri.memoryRequirements.memoryTypeBits);
        req.memoryTypeBits = rb.memoryTypeBits;
        res = vmaAllocateMemory(c->vma, &req, &aci, &out->alloc, NULL);
    }
    if (res != VK_SUCCESS ||
        (res = vmaBindBufferMemory(c->vma, out->alloc, out->buf)) != VK_SUCCESS) {
        if (quiet && res == VK_ERROR_OUT_OF_DEVICE_MEMORY) {
            if (out->alloc) vmaFreeMemory(c->vma, out->alloc);
            vkDestroyBuffer(c->device, out->buf, NULL);
            *out = (PhysChunk){0};
            return -1;
        }
        rt_log("vk: physical pool chunk of %#llx bytes: %s allocation failed (%d)", (unsigned long long)size,
               anywhere ? "any memory" : "device-local", (int)res);
        if (out->alloc) vmaFreeMemory(c->vma, out->alloc);
        vkDestroyBuffer(c->device, out->buf, NULL);
        *out = (PhysChunk){0};
        return 0;
    }
    if (vk_fix_zero()) {   // Switch pool memory starts zeroed; once per chunk, not per image placed in it
        VkCommandBuffer cb = vk_upload_begin();
        vkCmdFillBuffer(cb, out->buf, 0, VK_WHOLE_SIZE, 0);
        VkMemoryBarrier2 mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2, .srcStageMask = VK_PIPELINE_STAGE_2_ALL_TRANSFER_BIT,
                               .srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT, .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | VK_ACCESS_2_MEMORY_WRITE_BIT};
        VkDependencyInfo dep = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &mb};
        vkCmdPipelineBarrier2(cb, &dep);
        vk_upload_end();
    }
    return 1;
}

// Gives chunks [first, last] of r memory, pool_lock not held. A chunk that does not fit stays without memory: the
// virtual pages over it resolve as unmapped, and a later request tries again.
void phys_back(PoolRec *r, uint32_t first, uint32_t last) {
    VkCtx *c = vk_ctx();
    int relieved = 0;
    plat_mutex_lock(&phys_lock);
    for (uint32_t i = first; i <= last && i < r->nchunks; i++) {
        if (r->chunks[i].alloc) continue;
        PhysChunk ch = {0};   // use 0: no part names it yet (MKW_GPU_GUARD read garbage there: --probe-vkmem stopped)
        int got = alloc_chunk(c, chunk_len(r, i), &ch, !relieved, 0);
        // Out of memory: once per call, what an image or a transient buffer gets (vk_mem_relieve: released and idle
        // textures, the open upload batch sent, the GPU waited for), outside phys_lock as the GPU wait may be long.
        // Steam Deck (1 GB UMA carve-out, low preset, 1.8.0 time trial, 13/11/2026): chunks failed while released
        // render targets held 3 256 MiB, and still failed with a vk_texture_trim and retry alone.
        // Once per call: with MKW_PHYS_LAZY=0 a call backs a range of chunks, and the ones after the first that
        // failed try the heap that relieve freed, without relieving again.
        if (got < 0) {
            relieved = 1;
            plat_mutex_unlock(&phys_lock);
            vk_mem_relieve(2 * chunk_len(r, i) + (8ull << 20), "a physical pool chunk");
            plat_mutex_lock(&phys_lock);
            if (r->chunks[i].alloc) continue;   // another thread backed it meanwhile
            got = alloc_chunk(c, chunk_len(r, i), &ch, 1, 0);
        }
        // Still full: system memory, slower but drawn. A chunk left without memory read as unmapped pages, and what
        // the game had placed there drew wrong (#443, #221, #304: RTX 3050 4 GB, a dark band on the road and flicker).
        if (got < 0) {
            got = alloc_chunk(c, chunk_len(r, i), &ch, 0, 1);
            if (got > 0 && phys_host_n++ < 4)
                rt_log("vk: physical pool chunk of %#llx bytes in memory outside the GPU's own (device-local full)",
                       (unsigned long long)chunk_len(r, i));
        }
        if (got <= 0) {
            if (++phys_failed_n <= 8) vram_log_later();
            continue;
        }
        plat_mutex_lock(&pool_lock);   // resolves read the chunk under the shared lock
        r->chunks[i] = ch;
        __atomic_add_fetch(&pool_gen, 1, __ATOMIC_RELEASE);
        plat_mutex_unlock(&pool_lock);
        int64_t n = ++phys_backed_n;
        phys_backed_bytes += (int64_t)chunk_len(r, i);
        if (n <= 4 || !(n & (n - 1)))
            rt_log("vk: %lld physical pool chunks backed, %.0f MiB (last: chunk %u of %u of pool %#llx+%#llx flags %#x)",
                   (long long)n, phys_backed_bytes / 1048576.0, i, r->nchunks, (unsigned long long)r->lo,
                   (unsigned long long)r->size, r->flags);
    }
    plat_mutex_unlock(&phys_lock);
}

int vk_fix_zero(void) {
    static int on = -1;
    if (on < 0) {
        on = cfg_bool("MKW_FIX_ZERO");
    }
    return on;
}

void destroy_rec(VkCtx *c, PoolRec *r) {
    if (vk_guard_on()) {   // a virtual pool's record holds no GPU object: its pages are the physical pools'
        if (r->kind != POOL_VIRT) vk_guard_dead("pool", (uint64_t)(uintptr_t)r->buf, r->lo, r->use);
        for (uint32_t i = 0; i < r->nchunks; i++)
            if (r->chunks[i].alloc) vk_guard_dead("physical pool chunk", (uint64_t)(uintptr_t)r->chunks[i].buf,
                                                  r->lo + i * phys_chunk(), r->chunks[i].use);
    }
    if (r->mheld) vk_mem_prio_hold(r->mheld, 0), r->mheld = VK_NULL_HANDLE;   // before its block can go
    if (r->mbuf) vmaDestroyBuffer(c->vma, r->mbuf, r->malloc_);
    if (r->smap) mem_untrap(r->import_lo, r->import_hi - r->import_lo);   // trapped pages take their bytes from it
    if (r->salloc) vmaDestroyBuffer(c->vma, r->buf, r->salloc), r->buf = VK_NULL_HANDLE;
    if (r->placed) placed_release(c, r);
    if (r->buf) vkDestroyBuffer(c->device, r->buf, NULL);
    if (r->zc) zc_release(r);
    if (r->mem) vkFreeMemory(c->device, r->mem, NULL);
    if (r->smem) shadow_past_release(c, r);
    if (r->no_freeze) mem_freeze_hold(r->import_lo, r->import_hi - r->import_lo, 0);
    for (uint32_t i = 0; i < r->nchunks; i++) {
        if (r->chunks[i].buf) vkDestroyBuffer(c->device, r->chunks[i].buf, NULL);
        if (r->chunks[i].alloc) vmaFreeMemory(c->vma, r->chunks[i].alloc);
    }
    free(r->chunks);
    free(r->pseen);
    free(r->pt);
    free(r);
}

// Lazy pools (MKW_LAZY_POOLS, on by default): a CPU-visible pool gets its GPU storage (shadow copy or import) when
// the GPU first resolves an address in it. MKW sets up ~3.5 GB of such pools while loading a course (run82), the
// 2.4 GB one among them, and the copies did not fit with the rest (run77-run89 died between frames 86 and 155).
int lazy_on(void) {
    static int v = -1;
    if (v < 0) {
        const char *e = cfg_get("MKW_LAZY_POOLS");
        v = !e || !*e || strcmp(e, "0");
    }
    return v;
}

static long n_lazy_backed;
static int64_t lazy_backed_bytes;

// pool_lock held exclusively. The storage is made on a copy of the record and published whole, so a resolve under
// the shared lock never sees a buffer whose contents are not in it yet.
void lazy_back(PoolRec *r) {
    PoolRec tmp = *r;
    mem_settle_begin(r->lo, r->size, 0);   // until its storage is made; an import's own goes on after it (import_settle)
    mem_thaw(r->lo, r->size);
    int ok = import_pool(vk_ctx(), &tmp, r->lo, r->size);
    mem_settle_end(r->lo, r->size, 0);
    if (ok) {
        tmp.lazy = 0;
        *r = tmp;
        long n = ++n_lazy_backed;
        lazy_backed_bytes += (int64_t)r->size;
        if (n <= 4 || !(n & (n - 1)))
            rt_log("vk: %ld lazy pools backed, %.0f MiB (last %#llx+%#llx flags %#x)", n, lazy_backed_bytes / 1048576.0,
                   (unsigned long long)r->lo, (unsigned long long)r->size, r->flags);
    } else {
        r->lazy = 0;   // no storage: as a pool whose import failed at init (its addresses resolve as unbacked)
        int32_t failures = plat_inc32(&n_import_failures);
        rt_log("vk: lazy pool %#llx+%#llx flags %#x: no GPU storage (%d backing failures so far)",
               (unsigned long long)r->lo, (unsigned long long)r->size, r->flags, failures);
    }
}
