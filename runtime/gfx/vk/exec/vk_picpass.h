// A compute shader over the race's picture (vk_fxaa.c, vk_vrs.c): it samples the picture (binding 0) and writes an image
// of its own (binding 1), which only grows, for the game's dynamic resolution moves the size every few frames. Set up at
// its first use; the caller holds a lock of its own, for the chunk threads of MKW_REPLAY_PAR.
#pragma once
#include "vk.h"
#include "vk_exec.h"

typedef struct {
    // what it is, set by its owner
    const char *name;        // of its log line
    const uint32_t *spv;
    size_t spv_size;
    uint32_t push_size;      // bytes of push constants; 0: none
    VkFormat format;         // of its image, whose usage is storage and usage
    VkImageUsageFlags usage;
    // what vk_picpass.c made of it
    int tried;
    VkDescriptorSetLayout dsl;
    VkPipelineLayout layout;
    VkPipeline pipe;
    VkSampler samp;          // linear, clamped to the edge
    PFN_vkCmdPushDescriptorSetKHR push;
    VkImage img;             // in GENERAL
    VmaAllocation mem;
    VkImageView view;
    uint32_t w, h;
} VkPicPass;

int vk_picpass_init(VkPicPass *p);   // 0: it cannot run (logged once)
// Its image, at least w x h; *fresh is set when it is a new one, that holds nothing yet. 0: none could be made.
int vk_picpass_image(VkPicPass *p, VkExec *ex, uint32_t w, uint32_t h, int *fresh);
// Dispatches gx x gy groups over the picture of view (in GENERAL), outside of any pass. No barrier; ex->dirty says to
// bind again.
void vk_picpass_run(VkPicPass *p, VkExec *ex, VkImageView view, const void *push, uint32_t gx, uint32_t gy);
