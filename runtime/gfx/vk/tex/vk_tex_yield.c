// Texture blocks that go back to the driver when the VRAM budget falls (MKW_VRAM_FOLLOW: 1 on, 0 off).
//
// The driver's budget moves while the game runs: another program, or Windows itself, takes VRAM. The texture pool's
// 256 MiB blocks never go back (vk_tex_image.c), and the passes of vk_tex_pressure.c free textures by age, across
// blocks, so they leave no block empty either: with 400 MiB taken from a simulated 4 GB card at the first race, not one
// of the pool's blocks could be emptied (24/12/2026). Past the budget Windows moves blocks of its own choosing to system
// memory, and when it takes the render targets the race stutters.
//
// So YB_COUNT blocks of YB_SIZE, taken out of the texture pool's share, hold only what can be made again from the game's
// memory: block-compressed textures the CPU wrote. No mirror and no terrain tile goes there. Out of a race, with the
// driver's usage within YB_ROOM of its budget, the blocks with the fewest bytes used lately close: they take nothing
// more, their textures go, and once empty their memory is freed. What is still drawn comes back at its next use, in the
// room there is or in system memory (vk_tex_image.c vma_image), never in a new block past the budget. With YB_BACK free
// again, one block a pass is made anew.
// Each block is a VMA pool of its own, of one block: VMA fixes a pool's smallest block count when it is made, so the
// blocks of a shared one could not leave one by one.
//
// Measured on an RTX 3080 Ti made to read as a smaller card (25/12/2026, 150cc, 2 races a run, runs alternated), presents
// over 25 ms apart from the go to the goal, without -> with:
// - 4 GB with 400 MiB taken from outside, 1080 lines, Shell, Flower and Star Cups, 8 runs a side: 191 -> 97, fewer in 7
//   pairs of 8; 1% low 46 -> 52 fps, GPU 8.3 -> 6.7 ms. The longest frame of the next race's loading 188 -> 235 ms.
// - 6 GB, 1440 lines, 4 runs a side: 37 -> 36, no gain; 0 to 3 blocks went back.
// - 8 GB and the whole 12 GB, 1440 lines: no block ever went back, nothing changed.
// Not measured on a real 4 GB card.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

#define YB_SIZE (64ull << 20)
#define YB_COUNT 12
#define YB_ROOM (32ull << 20)
#define YB_BACK (512ull << 20)
#define YB_EVERY_MS 2000   // the images go once the parts sent are done: the usage falls some frames later
#define YB_HOT 64          // submissions

typedef struct {
    VmaPool pool;   // NULL: given back
    int closing;    // takes no more images; its memory goes once it is empty
} YBlock;
static PlatMutex yb_lock = PLAT_MUTEX_INIT;   // images are made on the replay and the prefetch threads
static YBlock yb[YB_COUNT];                   // yb_lock
static uint32_t yb_type;
static int yb_made;                           // atomic, set last: the blocks exist

static VkResult yb_new(VkCtx *c, VmaPool *pool) {
    VmaPoolCreateInfo pi = {.memoryTypeIndex = yb_type, .blockSize = YB_SIZE, .minBlockCount = 1, .maxBlockCount = 1,
                            .priority = vk_mem_prio_block(TEX_PLACE_YIELD, 1, vk_mem_prio_mode() != VK_MEM_PRIO_OFF)};
    return vmaCreatePool(c->vma, &pi, pool);
}

// On the texture pool's thread, before that pool: the bytes taken, 0 when off or without room.
uint64_t tex_yield_start(VkCtx *c, uint32_t type) {
    const char *e = cfg_get("MKW_VRAM_FOLLOW");
    if (e && *e && strcmp(e, "0") && strcmp(e, "1"))
        rt_log("vk: MKW_VRAM_FOLLOW=%s is not 0 or 1: default used", e);
    uint64_t usage, budget;
    if ((e && !strcmp(e, "0")) || !vk_vram_live(&usage, &budget)) return 0;
    if (usage + YB_COUNT * YB_SIZE > budget) return 0;
    yb_type = type;
    int n = 0;
    plat_mutex_lock(&yb_lock);
    while (n < YB_COUNT && yb_new(c, &yb[n].pool) == VK_SUCCESS) n++;
    if (n < YB_COUNT) yb[n].pool = NULL;
    plat_mutex_unlock(&yb_lock);
    rt_log("vk: %d texture blocks of %llu MiB that go back when the VRAM budget falls (MKW_VRAM_FOLLOW)", n, YB_SIZE >> 20);
    if (n) __atomic_store_n(&yb_made, 1, __ATOMIC_RELEASE);
    return (uint64_t)n * YB_SIZE;
}

int tex_yield_on(void) { return __atomic_load_n(&yb_made, __ATOMIC_ACQUIRE); }

// Images gone, device idle (vk_tex_pool_stop, its thread joined).
void tex_yield_stop(VkCtx *c) {
    __atomic_store_n(&yb_made, 0, __ATOMIC_RELEASE);
    for (int i = 0; i < YB_COUNT; i++) {
        if (yb[i].pool) vmaDestroyPool(c->vma, yb[i].pool);
        yb[i] = (YBlock){0};
    }
}

// The image in the first open block with room for it: that block's number + 1, 0 when none has.
int tex_yield_image(VkCtx *c, const VkImageCreateInfo *ci, VkImage *img, VmaAllocation *alloc) {
    VkImage im;
    if (vkCreateImage(c->device, ci, NULL, &im) != VK_SUCCESS) return 0;
    VkMemoryRequirements mr;
    vkGetImageMemoryRequirements(c->device, im, &mr);
    int at = 0;
    plat_mutex_lock(&yb_lock);
    for (int i = 0; i < YB_COUNT && !at && mr.memoryTypeBits >> yb_type & 1 && mr.size <= YB_SIZE; i++) {
        VmaAllocationCreateInfo ai = {.pool = yb[i].pool};
        if (yb[i].pool && !yb[i].closing && vmaAllocateMemoryForImage(c->vma, im, &ai, alloc, NULL) == VK_SUCCESS) at = i + 1;
    }
    plat_mutex_unlock(&yb_lock);
    if (at && vmaBindImageMemory(c->vma, *alloc, im) != VK_SUCCESS) {
        vmaFreeMemory(c->vma, *alloc);
        at = 0;
    }
    if (at) *img = im;
    else *alloc = NULL, vkDestroyImage(c->device, im, NULL);
    return at;
}

// Whether a new block of that size stays inside the live budget. The driver is asked again every 100 ms; what was
// granted between two answers is counted here.
int tex_yield_room(uint64_t bytes) {
    static PlatMutex lk = PLAT_MUTEX_INIT;
    static uint64_t at, left;
    plat_mutex_lock(&lk);
    uint64_t now = plat_now_ms(), usage, budget;
    if (!at || now - at >= 100) {
        at = now;
        left = !vk_vram_live(&usage, &budget) ? UINT64_MAX : budget > usage + YB_ROOM ? budget - usage - YB_ROOM : 0;
    }
    int ok = left >= bytes;
    if (ok && left != UINT64_MAX) left -= bytes;
    plat_mutex_unlock(&lk);
    return ok;
}

typedef struct { uint64_t all, hot; int fixed; } YUse;   // textures' bytes; fixed: one cannot be made again

// The open block with the fewest bytes used lately, then the fewest bytes; -1 when none may close.
static int yb_choose(const YBlock *b, const YUse *u, int n) {
    int best = -1;
    for (int i = 0; i < n; i++) {
        if (!b[i].pool || b[i].closing || u[i].fixed) continue;
        if (best < 0 || u[i].hot < u[best].hot || (u[i].hot == u[best].hot && u[i].all < u[best].all)) best = i;
    }
    return best;
}

// yb_lock held. The blocks closed earlier and empty by now are freed; the bytes of those not empty yet.
static uint64_t yb_free_empty(VkCtx *c) {
    uint64_t leaving = 0;
    for (int i = 0; i < YB_COUNT; i++) {
        if (!yb[i].pool || !yb[i].closing) continue;
        VmaStatistics s;
        vmaGetPoolStatistics(c->vma, yb[i].pool, &s);
        if (s.allocationCount) leaving += YB_SIZE;
        else vmaDestroyPool(c->vma, yb[i].pool), yb[i] = (YBlock){0};
    }
    return leaving;
}

static int yb_reopen(VkCtx *c) {
    for (int i = 0; i < YB_COUNT; i++) {
        if (yb[i].pool) continue;
        if (yb_new(c, &yb[i].pool) != VK_SUCCESS) yb[i].pool = NULL;
        return yb[i].pool != NULL;
    }
    return 0;
}

// The texture lock held (tex_pressure, each submit), on the replay thread. Nothing in a race: the frame waits for it.
void tex_yield_pass(VkCtx *c) {
    static uint64_t next_ms, passes;
    if (!tex_yield_on() || race_scene_on()) return;
    uint64_t now = plat_now_ms(), usage, budget;
    if (now < next_ms) return;
    next_ms = now + YB_EVERY_MS;
    plat_mutex_lock(&yb_lock);
    uint64_t leaving = yb_free_empty(c);
    if (!vk_vram_live(&usage, &budget) || usage + YB_ROOM <= budget + leaving) {
        int back = !leaving && budget > usage && budget - usage >= YB_BACK && yb_reopen(c);
        plat_mutex_unlock(&yb_lock);
        if (back) rt_log("vk: VRAM usage %llu of %llu MiB budget: a texture block made again", (unsigned long long)(usage >> 20),
                         (unsigned long long)(budget >> 20));
        return;
    }
    uint64_t need = usage + YB_ROOM - budget - leaving, got = 0;
    YUse use[YB_COUNT] = {0};
    for (uint32_t i = 0; i < by_key.cap; i++) {   // the released ones too
        const Tex *e = by_key.vals[i];
        if (!e || !e->alloc || e->place != TEX_PLACE_YIELD) continue;
        YUse *u = &use[e->yblock];
        VmaAllocationInfo vi;
        vmaGetAllocationInfo(c->vma, e->alloc, &vi);
        u->all += vi.size;
        if (!tex_recreatable(e)) u->fixed = 1;
        else if (!e->released && submit_epoch - e->seen <= YB_HOT) u->hot += vi.size;
    }
    int closed = 0, now_closed[YB_COUNT] = {0};
    for (int b; got < need && (b = yb_choose(yb, use, YB_COUNT)) >= 0; got += YB_SIZE)
        yb[b].closing = now_closed[b] = 1, closed++;
    plat_mutex_unlock(&yb_lock);
    if (!closed) return;
    int out = 0;
    Tex **v = malloc(sizeof *v * ((size_t)by_key.n + 1));
    for (uint32_t i = 0; v && i < by_key.cap; i++) {   // collected first: destroy_idle changes the table
        Tex *e = by_key.vals[i];
        if (e && e->alloc && e->place == TEX_PLACE_YIELD && now_closed[e->yblock]) v[out++] = e;
    }
    for (int i = 0; i < out; i++) destroy_idle(v[i]);
    free(v);
    passes++;
    if (passes <= 32 || !(passes & (passes - 1)))
        rt_log("vk: VRAM usage %llu of %llu MiB budget: %d texture blocks of %llu MiB go back, %d textures out (pass %llu, "
               "MKW_VRAM_FOLLOW)", (unsigned long long)(usage >> 20), (unsigned long long)(budget >> 20), closed,
               YB_SIZE >> 20, out, (unsigned long long)passes);
}
