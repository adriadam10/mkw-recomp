// Stereoscopic 3D: the two eyes' pictures. Both are drawn into the texture the game presents, one after the other
// (vk_stereo.c); each is copied out as soon as it is complete, into a layer of an image of its own that the present puts
// on the display (gfx_present.c): layers, so scaling one eye's picture never samples the other's. One per presented texture (the
// game swaps two or three): it is written and shown in the same turns as that texture, so the present that reads it
// always comes before the frame that writes it again.
#include "vk_stereo.h"

#include <stdlib.h>
#include <string.h>

#include "host.h"

enum { PICS = 6 };
static struct Pic {
    VkImage canvas, img;
    VmaAllocation alloc;
    VkFormat fmt;
    uint32_t w, h;
    int eyes, fresh;   // the layers written this frame (1 left, 2 right); fresh: no layout yet
    uint64_t used;
} pic[PICS];
static uint64_t tick;
static struct { int32_t x, y; uint32_t w, h; } show;   // the part of the texture the last present showed

void vk_st_crop(const int crop[4], uint32_t w, uint32_t h) {
    if (crop && crop[2] > 0 && crop[3] > 0)
        show.x = crop[0], show.y = crop[1], show.w = (uint32_t)crop[2], show.h = (uint32_t)crop[3];
    else show.x = show.y = 0, show.w = w, show.h = h;
}

static void drop(struct Pic *p) {
    if (p->img) vk_defer_image(p->img, p->alloc);
    memset(p, 0, sizeof *p);
}

void vk_st_pics_drop(void) {   // (the presents before this submission have taken theirs: vk_present_drain)
    for (int i = 0; i < PICS; i++) drop(&pic[i]);
}

static struct Pic *find(VkImage canvas) {
    for (int i = 0; i < PICS; i++)
        if (canvas && pic[i].canvas == canvas) return &pic[i];
    return NULL;
}

// Another texture's pictures in the same shape, when there is no memory for new ones: the presents before this submission have
// taken theirs (vk_present_drain). NULL: there are none
static struct Pic *borrow(const VkTexImage *t, uint32_t w, uint32_t h) {
    struct Pic *p = NULL;
    for (int i = 0; i < PICS; i++)
        if (pic[i].img && pic[i].w == w && pic[i].h == h && pic[i].fmt == t->format && (!p || pic[i].used < p->used)) p = &pic[i];
    if (p) p->canvas = t->image, p->eyes = 0;
    return p;
}

static struct Pic *make(const VkTexImage *t, uint32_t w, uint32_t h) {
    struct Pic *p = find(t->image);
    if (p && p->w == w && p->h == h && p->fmt == t->format) return p;
    for (int i = 0; !p && i < PICS; i++)
        if (!pic[i].canvas) p = &pic[i];
    for (int i = 0; !p && i < PICS; i++)   // the oldest one's texture is gone
        if (!p || pic[i].used < p->used) p = &pic[i];
    drop(p);
    VkCtx *c = vk_ctx();
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = t->format,
                            .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = 2, .samples = VK_SAMPLE_COUNT_1_BIT,
                            .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                                     VK_IMAGE_USAGE_SAMPLED_BIT};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    VkResult r = vmaCreateImage(c->vma, &ci, &ai, &p->img, &p->alloc, NULL);
    if (r != VK_SUCCESS) {
        memset(p, 0, sizeof *p);
        if ((p = borrow(t, w, h))) return p;
        static int told;
        if (!told++) rt_log("vk_stereo: no image of %ux%u for the eyes' pictures (%d): 3D is not shown", w, h, (int)r);
        return NULL;
    }
    p->canvas = t->image, p->fmt = t->format, p->w = w, p->h = h, p->fresh = 1;
    return p;
}

void vk_st_pic_copy(VkExec *ex, const tex_t *canvas, int right) {
    const VkTexImage *t = vk_texture_get(canvas);
    if (!t || !(t->aspect & VK_IMAGE_ASPECT_COLOR_BIT)) return;
    int32_t x = show.w ? show.x : 0, y = show.w ? show.y : 0;
    uint32_t w = show.w ? show.w : t->width, h = show.w ? show.h : t->height;
    if (x < 0 || y < 0 || (uint32_t)x + w > t->width || (uint32_t)y + h > t->height) x = y = 0, w = t->width, h = t->height;
    struct Pic *p = make(t, w, h);
    if (!p) return;
    vk_exec_pass_end(ex);
    vk_exec_barrier(ex);
    if (p->fresh) {
        VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                                   .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                                   .dstStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT, .dstAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT,
                                   .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                                   .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                                   .image = p->img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 2}};
        VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b};
        vkCmdPipelineBarrier2(ex->cb, &d);
        p->fresh = 0;
    }
    VkImageCopy r = {.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1}, .srcOffset = {x, y, 0},
                     .dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, right ? 1u : 0u, 1}, .extent = {w, h, 1}};
    vkCmdCopyImage(ex->cb, t->image, VK_IMAGE_LAYOUT_GENERAL, p->img, VK_IMAGE_LAYOUT_GENERAL, 1, &r);
    ex->recorded++;
    vk_exec_barrier(ex);
    p->eyes = right ? p->eyes | 2 : 1;
    p->used = ++tick;
}

void vk_st_pic_gone(const tex_t *canvas) {
    const VkTexImage *t = canvas ? vk_texture_get(canvas) : NULL;
    struct Pic *p = t ? find(t->image) : NULL;
    if (p) p->eyes = 0;
}

int vk_st_picture(VkImage canvas, VkStPicture *out) {
    struct Pic *p = vk_st_mode() ? find(canvas) : NULL;
    if (!p || p->eyes != 3) return 0;
    *out = (VkStPicture){p->img, p->fmt, p->w, p->h};
    return 1;
}

int vk_st_save_png(const tex_t *canvas, const char *path) {
    const VkTexImage *t = vk_texture_get(canvas);
    VkStPicture s;
    if (!t || !vk_st_picture(t->image, &s)) return 0;
    if (s.format != VK_FORMAT_R8G8B8A8_SRGB && s.format != VK_FORMAT_R8G8B8A8_UNORM) return 0;
    VkDeviceSize n = 8ull * s.w * s.h;
    VkBuffer buf;
    VmaAllocation alloc;
    VkCommandBuffer cb = vk_upload_begin();
    uint8_t *px = vk_staging(n, &buf, &alloc);
    VkBufferImageCopy r[2];
    for (uint32_t e = 0; e < 2; e++)   // side by side
        r[e] = (VkBufferImageCopy){.bufferOffset = 4ull * s.w * e, .bufferRowLength = 2 * s.w,
                                   .imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, e, 1}, .imageExtent = {s.w, s.h, 1}};
    vkCmdCopyImageToBuffer(cb, s.image, VK_IMAGE_LAYOUT_GENERAL, buf, 2, r);
    vk_upload_end();
    vk_upload_flush(1);
    vmaInvalidateAllocation(vk_ctx()->vma, alloc, 0, VK_WHOLE_SIZE);
    uint8_t *o = malloc(n);
    if (!o) rt_fatal("vk_stereo: out of memory for the image");
    memcpy(o, px, n);
    for (VkDeviceSize i = 3; i < n; i += 4) o[i] = 255;
    rt_write_png(path, o, 2 * s.w, s.h);
    free(o);
    vmaDestroyBuffer(vk_ctx()->vma, buf, alloc);
    return 1;
}

void vk_st_shutdown(void) {
    for (int i = 0; i < PICS; i++)
        if (pic[i].img) vmaDestroyImage(vk_ctx()->vma, pic[i].img, pic[i].alloc);
    memset(pic, 0, sizeof pic);
    vk_st_hud_shutdown();
    vk_st_measure_shutdown();
}
