// The texture queue: textures made ahead of their first use (vk_tex_ahead.c, vk_tex_copyahead.c) are uploaded, decoded and
// encoded on a compute queue of their own, beside the frame. On the graphics queue 100-300 M texels at a time (18-54 ms of
// GPU) stood before the frame, and before the small read-backs the game's main thread waits for: every late race frame
// of a run with the textures made ahead there (12 of 12, dg-1, 27/12/2026, RTX 3080 Ti).
//
// Between vk_upq_enter and vk_upq_leave a thread's vk_upload_begin..end records here. Batch v signals the timeline
// semaphore to v; the first use of what it made (vk_upq_need) makes the next graphics submission wait for it (vk_upq_take),
// and with it every later one on that queue. Images and buffers both queues use are made VK_SHARING_MODE_CONCURRENT.
//
// Lock order: the texture lock, then lk, then the upload or the queue lock. Never lk under those two.
#include <string.h>

#include "host.h"
#include "vk.h"
#include "platform/platform.h"

#define UPQ_BATCHES 256
#define UPQ_TEXELS (16ull << 20)   // a batch is sent past this much work, so that its first textures are ready early
static PlatRMutex lk = PLAT_RMUTEX_INIT;
static VkSemaphore sem;
static VkCommandPool pool;
static VkCommandBuffer cbs[UPQ_BATCHES];   // batch v's: v % UPQ_BATCHES
static uint64_t cur, sent;                 // the newest batch, open or not; the newest one sent (sent <= cur)
static uint64_t open_texels;
static int is_open;
static uint64_t need, waited;              // the newest batch a use needs; the newest one a graphics submission waits for
static uint64_t n_take, n_late;            // submissions that waited, and those whose batch was not done yet (queue lock)
static _Thread_local int here, user;       // recording on this queue now; a thread that has

// The family and queue number for the textures made ahead: a compute queue no one else submits to, VK_QUEUE_FAMILY_IGNORED
// when the GPU has none. The clock keeper's family (vk_pstate.c) serves with a second queue; the transfer's and the
// optical flow's do not, a family is asked for once. Timestamps are MKW_ASTC_TIME's.
uint32_t vk_upq_pick(const VkCtx *c, const VkQueueFamilyProperties *qp, uint32_t n, uint32_t *index) {
    for (uint32_t i = 0; i < n; i++) {
        uint32_t taken = i == c->clk_family;
        if (i == c->gfx_family || i == c->xfer_family || i == c->of_family || !(qp[i].queueFlags & VK_QUEUE_COMPUTE_BIT) ||
            (qp[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) || qp[i].queueCount <= taken || !qp[i].timestampValidBits)
            continue;
        *index = taken;
        return i;
    }
    *index = 0;
    return VK_QUEUE_FAMILY_IGNORED;
}

int vk_upq_on(void) { const VkCtx *c = vk_ctx(); return c && c->texq != VK_NULL_HANDLE; }
int vk_upq_here(void) { return here; }
void vk_upq_enter(void) { here = user = 1; }
void vk_upq_leave(void) { here = 0; }

uint64_t vk_upq_done(void) {
    uint64_t v = 0;
    VkSemaphore s = __atomic_load_n(&sem, __ATOMIC_ACQUIRE);
    if (s) vkGetSemaphoreCounterValue(vk_ctx()->device, s, &v);
    return v;
}
uint64_t vk_upq_last(void) { return __atomic_load_n(&cur, __ATOMIC_ACQUIRE); }
// The batch that what this thread lets go of waits for: any up to the newest may use it. Nothing for a thread that records
// none: what it frees when memory is full must not wait for a batch still open (vk_mem_defer_queue names the exceptions).
uint64_t vk_upq_defers(void) { return user ? vk_upq_last() : 0; }

// Waits for the batches sent. No lock taken: for a thread that may hold the upload lock.
void vk_upq_wait(void) {
    uint64_t v = __atomic_load_n(&sent, __ATOMIC_ACQUIRE);
    VkSemaphore s = __atomic_load_n(&sem, __ATOMIC_ACQUIRE);
    if (!s || !v) return;
    VkSemaphoreWaitInfo wi = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO, .semaphoreCount = 1, .pSemaphores = &s, .pValues = &v};
    vkWaitSemaphores(vk_ctx()->device, &wi, UINT64_MAX);
}

static void make(VkCtx *c) {   // lk held
    VkSemaphoreTypeCreateInfo ti = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO,
                                    .semaphoreType = VK_SEMAPHORE_TYPE_TIMELINE};
    VkSemaphoreCreateInfo si = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, .pNext = &ti};
    VkCommandPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                  .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = c->texq_family};
    VkSemaphore s = VK_NULL_HANDLE;
    VkResult r = vkCreateSemaphore(c->device, &si, NULL, &s);
    if (r == VK_SUCCESS) r = vkCreateCommandPool(c->device, &pi, NULL, &pool);
    VkCommandBufferAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = pool,
                                      .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = UPQ_BATCHES};
    if (r == VK_SUCCESS) r = vkAllocateCommandBuffers(c->device, &ai, cbs);
    if (r != VK_SUCCESS) rt_fatal("vk: the texture queue's objects could not be made (%d)", (int)r);
    __atomic_store_n(&sem, s, __ATOMIC_RELEASE);
}

VkCommandBuffer vk_upq_begin(void) {
    VkCtx *c = vk_ctx();
    plat_rmutex_lock(&lk);
    if (!sem) make(c);
    if (is_open) return cbs[cur % UPQ_BATCHES];
    uint64_t v = cur + 1;
    if (v > UPQ_BATCHES && vk_upq_done() < v - UPQ_BATCHES) {   // the ring is full: its oldest batch first
        uint64_t oldest = v - UPQ_BATCHES;
        VkSemaphoreWaitInfo wi = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO, .semaphoreCount = 1, .pSemaphores = &sem,
                                  .pValues = &oldest};
        VkResult r = vkWaitSemaphores(c->device, &wi, UINT64_MAX);
        if (r != VK_SUCCESS) rt_fatal("vk: waiting for the texture queue failed (%d)", (int)r);
    }
    VkCommandBuffer cb = cbs[v % UPQ_BATCHES];
    vkResetCommandBuffer(cb, 0);
    VkCommandBufferBeginInfo bi = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                                   .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    vkBeginCommandBuffer(cb, &bi);
    is_open = 1, open_texels = 0;
    __atomic_store_n(&cur, v, __ATOMIC_RELEASE);
    return cb;
}
void vk_upq_end(void) { plat_rmutex_unlock(&lk); }

void vk_upq_work(uint64_t texels) { open_texels += texels; }   // between begin and end

// Sends the open batch; over: only once it holds UPQ_TEXELS.
void vk_upq_flush(int over) {
    if (!__atomic_load_n(&sem, __ATOMIC_ACQUIRE)) return;
    VkCtx *c = vk_ctx();
    plat_rmutex_lock(&lk);
    if (is_open && (!over || open_texels >= UPQ_TEXELS)) {
        VkCommandBuffer cb = cbs[cur % UPQ_BATCHES];
        vkEndCommandBuffer(cb);
        VkCommandBufferSubmitInfo ci = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, .commandBuffer = cb};
        VkSemaphoreSubmitInfo si = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, .semaphore = sem, .value = cur,
                                    .stageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT};
        VkSubmitInfo2 s2 = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO_2, .commandBufferInfoCount = 1, .pCommandBufferInfos = &ci,
                            .signalSemaphoreInfoCount = 1, .pSignalSemaphoreInfos = &si};
        VkResult r;
        int ms = 0;
        vk_queue_lock();   // vkDeviceWaitIdle, called under it, wants every queue still
        do r = vkQueueSubmit2(c->texq, 1, &s2, VK_NULL_HANDLE);
        while (vk_submit_again(r, &ms));
        vk_queue_unlock();
        if (vk_lost(r)) vk_exec_recent_log();
        if (r != VK_SUCCESS) rt_fatal("vk: texture queue submit failed (%d)", (int)r);
        is_open = 0;
        __atomic_store_n(&sent, cur, __ATOMIC_RELEASE);
        if (cur % 1024 == 0)
            rt_log("vk: texture queue: %llu batches; %llu graphics submissions waited for one, %llu of them not done yet",
                   (unsigned long long)cur, (unsigned long long)__atomic_load_n(&n_take, __ATOMIC_RELAXED),
                   (unsigned long long)__atomic_load_n(&n_late, __ATOMIC_RELAXED));
    }
    plat_rmutex_unlock(&lk);
}

// What batch v made is about to be used by the graphics queue (v 0: nothing of this queue's). Sends it if it is still open.
void vk_upq_need(uint64_t v) {
    if (!v) return;
    if (v > __atomic_load_n(&sent, __ATOMIC_ACQUIRE)) vk_upq_flush(0);
    uint64_t o = __atomic_load_n(&need, __ATOMIC_RELAXED);
    while (o < v && !__atomic_compare_exchange_n(&need, &o, v, 1, __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {}
}

// The queue lock held: 1 with what the graphics submission about to be made waits for, 0 when an earlier one waited for it.
int vk_upq_take(VkSemaphoreSubmitInfo *w) {
    uint64_t v = __atomic_load_n(&need, __ATOMIC_ACQUIRE);
    if (v <= waited) return 0;
    waited = v;
    __atomic_add_fetch(&n_take, 1, __ATOMIC_RELAXED);
    if (vk_upq_done() < v) __atomic_add_fetch(&n_late, 1, __ATOMIC_RELAXED);
    *w = (VkSemaphoreSubmitInfo){.sType = VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, .semaphore = sem, .value = v,
                                 .stageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT};
    return 1;
}

void vk_upq_shutdown(void) {   // the device is idle
    VkCtx *c = vk_ctx();
    if (!c || !sem) return;
    vkDestroySemaphore(c->device, sem, NULL), vkDestroyCommandPool(c->device, pool, NULL);
    sem = VK_NULL_HANDLE, pool = VK_NULL_HANDLE, is_open = 0, cur = sent = need = waited = 0;
}
