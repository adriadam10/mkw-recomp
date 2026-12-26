// The race's HUD apart from its scene, for a VR headset (MKW_VR=immersive): the scene goes around the player, as wide as the eyes
// see, and what the game puts at the edges of its picture (the timer, the map, the items) would lie outside what an eye sees.
// So the headset shows it on a panel of its own (vr/vr_session.c).
// - The game ends a race's frame in three steps: its last full-screen pass leaves the finished scene in a texture, the HUD is
//   blended over it (33 draws in a Grand Prix), and one draw scales and encodes that into the window's picture.
// - Between the first two, each eye's scene is copied into a layer of an image of ours. The HUD then goes over the left eye's
//   scene as always, which is what the window shows; the right eye's goes into an empty image with an alpha instead.
// - The HUD's colours come out multiplied by their alpha: the game's own blending over black, with the alpha's factors changed to
//   gather how much each draw covers (vk_st_hud_blend).
#include "vk_stereo.h"

#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_exec_internal.h"
#include "vr/vr.h"

enum { RUNS = 16, SETS = 6 };
typedef struct { VkImage img; VmaAllocation alloc; VkFormat fmt; uint32_t w, h, layers; int fresh; } Own;
static struct Set {
    VkImage canvas;     // the presented texture these belong to, as vk_stereo_pic.c's
    Own scene, hud;     // a layer for each eye; one
    int have;           // 1 the left scene, 2 the right one and the HUD
    uint64_t frame;     // H.frame of what it holds
} set[SETS];
// The two eyes are recorded by different threads, in any order: the set's images are made under it by whoever comes first
static PlatMutex set_lock = PLAT_MUTEX_INIT;
static struct {
    struct { const void *at; const tex_t *tex; } run[RUNS];   // the submission's last single colour targets
    unsigned n;
    const void *at;     // the OP_SET_RT the HUD begins at; NULL: not told apart in this frame
    const tex_t *tex, *canvas;
    uint64_t frame;     // submissions with a scene so far
} H;

static int wanted(void) {
    static int on = -1;   // MKW_STEREO_HUD=1 (tests, with MKW_STEREO): apart without a headset, so a replay shows it
    if (on < 0) on = cfg_get("MKW_STEREO_HUD") ? atoi(cfg_get("MKW_STEREO_HUD")) != 0 : 0;
    return on || vr_immersive();
}

// ---- the plan: where the HUD begins

void vk_st_hud_plan_begin(void) { H.n = 0, H.at = NULL, H.tex = H.canvas = NULL; }

void vk_st_hud_plan_rt(const p_set_rt *r) {
    if (r->n != 1 || !r->color[0]) return;
    H.run[H.n % RUNS].at = r, H.run[H.n % RUNS].tex = r->color[0], H.n++;
}

void vk_st_hud_plan_end(const tex_t *canvas) {
    H.frame++;
    if (!canvas || !wanted()) return;
    unsigned lo = H.n > RUNS ? H.n - RUNS : 0, i = H.n;
    while (i > lo && H.run[(i - 1) % RUNS].tex == canvas) i--;
    if (i == H.n || i == lo) return;
    const tex_t *t = H.run[(i - 1) % RUNS].tex;   // what the last draw reads
    unsigned seen = 0;
    for (unsigned k = lo; k < i && !H.at; k++)
        if (H.run[k % RUNS].tex == t && seen++) H.at = H.run[k % RUNS].at;   // the second time it is drawn into
    H.tex = t, H.canvas = canvas;
    static int said;
    if (said != (H.at ? 1 : 2)) {
        said = H.at ? 1 : 2;
        rt_log("vk_stereo: the HUD %s", H.at ? "goes on a panel of its own" : "cannot be told from the scene: it stays in it");
    }
}

// ---- the images

static void own_drop(Own *o) {
    if (o->img) vk_defer_image(o->img, o->alloc);
    memset(o, 0, sizeof *o);
}

void vk_st_hud_drop(void) {
    for (int i = 0; i < SETS; i++) own_drop(&set[i].scene), own_drop(&set[i].hud), memset(&set[i], 0, sizeof set[i]);
}

void vk_st_hud_shutdown(void) {
    for (int i = 0; i < SETS; i++) {
        if (set[i].scene.img) vmaDestroyImage(vk_ctx()->vma, set[i].scene.img, set[i].scene.alloc);
        if (set[i].hud.img) vmaDestroyImage(vk_ctx()->vma, set[i].hud.img, set[i].hud.alloc);
    }
    memset(set, 0, sizeof set);
}

static int own_make(Own *o, VkFormat fmt, uint32_t w, uint32_t h, uint32_t layers) {
    if (o->img && o->fmt == fmt && o->w == w && o->h == h) return 1;
    own_drop(o);
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .imageType = VK_IMAGE_TYPE_2D, .format = fmt,
                            .extent = {w, h, 1}, .mipLevels = 1, .arrayLayers = layers, .samples = VK_SAMPLE_COUNT_1_BIT,
                            .usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
                                     (layers == 1 ? VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT : 0)};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    VkResult r = vmaCreateImage(vk_ctx()->vma, &ci, &ai, &o->img, &o->alloc, NULL);
    if (r != VK_SUCCESS) {
        static int told;
        if (!told++) rt_log("vk_stereo: no image of %ux%u for the HUD's panel (%d): it stays in the scene", w, h, (int)r);
        memset(o, 0, sizeof *o);
        return 0;
    }
    o->fmt = fmt, o->w = w, o->h = h, o->layers = layers, o->fresh = 1;
    return 1;
}

static struct Set *set_find(VkImage canvas) {
    for (int i = 0; i < SETS; i++) if (set[i].canvas == canvas) return &set[i];
    return NULL;
}

static struct Set *set_make(VkImage canvas) {   // under set_lock: the canvas's, for this frame
    struct Set *s = set_find(canvas);
    if (!s) {
        for (int i = 0; i < SETS; i++) if (!s || set[i].frame < s->frame) s = &set[i];   // a free one, or the oldest
        own_drop(&s->scene), own_drop(&s->hud);
        *s = (struct Set){.canvas = canvas};
    }
    if (s->frame != H.frame) s->frame = H.frame, s->have = 0;
    return s;
}

// The set for the HUD drawn into t, with the image of the HUD made; NULL: t cannot be copied, or there is no memory
static struct Set *set_for(const VkExecTarget *t, int scene) {
    const VkTexImage *cv = vk_texture_get(H.canvas);
    if (!cv || !t->image || t->level || t->base_layer || t->is3d || t->blocks || t->samples > 1) return NULL;
    plat_mutex_lock(&set_lock);
    struct Set *s = set_make(cv->image);
    if (!own_make(&s->hud, VK_FORMAT_R16G16B16A16_SFLOAT, t->width, t->height, 1)) s = NULL;
    else if (scene) own_make(&s->scene, t->format, t->width, t->height, 2);
    plat_mutex_unlock(&set_lock);
    return s;
}

static void ready(VkExec *ex, Own *o) {   // GENERAL, at its first use
    if (!o->fresh) return;
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                               .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
                               .dstStageMask = VK_PIPELINE_STAGE_2_TRANSFER_BIT, .dstAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT,
                               .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                               .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .image = o->img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, o->layers}};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(ex->cb, &d);
    o->fresh = 0;
}

// ---- the replay

void vk_st_hud_walk(VkExec *w, const void *a) {
    if (w->eye && a == H.at && H.at) w->hud = 1;
}

int vk_st_hud_begins(VkExec *ex, const p_set_rt *r) {
    if (!ex->eye || !H.at || (const void *)r != H.at) return 0;
    if (ex->pend_clr_mask) vk_exec_flush_clears(ex);
    vk_exec_pass_end(ex);
    ex->rt = *r, ex->rt_resolved = 0, ex->hud = 0;
    resolve_rt(ex);
    const VkExecTarget t = ex->color[0];
    struct Set *s = set_for(&t, 1);
    int right = ex->eye == 2;
    if (!s) return 1;   // (without it the HUD goes on in the scene)
    vk_exec_barrier(ex);
    // Each image's first use on the GPU, whatever the order of recording: the left eye's commands run before the right one's
    ready(ex, right ? &s->hud : &s->scene);
    if (s->scene.img) {
        VkImageCopy c = {.srcSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
                         .dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, right ? 1u : 0u, 1}, .extent = {t.width, t.height, 1}};
        vkCmdCopyImage(ex->cb, t.image, VK_IMAGE_LAYOUT_GENERAL, s->scene.img, VK_IMAGE_LAYOUT_GENERAL, 1, &c);
    }
    if (right) {
        const VkClearColorValue none = {{0, 0, 0, 0}};
        const VkImageSubresourceRange all = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        vkCmdClearColorImage(ex->cb, s->hud.img, VK_IMAGE_LAYOUT_GENERAL, &none, 1, &all);
    }
    ex->recorded += 2;
    vk_exec_barrier(ex);
    plat_mutex_lock(&set_lock);
    if (s->scene.img) s->have |= right ? 2 : 1;
    plat_mutex_unlock(&set_lock);
    ex->hud = 1, ex->rt_resolved = 0;
    return 1;
}

int vk_st_hud_apart(const VkExec *ex) {
    return ex->hud && ex->eye == 2 && ex->rt.n == 1 && ex->rt.color[0] == H.tex;
}

void vk_st_hud_target(const VkExec *ex, VkExecTarget *t) {
    // (a chunk of the HUD may be recorded before the one it begins in: the image is made here then)
    const struct Set *s = vk_st_hud_apart(ex) ? set_for(t, 0) : NULL;
    if (!s) return;
    t->image = s->hud.img, t->img = NULL;   // (view_of makes the view)
    t->format = VK_FORMAT_R16G16B16A16_SFLOAT, t->nvn_format = NVN_FORMAT_RGBA16F;
}

// What a draw leaves of what is under it, dst_rgb, says what it covers: over (1 - alpha) covers its alpha, a glow (one) nothing,
// a draw that replaces all of its alpha. Others (one that darkens by its colour) change no alpha.
void vk_st_hud_blend(blend_st *b) {
    b->eq_a = NVN_BLEND_EQUATION_ADD;
    int over = b->dst_rgb == NVN_BLEND_FUNC_ONE_MINUS_SRC_ALPHA, all = b->dst_rgb == NVN_BLEND_FUNC_ZERO;
    b->src_a = over || all ? NVN_BLEND_FUNC_ONE : NVN_BLEND_FUNC_ZERO;
    b->dst_a = over ? NVN_BLEND_FUNC_ONE_MINUS_SRC_ALPHA : all ? NVN_BLEND_FUNC_ZERO : NVN_BLEND_FUNC_ONE;
}

int vk_st_hud_pictures(VkImage canvas, VkStPicture *scene, VkStPicture *hud) {
    const struct Set *s = wanted() && canvas ? set_find(canvas) : NULL;
    if (!s || s->have != 3 || s->frame != H.frame) return 0;   // (an older frame's: this one's HUD was not told apart)
    *scene = (VkStPicture){s->scene.img, s->scene.fmt, s->scene.w, s->scene.h};
    *hud = (VkStPicture){s->hud.img, s->hud.fmt, s->hud.w, s->hud.h};
    return 1;
}
