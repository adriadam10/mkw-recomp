// MKW_VRS=off|quality|performance (vk_vrs.c, at start): variable rate shading of the race by its own picture. Flat parts
// of the frame before are shaded one pixel in two or four; edges, geometry and the HUD keep every pixel.
#pragma once

#include "vk_exec.h"

// The mask of the next frame from img, this frame's tonemapped race (w x h, in GENERAL). Called by a draw whose pass is
// open: it is open again after.
void vk_vrs_mask(VkExec *ex, VkImageView view, uint32_t w, uint32_t h);
// next, or *a chained before it when the pass about to begin is the race's and the frame before left a mask.
const void *vk_vrs_attach(const VkExec *ex, VkRenderingFragmentShadingRateAttachmentInfoKHR *a, const void *next);
void vk_vrs_present(void);   // the frame ends: its mask is the next one's
