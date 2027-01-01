// A texture made from the bytes an image in the cache was already made from is copied from that image on the GPU
// (MKW_TEX_SAME, default on; 0: converted again, as before).
//
// The game loads the same textures again and again, each time at another address: a stretch of the course left behind
// and met again, the pieces two stretches share. Over two races of 1.9.0 (31/12/2026) 2,877 million ASTC texels were
// converted while driving with 4 GB of VRAM and 3,552 million with 12, and for 48 and 44 % of them an image with the
// same content was still in the cache, in use or released. Each was deswizzled, staged, decoded and encoded once more,
// in bursts of tens of millions of texels a frame.
//
// So an image is filed under the hash of the storage it was made from, which vk_tex_keep.c takes anyway (for nothing
// where the texture's creation looked for alpha), with its descriptor but for the address. An upload that finds one
// there copies its levels and layers. Each texture keeps an image of its own: what is released, evicted, written by the
// GPU or loaded over is still a matter of one entry. Only the newest image of a content is remembered: finding every
// one would have copied 0.6 % of those texels more with 4 GB, 0.1 % with 12.
//
// ASTC only: another format goes up as it is, for about what its hash would cost.
#include "vk_tex_internal.h"

#include "host.h"

nvn_hmap by_same = {.klen = sizeof(TexKey)};   // under tex_lock
uint64_t same_n, same_texels;                  // tex_lock; the perf line's (vk_tex_slots.c)

static int same_mode(void) {
    static int mode = -1;
    if (mode < 0) mode = vk_astc_mode() == VK_ASTC_CHECK ? 0 : rt_knob("TEX_SAME", "1");   // check compares every one
    return mode;
}

// Where an image of e's descriptor made from storage with that hash is filed. The swizzle is the view's.
static TexKey same_key(const Tex *e, uint64_t hash) {
    TexKey k = e->key;
    k.addr = hash;
    k.d.swizzle_r = k.d.swizzle_g = k.d.swizzle_b = k.d.swizzle_a = 0;
    return k;
}

// After an upload, texture lock held: e's image holds what the storage of that hash (keep_all, 0: not known) gives. One
// made ahead and not uploaded yet (MKW_TEX_PREFETCH=create) has the hash of its creation and nothing in its image.
void tex_same_note(Tex *e) {
    uint64_t hash = same_mode() && e->f.astc_bw && !e->sparse && e->uploaded ? e->keep_all : 0;
    if (hash == e->same_hash) return;
    tex_same_forget(e);
    if (!hash) return;
    TexKey k = same_key(e, hash);
    nvn_hm_put(&by_same, &k, e);
    e->same_hash = hash;
}

// Its image goes, or is about to hold something else.
void tex_same_forget(Tex *e) {
    if (!e->same_hash) return;
    TexKey k = same_key(e, e->same_hash);
    if (nvn_hm_get(&by_same, &k) == e) nvn_hm_del(&by_same, &k);
    e->same_hash = 0;
}

// In an upload, once tex_keep_note has the storage's hash: 1 when e's image is copied from another one. Not from one
// the GPU wrote, one that is no longer what its storage gave (its hash was dropped, vk_tex_keep.c), or one whose texels
// a cache read still has to bring (vk_texpre.c). Nor on the texture queue (vk_upq.c): only what it made itself is shared
// with it, and the source may be the graphics queue's alone. A source it did make is waited for here.
int tex_same_copy(Tex *e) {
    int mode = same_mode(), n = (int)e->pub.levels;
    VkImageCopy rg[16];   // 16384 texels a side make 15 levels
    if (!RT_KNOB_ON(mode) || !e->keep_all || !e->f.astc_bw || e->sparse || n > 16 || vk_upq_here()) return 0;
    TexKey k = same_key(e, e->keep_all);
    vk_upload_flush_over(64ull << 20);   // as every upload
    lock();                              // the prefetch thread uploads without it
    const Tex *a = nvn_hm_get(&by_same, &k);
    int ok = a && a != e && a->keep_all == e->keep_all && tex_recreatable(a) && !a->wr_fence && !a->texpre_ticket &&
             a->pub.format == e->pub.format && a->pub.drop == e->pub.drop;
    if (ok) {
        for (int lv = 0; lv < n; lv++) {
            VkImageSubresourceLayers s = {e->pub.aspect, (uint32_t)lv, 0, e->pub.layers};
            rg[lv] = (VkImageCopy){.srcSubresource = s, .dstSubresource = s,
                                   .extent = {mip(e->pub.width, lv), mip(e->pub.height, lv), mip(e->pub.depth, lv)}};
            same_texels += (uint64_t)rg[lv].extent.width * rg[lv].extent.height * rg[lv].extent.depth * e->pub.layers;
        }
        tex_after_queue(a);
        VkCommandBuffer cb = vk_upload_begin();
        barrier(cb, ALL_RW, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT | VK_ACCESS_2_TRANSFER_WRITE_BIT);
        vkCmdCopyImage(cb, a->pub.image, VK_IMAGE_LAYOUT_GENERAL, e->pub.image, VK_IMAGE_LAYOUT_GENERAL, (uint32_t)n, rg);
        barrier(cb, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, ALL_RW);
        vk_upload_end();   // a destroyed meanwhile waits for this batch (vk_mem_upload.c defer)
        same_n++;
    }
    unlock();
    return ok;
}
