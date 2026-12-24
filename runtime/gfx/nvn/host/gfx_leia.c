// The woven output (gfx_leia.h): the images both APIs have, the order between them, and when the runtime is started.
//
// - A frame: the present's commands draw the two pictures into `views`; the weaver reads it and writes `woven`; a copy
//   takes that to the swapchain, pixel for pixel. On Windows the weave is Direct3D's: the three are kept in order by one
//   fence both APIs have, a timeline semaphore here, whose value goes up by two a frame (ready, done). On Linux it is
//   recorded with the copy and the frame is one submission.
// - Making the runtime's weaver takes from half a second to several, so a thread does it, and the picture is flat until
//   then. With no display (it is off, or its service does not answer) it is tried again every few seconds.
// - The pictures are never drawn by the runtime's own scaling: views is exactly twice the window and the woven picture is
//   not resampled, which would blur one eye's columns into the other's.
#include "gfx_leia.h"

#include <stdio.h>
#include <string.h>

#include "cfg.h"
#include "gfx_wsys.h"
#include "host.h"
#include "leia.h"
#include "platform/platform.h"
#include "ui/menu/menu.h"
#ifdef _WIN32
#include <windows.h>
#include <vulkan/vulkan_win32.h>
#endif

#define RETRY_NS 4000000000ull    // after a display that did not answer
#define SETTLE_NS 300000000ull    // the window keeps its size this long before the weaver is made for it
#define LOOK_NS 500000000ull      // how often the window's place is asked
#define SLOTS (2 * VK_FG_MAX)     // the present's

enum { CLOSED, OPENING, OPENED, READY, CLOSING };

typedef struct { VkImage img; VkDeviceMemory mem; VkImageView view; } Image;

static struct {
    int32_t state;     // the worker sets OPENED and CLOSED, the present thread the others
    LeiaOpen want;     // what the worker opens, and what is open
    LeiaShared share;
    int failed;        // leia_open's answer
    char err[600], said[600];   // why not, and what the log has already
    uint64_t retry, size_ns, look;
    uint32_t w, h;     // the window as asked for last, since size_ns
    VkFormat fmt;
    int on_display, flat_said;
    Image views, woven;
    VkSemaphore sem;
    uint64_t value;    // the last frame's `done`
    VkCommandPool pool;
    VkCommandBuffer cb[SLOTS];
    uint32_t cfg;      // the settings the weaver was tuned with
    int tuned;
    uint64_t frames;
    int late;          // late latching as logged last
    int fails;
    int breaks;        // submissions that failed, since the mode was chosen
} G;

// ---- images and the semaphore

static uint32_t mem_type(uint32_t bits) {
    const VkPhysicalDeviceMemoryProperties *p = &vk_ctx()->mem_props;
    for (uint32_t i = 0; i < p->memoryTypeCount; i++)
        if (bits >> i & 1 && p->memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) return i;
    return UINT32_MAX;
}

static void image_free(Image *m) {
    VkDevice d = vk_ctx()->device;
    if (m->view) vkDestroyImageView(d, m->view, NULL);
    if (m->img) vkDestroyImage(d, m->img, NULL);
    if (m->mem) vkFreeMemory(d, m->mem, NULL);
    *m = (Image){0};
}

static int image_make(Image *m, uint32_t w, uint32_t h, VkFormat fmt, void *handle) {
    VkCtx *c = vk_ctx();
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = fmt,
                            .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 1, .samples = VK_SAMPLE_COUNT_1_BIT,
                            .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT |
                                     VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT};
    VkMemoryDedicatedAllocateInfo own = {.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO};
    uint32_t bits = UINT32_MAX;
#ifdef _WIN32
    VkExternalMemoryImageCreateInfo ext = {.sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO,
                                           .handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_D3D11_TEXTURE_BIT};
    VkImportMemoryWin32HandleInfoKHR imp = {.sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_WIN32_HANDLE_INFO_KHR,
                                            .handleType = VK_EXTERNAL_MEMORY_HANDLE_TYPE_D3D11_TEXTURE_BIT, .handle = handle};
    if (handle) {
        PFN_vkGetMemoryWin32HandlePropertiesKHR props =
            (PFN_vkGetMemoryWin32HandlePropertiesKHR)vkGetDeviceProcAddr(c->device, "vkGetMemoryWin32HandlePropertiesKHR");
        VkMemoryWin32HandlePropertiesKHR hp = {.sType = VK_STRUCTURE_TYPE_MEMORY_WIN32_HANDLE_PROPERTIES_KHR};
        if (!props || props(c->device, VK_EXTERNAL_MEMORY_HANDLE_TYPE_D3D11_TEXTURE_BIT, handle, &hp) != VK_SUCCESS) return 0;
        bits = hp.memoryTypeBits, ci.pNext = &ext, own.pNext = &imp;
    }
#else
    (void)handle;
#endif
    if (vkCreateImage(c->device, &ci, NULL, &m->img) != VK_SUCCESS) return m->img = VK_NULL_HANDLE, 0;
    VkMemoryRequirements rq;
    vkGetImageMemoryRequirements(c->device, m->img, &rq);
    own.image = m->img;
    VkMemoryAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .pNext = &own, .allocationSize = rq.size,
                               .memoryTypeIndex = mem_type(rq.memoryTypeBits & bits)};
    if (ai.memoryTypeIndex == UINT32_MAX || vkAllocateMemory(c->device, &ai, NULL, &m->mem) != VK_SUCCESS) return m->mem = VK_NULL_HANDLE, 0;
    if (vkBindImageMemory(c->device, m->img, m->mem, 0) != VK_SUCCESS) return 0;
    VkImageViewCreateInfo vi = {.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO, .image = m->img,
                                .viewType = VK_IMAGE_VIEW_TYPE_2D, .format = fmt,
                                .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    if (vkCreateImageView(c->device, &vi, NULL, &m->view) != VK_SUCCESS) return m->view = VK_NULL_HANDLE, 0;
    return 1;
}

static int semaphore_make(void *fence) {
    if (!fence) return 1;
#ifdef _WIN32
    VkCtx *c = vk_ctx();
    VkSemaphoreTypeCreateInfo tl = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO, .semaphoreType = VK_SEMAPHORE_TYPE_TIMELINE};
    VkPhysicalDeviceExternalSemaphoreInfo q = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_EXTERNAL_SEMAPHORE_INFO, .pNext = &tl,
                                               .handleType = VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_D3D12_FENCE_BIT};
    VkExternalSemaphoreProperties can = {.sType = VK_STRUCTURE_TYPE_EXTERNAL_SEMAPHORE_PROPERTIES};
    vkGetPhysicalDeviceExternalSemaphoreProperties(c->phys, &q, &can);
    PFN_vkImportSemaphoreWin32HandleKHR import =
        (PFN_vkImportSemaphoreWin32HandleKHR)vkGetDeviceProcAddr(c->device, "vkImportSemaphoreWin32HandleKHR");
    if (!import || !(can.externalSemaphoreFeatures & VK_EXTERNAL_SEMAPHORE_FEATURE_IMPORTABLE_BIT)) return 0;
    VkSemaphoreCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, .pNext = &tl};
    if (vkCreateSemaphore(c->device, &ci, NULL, &G.sem) != VK_SUCCESS) return G.sem = VK_NULL_HANDLE, 0;
    VkImportSemaphoreWin32HandleInfoKHR ii = {.sType = VK_STRUCTURE_TYPE_IMPORT_SEMAPHORE_WIN32_HANDLE_INFO_KHR, .semaphore = G.sem,
                                              .handleType = VK_EXTERNAL_SEMAPHORE_HANDLE_TYPE_D3D12_FENCE_BIT, .handle = fence};
    return import(c->device, &ii) == VK_SUCCESS;
#else
    return 0;
#endif
}

static void handles_close(void) {
#ifdef _WIN32
    void **h[3] = {&G.share.views, &G.share.woven, &G.share.fence};
    for (int i = 0; i < 3; i++)
        if (*h[i]) CloseHandle(*h[i]), *h[i] = NULL;
#endif
}

static int attach(void) {
    VkCtx *c = vk_ctx();
    const LeiaOpen *o = &G.want;
    int ok = image_make(&G.views, 2 * o->w, o->h, o->format, G.share.views) &&
             image_make(&G.woven, o->w, o->h, o->format, G.share.woven) && semaphore_make(G.share.fence);
    handles_close();   // an import keeps its own reference
    if (ok && !G.pool) {
        VkCommandPoolCreateInfo pci = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                       .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = c->gfx_family};
        ok = vkCreateCommandPool(c->device, &pci, NULL, &G.pool) == VK_SUCCESS;
        VkCommandBufferAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = G.pool,
                                          .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = SLOTS};
        if (ok && vkAllocateCommandBuffers(c->device, &ai, G.cb) != VK_SUCCESS) ok = 0;
        if (!ok && G.pool) vkDestroyCommandPool(c->device, G.pool, NULL), G.pool = VK_NULL_HANDLE;
    }
    G.value = 0, G.frames = 0, G.fails = 0, G.tuned = 0, G.late = -1, G.look = 0, G.on_display = 1;
    return ok && leia_attach(G.views.view, G.woven.view);
}

static void detach(void) {
    VkCtx *c = vk_ctx();
    vk_queue_lock();   // vkDeviceWaitIdle needs every queue to itself
    vkDeviceWaitIdle(c->device);
    vk_queue_unlock();
    image_free(&G.views), image_free(&G.woven);
    if (G.sem) vkDestroySemaphore(c->device, G.sem, NULL), G.sem = VK_NULL_HANDLE;
}

// ---- the worker

static void worker(void *arg) {
    (void)arg;
    if (__atomic_load_n(&G.state, __ATOMIC_ACQUIRE) == CLOSING) {
        leia_close();
        __atomic_store_n(&G.state, CLOSED, __ATOMIC_RELEASE);
        return;
    }
    G.failed = leia_open(&G.want, &G.share, G.err, sizeof G.err);
    __atomic_store_n(&G.state, G.failed ? CLOSED : OPENED, __ATOMIC_RELEASE);
}

static void work(int state) {
    __atomic_store_n(&G.state, state, __ATOMIC_RELEASE);
    if (!plat_thread_spawn(worker, NULL, "leiasr", 1 << 20)) worker(NULL);
}

static void say(const char *why) {   // once, not at every try
    if (!strcmp(why, G.said)) return;
    snprintf(G.said, sizeof G.said, "%s", why);
    rt_log("gfx: 3D display: %s: the picture stays flat%s", why, G.failed == LEIA_FAIL_DISPLAY ? ", trying again every few seconds" : "");
}

static int refuse(int why, const char *text) {
    snprintf(G.err, sizeof G.err, "%s", text), G.failed = why;
    return say(G.err), 0;
}

// ---- the present thread

static void tune(void) {
    if (G.tuned && G.cfg == cfg_version()) return;
    G.tuned = 1, G.cfg = cfg_version();
    static const char *const act[] = {"auto", "off", "static", "dynamic"};
    const char *v = cfg_value("MKW_STEREO_ACT");
    int a = 0;
    for (int i = 0; i < 4; i++)
        if (!strcmp(v, act[i])) a = i;
    int c = cfg_int("MKW_STEREO_CONTRAST");
    leia_tune(a, c >= 100 ? 0 : (float)c / 100);
}

static void opened(void) {
    char name[600] = "";
    int act = -1;
    float contrast = 0;
    leia_runtime_name(name, sizeof name), leia_own_tuning(&act, &contrast);
    rt_log("gfx: 3D display: LeiaSR runtime %s; weaving %ux%u, its anti-crosstalk mode %d, contrast %.2f", name, G.want.w, G.want.h,
           act, contrast);
    G.said[0] = 0, G.failed = 0;
}

int gfx_leia_ready(VkFormat fmt, uint32_t w, uint32_t h, GfxLeiaViews *out) {
    uint64_t now = plat_now_ns();
    if (fmt != VK_FORMAT_B8G8R8A8_UNORM && fmt != VK_FORMAT_R8G8B8A8_UNORM) return 0;   // (HDR10 until the swapchain changes)
    if (G.w != w || G.h != h || G.fmt != fmt) G.w = w, G.h = h, G.fmt = fmt, G.size_ns = now;
    switch (__atomic_load_n(&G.state, __ATOMIC_ACQUIRE)) {
    case CLOSED:
        if (G.failed) say(G.err);
        if (now < G.retry || now - G.size_ns < SETTLE_NS || !w || !h) return 0;
        G.retry = now + RETRY_NS;
        VkCtx *c = vk_ctx();
#ifdef _WIN32
        if (!c->has_d3d_share) return refuse(LEIA_FAIL_RESTART, "chosen after the start, it needs a restart of the game");
        if (c->has_d3d_share < 0) return refuse(LEIA_FAIL_RUNTIME, "the GPU's driver cannot share images with Direct3D");
#endif
        VkPhysicalDeviceIDProperties id = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ID_PROPERTIES};
        VkPhysicalDeviceProperties2 pid = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &id};
        vkGetPhysicalDeviceProperties2(c->phys, &pid);
        G.want = (LeiaOpen){.window = wsys_native(), .w = w, .h = h, .format = fmt, .phys = c->phys, .device = c->device,
                            .queue = c->gfx_queue, .family = c->gfx_family, .has_luid = id.deviceLUIDValid == VK_TRUE};
        memcpy(G.want.luid, id.deviceLUID, sizeof G.want.luid);
        work(OPENING);
        return 0;
    case OPENED:
        if (!attach()) {
            detach();
            refuse(LEIA_FAIL_RUNTIME, "its images could not be shared with Vulkan");
            G.retry = UINT64_MAX;   // it would fail the same way again
            work(CLOSING);
            return 0;
        }
        opened();
        __atomic_store_n(&G.state, READY, __ATOMIC_RELEASE);
        break;
    case READY: break;
    default: return 0;
    }
    if (G.want.w != w || G.want.h != h || G.want.format != fmt) {   // made anew for it once it keeps that size
        detach();
        G.retry = 0;
        work(CLOSING);
        return 0;
    }
    if (now >= G.look) {
        G.look = now + LOOK_NS;
        G.on_display = leia_on_display();
        if (G.flat_said == G.on_display) {
            G.flat_said = !G.on_display;
            rt_log("gfx: 3D display: the window %s", G.on_display ? "is on it" : "is not on it: the picture is flat there");
        }
        int late = leia_late_latching();
        if (G.frames > 120 && late != G.late) {
            G.late = late;
            rt_log("gfx: 3D display: late latching %s", late ? "on" : "off (the runtime's own choice or an older one)");
        }
    }
    if (!G.on_display) return 0;
    tune();
    *out = (GfxLeiaViews){G.views.img, G.views.view};
    return 1;
}

void gfx_leia_idle(void) {
    int s = __atomic_load_n(&G.state, __ATOMIC_ACQUIRE);
    if (s == CLOSED) G.retry = 0, G.failed = 0, G.said[0] = 0, G.breaks = 0;
    if (s != OPENED && s != READY) return;
    if (s == READY) detach();
    else handles_close();
    work(CLOSING);
}

static void barrier(VkCommandBuffer cb, VkImage img, VkImageLayout from, VkImageLayout to, VkPipelineStageFlags2 ss, VkAccessFlags2 sa,
                    VkPipelineStageFlags2 ds, VkAccessFlags2 da, uint32_t fam_from, uint32_t fam_to) {
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2, .srcStageMask = ss, .srcAccessMask = sa,
                               .dstStageMask = ds, .dstAccessMask = da, .oldLayout = from, .newLayout = to,
                               .srcQueueFamilyIndex = fam_from, .dstQueueFamilyIndex = fam_to, .image = img,
                               .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(cb, &d);
}

void gfx_leia_views_done(VkCommandBuffer cb, VkImageLayout last, VkPipelineStageFlags2 stage, VkAccessFlags2 write) {
    if (G.sem)   // to Direct3D
        barrier(cb, G.views.img, last, VK_IMAGE_LAYOUT_GENERAL, stage, write, VK_PIPELINE_STAGE_2_NONE, 0, vk_ctx()->gfx_family,
                VK_QUEUE_FAMILY_EXTERNAL);
    else
        barrier(cb, G.views.img, last, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, stage, write, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT,
                VK_ACCESS_2_SHADER_SAMPLED_READ_BIT, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED);
}

// The weave where it is Vulkan's, and the woven picture into the swapchain's image
static int record_copy(VkCommandBuffer cb, VkImage dst) {
    VkCommandBufferBeginInfo bi = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                                   .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    vkResetCommandBuffer(cb, 0);
    vkBeginCommandBuffer(cb, &bi);
    int ok = 1;
    if (G.sem) {
        barrier(cb, G.woven.img, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_PIPELINE_STAGE_2_TRANSFER_BIT, 0,
                VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_READ_BIT, VK_QUEUE_FAMILY_EXTERNAL, vk_ctx()->gfx_family);
    } else {
        barrier(cb, G.woven.img, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_PIPELINE_STAGE_2_TRANSFER_BIT, 0,
                VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT,
                VK_ACCESS_2_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT, VK_QUEUE_FAMILY_IGNORED,
                VK_QUEUE_FAMILY_IGNORED);
        ok = leia_record(cb);
        barrier(cb, G.woven.img, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT, VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT,
                VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_READ_BIT, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED);
    }
    barrier(cb, dst, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_PIPELINE_STAGE_2_TRANSFER_BIT, 0,
            VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED);
    VkImageCopy r = {.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, .dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
                     .extent = {G.want.w, G.want.h, 1}};
    vkCmdCopyImage(cb, G.woven.img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, dst, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &r);
    if (G.sem)   // back to Direct3D, whose next weave writes all of it
        barrier(cb, G.woven.img, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_GENERAL, VK_PIPELINE_STAGE_2_TRANSFER_BIT, 0,
                VK_PIPELINE_STAGE_2_NONE, 0, vk_ctx()->gfx_family, VK_QUEUE_FAMILY_EXTERNAL);
    barrier(cb, dst, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_PRESENT_SRC_KHR, VK_PIPELINE_STAGE_2_TRANSFER_BIT,
            VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_NONE, 0, VK_QUEUE_FAMILY_IGNORED, VK_QUEUE_FAMILY_IGNORED);
    vkEndCommandBuffer(cb);
    return ok;
}

static VkSemaphoreSubmitInfo sem_at(VkSemaphore s, uint64_t v, VkPipelineStageFlags2 stage) {
    return (VkSemaphoreSubmitInfo){.sType = VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, .semaphore = s, .value = v, .stageMask = stage};
}

// A submission failed, here or in Direct3D: neither waits for the other any more, and the picture is flat until the weaver
// has been made anew. The third time it stays flat.
static VkResult broken(VkResult r, const char *what) {
    rt_log("gfx: 3D display: %s (%d)%s", what, (int)r, ++G.breaks < 3 ? ": the picture is flat until it is started again" : "");
    detach();
    G.retry = G.breaks < 3 ? plat_now_ns() + RETRY_NS : UINT64_MAX;
    if (G.breaks >= 3) refuse(LEIA_FAIL_RUNTIME, "it failed three times");
    work(CLOSING);
    return r;
}

VkResult gfx_leia_submit(const GfxLeiaSubmit *s) {
    VkCommandBuffer copy = G.cb[s->slot % SLOTS];
    int ok = record_copy(copy, s->dst);
    VkCommandBufferSubmitInfo cb[2] = {{.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, .commandBuffer = s->compose},
                                       {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, .commandBuffer = copy}};
    VkSemaphoreSubmitInfo wait[2] = {sem_at(s->acquired, 0, VK_PIPELINE_STAGE_2_TRANSFER_BIT)};
    VkSemaphoreSubmitInfo sig = sem_at(s->done, 0, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT);
    VkSubmitInfo2 last = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO_2, .waitSemaphoreInfoCount = 1, .pWaitSemaphoreInfos = wait,
                          .commandBufferInfoCount = 2, .pCommandBufferInfos = cb, .signalSemaphoreInfoCount = 1,
                          .pSignalSemaphoreInfos = &sig};
    VkResult r = VK_SUCCESS;
    if (G.sem) {
        // the weave of the frame before still reads the views until its `done`
        uint64_t before = G.value, ready = before + 1, done = before + 2;
        VkSemaphoreSubmitInfo w0 = sem_at(G.sem, before, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT);
        VkSemaphoreSubmitInfo s0 = sem_at(G.sem, ready, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT);
        VkSubmitInfo2 first = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO_2, .waitSemaphoreInfoCount = before ? 1 : 0,
                               .pWaitSemaphoreInfos = &w0, .commandBufferInfoCount = 1, .pCommandBufferInfos = cb,
                               .signalSemaphoreInfoCount = 1, .pSignalSemaphoreInfos = &s0};
        vk_queue_lock();
        r = vkQueueSubmit2(s->queue, 1, &first, VK_NULL_HANDLE);
        vk_queue_unlock();
        if (r != VK_SUCCESS) return broken(r, "the eyes' pictures were not submitted");   // `ready` will not come
        G.value = done;
        ok = leia_weave(ready, done);
        if (ok < 0) return broken(VK_ERROR_UNKNOWN, "Direct3D took no weave");   // `done` will not come
        wait[1] = sem_at(G.sem, done, VK_PIPELINE_STAGE_2_TRANSFER_BIT);
        last.waitSemaphoreInfoCount = 2, last.commandBufferInfoCount = 1, last.pCommandBufferInfos = cb + 1;
    }
    vk_queue_lock();
    r = vkQueueSubmit2(s->queue, 1, &last, s->fence);
    if (r == VK_SUCCESS && !G.sem) leia_submitted(s->queue);
    vk_queue_unlock();
    if (r != VK_SUCCESS) return broken(r, "the woven picture was not submitted");
    G.frames++;
    G.fails = ok ? 0 : G.fails + 1;
    if (G.fails == 30) {   // half a second of nothing: started again, or flat if that fails
        rt_log("gfx: 3D display: the runtime weaves no more: starting it again");
        detach();
        G.retry = 0;
        work(CLOSING);
    }
    return r;
}

void gfx_leia_release(void) {
    for (int i = 0; i < 1000; i++) {   // the worker's part ends first
        int s = __atomic_load_n(&G.state, __ATOMIC_ACQUIRE);
        if (s != OPENING && s != CLOSING) break;
        plat_sleep_ns(10000000);
    }
    int s = __atomic_load_n(&G.state, __ATOMIC_ACQUIRE);
    if (s == READY) detach();
    if (s == OPENED) handles_close();
    if (s == READY || s == OPENED) leia_close(), __atomic_store_n(&G.state, CLOSED, __ATOMIC_RELEASE);
    if (G.pool) vkDestroyCommandPool(vk_ctx()->device, G.pool, NULL), G.pool = VK_NULL_HANDLE;
    G.retry = 0;
}

void gfx_leia_quit(void) {
    if (__atomic_load_n(&G.state, __ATOMIC_ACQUIRE) == READY) leia_lens_off();
}

int gfx_leia_state(void) {
    int s = __atomic_load_n(&G.state, __ATOMIC_ACQUIRE), f = __atomic_load_n(&G.failed, __ATOMIC_RELAXED);
    if (s == READY) return G.on_display ? LEIA_WEAVING : LEIA_ELSEWHERE;
    if (f) return f == LEIA_FAIL_RUNTIME ? LEIA_NO_RUNTIME : f == LEIA_FAIL_RESTART ? LEIA_RESTART : LEIA_NO_DISPLAY;
    return s == OPENING || s == OPENED ? LEIA_STARTING : LEIA_IDLE;
}
