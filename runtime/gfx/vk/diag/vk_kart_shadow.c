// The soft-shadow picture under the player's kart, followed in every log (#1165: a flat dark square there in some
// sessions of an Intel GPU on ANV, none in others). The game keeps one 128x128 R8 layer per racer in a 64-layer array:
// layers 1-23 are drawn again at each race load, layer 0, the player's, once, some 200 frames after the start. A layer
// at zero is that square. Nothing in a log told whether the draw came out empty or the picture was lost later, so
//   - the pass that draws layer 0 has the layer copied out behind it, with the picture it is drawn from;
//   - the first pass on another layer after CHECK_FRAMES without one (a race load) has layer 0 copied out again;
//   - each such image made or destroyed is a line.
// The copies are 22 KB a load; their mean goes to the log ("kart shadow:" lines, at most LINES).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "host.h"
#include "nvn_api.h"
#include "vk.h"
#include "vk_dump_internal.h"
#include "vk_exec.h"

#define KS_SIZE 128
#define KS_LAYERS 64
#define KS_LEVELS 4
#define CHECK_FRAMES 60
#define LINES 48

typedef struct {
    VkBuffer buf;
    VmaAllocation alloc;
    const uint8_t *map;
    uint32_t w, h, levels;
    char what[96];
} KsRead;

static volatile int32_t n_lines;
static volatile uint64_t last_other;   // the last frame a layer other than 0 was drawn
static const void *volatile drawn_in;  // the image layer 0 was last drawn into

static int line_left(void) { return plat_inc32(&n_lines) <= LINES; }

static int is_kart_shadow(const VkTexImage *t) {
    return t && t->format == VK_FORMAT_R8_UNORM && t->width == KS_SIZE && t->height == KS_SIZE &&
           t->layers == KS_LAYERS && t->levels == KS_LEVELS;
}

// Completion thread: 22 KB of bytes to add up.
static void ks_ready(void *arg) {
    KsRead *r = arg;
    vmaInvalidateAllocation(dvma(), r->alloc, 0, VK_WHOLE_SIZE);
    char means[96];
    size_t n = 0;
    uint32_t zeros = 0;
    const uint8_t *p = r->map;
    for (uint32_t lv = 0; lv < r->levels; lv++) {
        uint32_t texels = (r->w >> lv) * (r->h >> lv);
        uint64_t sum = 0;
        for (uint32_t i = 0; i < texels; i++) sum += p[i], zeros += !lv && !p[i];
        n += (size_t)snprintf(means + n, sizeof means - n, " %.1f", (double)sum / texels);
        p += texels;
    }
    rt_log("kart shadow: %s: mean per level%s of 255, %u of %u texels at zero%s", r->what, means, zeros, r->w * r->h,
           zeros == r->w * r->h ? ": EMPTY" : "");
    vmaDestroyBuffer(dvma(), r->buf, r->alloc);
    free(r);
}

// The first levels of one layer of an R8 image, copied out where the replay is.
static void ks_read(VkExec *ex, const VkTexImage *t, uint32_t levels, const char *what) {
    if (!line_left()) return;
    KsRead *r = calloc(1, sizeof *r);
    if (!r) return;
    VkBufferImageCopy rg[KS_LEVELS];
    VkDeviceSize total = 0;
    for (uint32_t lv = 0; lv < levels; lv++) {
        uint32_t w = t->width >> lv, h = t->height >> lv;
        rg[lv] = (VkBufferImageCopy){.bufferOffset = total, .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, lv, 0, 1},
                                     .imageExtent = {w, h, 1}};
        total += (VkDeviceSize)w * h;
    }
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = total,
                             .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO,
                                  .flags = VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT};
    VmaAllocationInfo info;
    if (vmaCreateBuffer(dvma(), &bi, &ai, &r->buf, &r->alloc, &info) != VK_SUCCESS || !info.pMappedData) {
        free(r);
        return;
    }
    r->map = info.pMappedData, r->w = t->width, r->h = t->height, r->levels = levels;
    snprintf(r->what, sizeof r->what, "%s", what);
    VkMemoryBarrier2 mb = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER_2,
                           .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, .srcAccessMask = VK_ACCESS_2_MEMORY_WRITE_BIT,
                           .dstStageMask = VK_PIPELINE_STAGE_2_COPY_BIT, .dstAccessMask = VK_ACCESS_2_TRANSFER_READ_BIT};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .memoryBarrierCount = 1, .pMemoryBarriers = &mb};
    vkCmdPipelineBarrier2(ex->cb, &di);
    vkCmdCopyImageToBuffer(ex->cb, t->image, VK_IMAGE_LAYOUT_GENERAL, r->buf, levels, rg);
    mb.srcStageMask = VK_PIPELINE_STAGE_2_COPY_BIT, mb.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
    mb.dstStageMask = VK_PIPELINE_STAGE_2_HOST_BIT, mb.dstAccessMask = VK_ACCESS_2_HOST_READ_BIT;
    vkCmdPipelineBarrier2(ex->cb, &di);
    ex->recorded += 3;
    vk_completion_add(ex->fence, ks_ready, r);
}

// The picture the layer is drawn from: the 256x256 R8 texture among the fragment stage's.
static const VkTexImage *ks_source(const VkExec *ex) {
    for (int i = 0; i < 128; i++) {
        view_t v;
        int hv = 0;
        uint64_t h = ex->tex[NVN_SHADER_STAGE_FRAGMENT][i];
        const VkTexImage *t = NULL;   // only what is resolved already: nothing is made or uploaded from here
        if (!h || !vk_texture_by_id_shared(NVN_HANDLE_TEX(h), &v, &hv, &t)) continue;
        if (t && t->image && t->format == VK_FORMAT_R8_UNORM && t->width == 256 && t->height == 256) return t;
    }
    return NULL;
}

// After vkCmdEndRendering of a whole pass; the replay's chunks end passes on several threads.
void vk_kart_shadow_pass(VkExec *ex) {
    const VkExecTarget *c = &ex->color[0];
    if (c->format != VK_FORMAT_R8_UNORM || c->width != KS_SIZE || !c->image || c->level || !is_kart_shadow(c->img)) return;
    uint64_t frame = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1;
    char what[96];
    if (!c->base_layer) {
        __atomic_store_n(&drawn_in, (const void *)c->image, __ATOMIC_RELAXED);
        snprintf(what, sizeof what, "frame %llu: the player's layer drawn", (unsigned long long)frame);
        ks_read(ex, c->img, 1, what);
        const VkTexImage *s = ks_source(ex);
        snprintf(what, sizeof what, "frame %llu: the picture it is drawn from", (unsigned long long)frame);
        if (s) ks_read(ex, s, 1, what);
        else if (line_left()) rt_log("kart shadow: frame %llu: no 256x256 R8 texture bound", (unsigned long long)frame);
        return;
    }
    uint64_t before = __atomic_exchange_n(&last_other, frame, __ATOMIC_RELAXED);
    if (before && frame - before < CHECK_FRAMES) return;
    const void *in = __atomic_load_n(&drawn_in, __ATOMIC_RELAXED);
    snprintf(what, sizeof what, "frame %llu: the player's layer at a load%s", (unsigned long long)frame,
             !in ? " (never drawn)" : in != (const void *)c->image ? " (drawn into ANOTHER image)" : "");
    ks_read(ex, c->img, KS_LEVELS, what);
}

void vk_kart_shadow_image(const VkTexImage *t, int made) {
    if (!is_kart_shadow(t) || !line_left()) return;
    rt_log("kart shadow: frame %llu: its image %s (addr %#llx, image %#llx)",
           (unsigned long long)__atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, made ? "made" : "destroyed",
           (unsigned long long)t->addr, (unsigned long long)(uintptr_t)t->image);
}
