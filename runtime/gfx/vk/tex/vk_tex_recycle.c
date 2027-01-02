// A new texture takes the image and the memory of a released one made with the same create info, instead of making its
// own (MKW_TEX_RECYCLE, default on; 0: every one is made; ab: on in the B blocks). By pitah81 (#1015), with the entry
// it takes found by its shape and known to be out of the GPU's hands.
//
// The game releases and makes textures all along a cup, each at another address: what a race leaves behind is the shape
// of what the next one loads. In a cup of 1.9.0 (02/01/2027) 28 % of the images made had a released one just like them
// that nothing used any more; in a Grand Prix of 1.8.0 on an RTX 3060, 32 % (#1015), at ~2 ms of vkCreateImage and
// allocation each.
//
// Which ones: only an entry that comes back from its storage (tex_recreatable): a released render target is kept for
// what was drawn in it. Not a sparse one, nor one of the render targets' reserve or past the memory cap (another
// allocator's), and only for a new texture that could not go there either. The oldest first: the game takes the newest
// back. Nothing may still read the image: its new owner's first barrier waits for nothing (init_image).
#include "vk_tex_internal.h"

#include <string.h>

#include "host.h"

#define BUCKETS 256
static Tex *first[BUCKETS], *last[BUCKETS];   // tex_lock: the released entries that can be taken, by shape, oldest first
static uint64_t n_asked, n_taken, n_busy;     // tex_lock

static int mode(void) {
    static int m = -1;
    if (m < 0) m = rt_knob("TEX_RECYCLE", "1");
    return m;
}

// The whole create info: two images equal in it need the same memory. The format list (pNext) follows from the format.
void tex_shape(Tex *e, const VkImageCreateInfo *ci) {
    const uint32_t s[TEX_SHAPE_N] = {ci->format, ci->imageType, ci->extent.width, ci->extent.height, ci->extent.depth,
                                     ci->mipLevels, ci->arrayLayers, ci->samples, ci->usage, ci->flags, ci->pNext != NULL};
    memcpy(e->shape, s, sizeof s);
}

static uint32_t bucket(const Tex *e) {
    uint32_t h = 2166136261u;
    for (int i = 0; i < TEX_SHAPE_N; i++) h = (h ^ e->shape[i]) * 16777619u;
    return (h ^ h >> 16) % BUCKETS;
}

// In and out of the list of released entries (rel_append, rel_unlink).
void tex_recycle_add(Tex *e) {
    if (!e->alloc || e->sparse || e->place == TEX_PLACE_RT || e->place >= TEX_PLACE_PAST || !tex_recreatable(e)) return;
    uint32_t b = bucket(e);
    e->shape_in = 1, e->shape_next = NULL, e->shape_prev = last[b];
    if (last[b]) last[b]->shape_next = e;
    else first[b] = e;
    last[b] = e;
}

void tex_recycle_remove(Tex *e) {
    if (!e->shape_in) return;
    uint32_t b = bucket(e);
    if (e->shape_prev) e->shape_prev->shape_next = e->shape_next;
    else first[b] = e->shape_next;
    if (e->shape_next) e->shape_next->shape_prev = e->shape_prev;
    else last[b] = e->shape_prev;
    e->shape_in = 0, e->shape_next = e->shape_prev = NULL;
}

// The newest value submitted when each of the last submissions began to be recorded (vk_texture_new_submit).
#define EPOCHS 64
static uint64_t issued_at[EPOCHS];
void tex_recycle_epoch(void) { issued_at[submit_epoch % EPOCHS] = vk_sync_issued(); }

// Nothing recorded up to the end of the submission that last looked it up is still on the GPU. One submission more than
// that: an upload batch opened after it was sent, which may copy from the image (tex_same_copy), goes with the next.
int tex_gpu_done(const Tex *e) {
    uint32_t age = submit_epoch - e->seen;
    if (age < 2) return 0;
    uint32_t at = age - 2 < EPOCHS - 2 ? e->seen + 2 : submit_epoch - (EPOCHS - 3);
    return vk_sync_fence_done() >= issued_at[at % EPOCHS];
}

// An image a discrete GPU had no room for is in system memory: a new texture may find room now.
static int in_vram(VkCtx *c, const Tex *r) {
    if (c->props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU) return 1;
    VmaAllocationInfo vi;
    vmaGetAllocationInfo(c->vma, r->alloc, &vi);
    return (c->mem_props.memoryTypes[vi.memoryType].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) != 0;
}

// create_tex, texture lock held: e, whose shape is set, gets a released entry's image (*img) and memory. 0: none.
int tex_recycle_take(VkCtx *c, Tex *e, VkImage *img) {
    if (!RT_KNOB_ON(mode())) return 0;
    n_asked++;
    int busy = 0;
    Tex *r = first[bucket(e)];
    for (; r; r = r->shape_next) {
        if (memcmp(r->shape, e->shape, sizeof r->shape) || !tex_recreatable(r) || !in_vram(c, r)) continue;
        if (tex_gpu_done(r)) break;
        busy = 1;
    }
    if (!r) {
        n_busy += (uint64_t)busy;
        return 0;
    }
    *img = r->pub.image, e->alloc = r->alloc, e->place = r->place, e->yblock = r->yblock;
    tex_entry_gone(r);
    n_taken++;
    if (!(n_taken & (n_taken - 1)) && n_taken >= 256)
        rt_log("vk: %llu of %llu new textures took a released one's image, %llu more found one still in use "
               "(MKW_TEX_RECYCLE)", (unsigned long long)n_taken, (unsigned long long)n_asked, (unsigned long long)n_busy);
    return 1;
}

void tex_recycle_counts(uint64_t *asked, uint64_t *taken, uint64_t *busy) { *asked = n_asked, *taken = n_taken, *busy = n_busy; }
