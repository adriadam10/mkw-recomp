// Glasses-free 3D displays with the LeiaSR runtime (Acer SpatialLabs, Samsung Odyssey 3D): MKW_STEREO=leiasr. The present
// draws both eyes' pictures side by side into an image of this file's instead of the swapchain's, the runtime weaves them
// into what the display's lens needs, and that goes to the window. Under the present's lock (gfx_present.c).
#pragma once
#include "vk.h"

typedef struct {
    VkImage image;      // 2 x the window's width: the left eye's half, the right eye's half
    VkImageView view;
} GfxLeiaViews;

// Every present in this mode: 1 when a window of w x h with a swapchain of format fmt can be woven, 0 to show a flat
// picture this time (the runtime is still starting, there is none, or the window is not on the 3D display).
int gfx_leia_ready(VkFormat fmt, uint32_t w, uint32_t h, GfxLeiaViews *out);
void gfx_leia_idle(void);   // every present in another mode: the display goes back to 2D
// Submits the present in its parts. compose: draws the eyes' pictures into the views' image, left as `last` says, ended.
// dst: the swapchain's image, to PRESENT_SRC_KHR with the woven picture at 0, 0.
typedef struct {
    VkQueue queue;
    unsigned slot;                // the frame slot, whose fence has signalled
    VkCommandBuffer compose;
    VkImage dst;
    VkSemaphore acquired, done;   // waited on and signalled
    VkFence fence;
} GfxLeiaSubmit;
void gfx_leia_views_done(VkCommandBuffer compose, VkImageLayout last, VkPipelineStageFlags2 stage, VkAccessFlags2 write);   // its last command
VkResult gfx_leia_submit(const GfxLeiaSubmit *s);
void gfx_leia_release(void);   // the device goes away
void gfx_leia_quit(void);      // the process ends: the lens off; any thread
// (how it goes, for the menu: gfx_leia_state, ui/menu/menu.h)
