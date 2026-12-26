// The picture in a VR headset through OpenXR (MKW_VR, runtime/vr/README.md). Off, or with no headset at the start,
// every function here is a check of one variable and the game plays in its window as always.
#pragma once
#include <stdint.h>
#include <vulkan/vulkan.h>

#ifdef __cplusplus
extern "C" {
#endif

// ---- while Vulkan starts (vk_device.c), in this order. OpenXR names the extensions and the GPU its headset is on.
// Reads MKW_VR and looks for the runtime and its headset, once: 1 when the game shall use it. boot.c calls it before the
// threads that ask it or vr_lines start
int vr_open(void);
int vr_lines(void);   // the lines the game draws for the headset (MKW_VR_RESOLUTION=headset); 0: the Resolution setting's
void vr_instance_exts(const char **ext, uint32_t *n, uint32_t max);
VkPhysicalDevice vr_gpu(VkInstance inst);   // VK_NULL_HANDLE: no headset, or its runtime does not say
void vr_device_exts(VkPhysicalDevice pd, const char **ext, uint32_t *n, uint32_t max);
void vr_start(void);   // the device is there: the session and its thread
void vr_stop(void);    // before the device goes away

// The menu's VR page: not in a release until a player with a headset has confirmed the mode, unless MKW_VR is on
int vr_page_shown(void);

int vr_on(void);   // a headset was found at the start and has not been lost

// ---- the immersive view (MKW_VR=immersive): in a race the head turns the game's camera, and each eye gets its own picture
int vr_immersive_asked(void);   // MKW_VR says so: known before Vulkan starts, when the game's code is patched
int vr_immersive(void);         // and the headset is there
// Game thread: the race camera's view {eye, at, up} of the frame being simulated, as the head has it now; 0: the
// game's stays (no head seen yet). again: the frame's second view, which gets the same head
int vr_head_view(int again, float pk[9]);
// The tangent of half the height of that view, which covers both eyes'; 0 while the game has other cameras: its own angle
float vr_head_half_h(void);
// The renderer: a scene is drawn into canvas, which will be presented, from eye along look (unit length), half_h the tangent of
// half its height; frame: the number its present should get, for the log. Finds the head
// it was given for and keeps it for vr_picture_of: half the distance between the eyes in the world's units; 0: not a view of
// vr_head_view's
float vr_head_drawn(VkImage canvas, uint64_t frame, const float eye[3], const float look[3], float half_h);

// ---- a frame of the game (gfx_present.c, under its lock)
// canvas: what is presented next. 1: vr_head_drawn knew its view, shown around the player (layers 2, each eye's own)
int vr_picture_of(VkImage canvas);
typedef struct {
    VkImage image;          // the headset's: a layer per eye, or one for both
    uint32_t w, h, layers;
} VrPicture;
// The headset's next image, for a picture of w x h texels per eye shown in the shape aspect (width by height), of the
// window's format. 0: none now (no session running, its images all in use), and this frame is not shown there.
int vr_picture_begin(VkFormat window, uint32_t w, uint32_t h, uint32_t layers, float aspect, VrPicture *out);
// The race's HUD, on a panel before the player while the picture around them is one without it: called before vr_picture_begin,
// for a picture whose colours are multiplied by its alpha. 0: none now, and the panel keeps what it shows
int vr_hud_begin(uint32_t w, uint32_t h, float aspect, VrPicture *out);
void vr_hud_end(void);
// The copy into it is submitted (under vr_picture_begin's return of 1, always called)
void vr_picture_end(void);

#ifdef __cplusplus
}
#endif
