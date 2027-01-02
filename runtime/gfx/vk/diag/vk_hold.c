// MKW_CAP_LATE=1 (diagnosis, a capture's replay: cap/cap_replay.c): the picture with the game one frame ahead of the GPU
// (MKW_FENCE_LATE), at its worst and the same in every replay. Every queue submission of a frame is kept here instead
// of going to the queue, and goes once the next frame is recorded whole: its GPU work then runs with the game's memory
// as the next frame leaves it, so a read of that memory on the GPU's timeline that should have been a copy made while
// recording shows in the picture. A replay without it only shows what the two happened to overlap.
// - Queue order is the order of the calls: a sparse bind, which goes to the queue by itself, sends what is kept first.
// - Whoever waits for the GPU sends what is kept first (vk_hold_all), or it would wait for ever: counted by who, for each
//   is a wait the game would have made too, and what it sent early no longer overlaps the next frame.
#include <stdlib.h>
#include <string.h>

#include "host.h"
#include "platform/platform.h"
#include "vk.h"
#include "vk_mem_internal.h"

#define SEMS 4
typedef struct {
    VkQueue q;
    VkCommandBufferSubmitInfo *cb;
    VkSemaphoreSubmitInfo wait[SEMS], sig[SEMS];
    uint32_t ncb, nwait, nsig;
    VkFence fence;
    uint64_t frame;
} Kept;

int vk_hold_on;
static Kept *kept;   // queue lock: everything here
static int nkept, ckept;
static uint64_t frame_now, n_sent_late, n_sent_early;
#define WHO_N 16
static struct { const char *who; uint64_t n, subs; } whos[WHO_N];

static void send_one(Kept *k) {
    VkSubmitInfo2 si = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO_2, .commandBufferInfoCount = k->ncb, .pCommandBufferInfos = k->cb,
                        .waitSemaphoreInfoCount = k->nwait, .pWaitSemaphoreInfos = k->wait,
                        .signalSemaphoreInfoCount = k->nsig, .pSignalSemaphoreInfos = k->sig};
    VkResult r;
    int ms = 0;
    do r = vkQueueSubmit2(k->q, 1, &si, k->fence);
    while (vk_submit_again(r, &ms));
    if (r != VK_SUCCESS) rt_fatal("vk: a kept submission failed (%d; MKW_CAP_LATE)", (int)r);
    free(k->cb);
}

// Queue lock held: those of frames up to last, in order; how many.
static int send_up_to(uint64_t last) {
    int n = 0;
    while (n < nkept && kept[n].frame <= last) send_one(&kept[n++]);
    nkept -= n;
    memmove(kept, kept + n, (size_t)nkept * sizeof *kept);
    return n;
}

void vk_hold_start(void) {
    vk_queue_lock();
    vk_hold_on = 1;
    vk_queue_unlock();
}

VkResult vk_hold_submit(VkQueue q, const VkSubmitInfo2 *si, VkFence fence) {
    if (si->waitSemaphoreInfoCount > SEMS || si->signalSemaphoreInfoCount > SEMS)
        rt_fatal("vk: a submission with %u and %u semaphores cannot be kept (MKW_CAP_LATE)", si->waitSemaphoreInfoCount,
                 si->signalSemaphoreInfoCount);
    if (nkept == ckept) vk_mem_grow((void **)&kept, &ckept, sizeof *kept);
    Kept *k = &kept[nkept++];
    *k = (Kept){.q = q, .ncb = si->commandBufferInfoCount, .nwait = si->waitSemaphoreInfoCount,
                .nsig = si->signalSemaphoreInfoCount, .fence = fence, .frame = frame_now};
    if (k->ncb) {
        if (!(k->cb = malloc(k->ncb * sizeof *k->cb))) rt_fatal("vk: out of memory for a kept submission");
        memcpy(k->cb, si->pCommandBufferInfos, k->ncb * sizeof *k->cb);
    }
    if (k->nwait) memcpy(k->wait, si->pWaitSemaphoreInfos, k->nwait * sizeof *k->wait);
    if (k->nsig) memcpy(k->sig, si->pSignalSemaphoreInfos, k->nsig * sizeof *k->sig);
    return VK_SUCCESS;
}

void vk_hold_frame(void) {
    vk_queue_lock();
    if (frame_now) n_sent_late += (uint64_t)send_up_to(frame_now - 1);
    frame_now++;
    vk_queue_unlock();
}

void vk_hold_all(const char *who) {
    if (!vk_hold_on) return;
    vk_queue_lock();
    int n = send_up_to(UINT64_MAX);
    n_sent_early += (uint64_t)n;
    for (int i = 0; n && i < WHO_N; i++) {
        if (whos[i].who && strcmp(whos[i].who, who)) continue;
        whos[i].who = who, whos[i].n++, whos[i].subs += (uint64_t)n;
        break;
    }
    vk_queue_unlock();
}

// How far into the frame the game has to wait for what it reads at the fence (vk_tex_wb.c): the op that wrote it last.
void vk_hold_reads(uint64_t addr, uint64_t fence, uint64_t pos) {
    static volatile int32_t n;
    if (plat_inc32(&n) <= 40)
        rt_log("cap: late: the game reads texture %#llx at the fence of submission %llu: last written by its op %llu",
               (unsigned long long)addr, (unsigned long long)fence, (unsigned long long)pos);
}

void vk_hold_log(void) {
    rt_log("cap: late: %llu submissions ran after the next frame was recorded, %llu went before (MKW_CAP_LATE)",
           (unsigned long long)n_sent_late, (unsigned long long)n_sent_early);
    for (int i = 0; i < WHO_N && whos[i].who; i++)
        rt_log("cap: late: sent early by %s: %llu times, %llu submissions", whos[i].who, (unsigned long long)whos[i].n,
               (unsigned long long)whos[i].subs);
}
