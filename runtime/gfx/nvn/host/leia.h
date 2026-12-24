// The LeiaSR runtime's side of the woven output (gfx_leia.h): one back end per system, leia_win.c with the Direct3D 11
// weaver and leia_linux.c with the Vulkan one. gfx_leia.c is its only caller and never calls two of these at once.
#pragma once
#include <stdint.h>
#include <vulkan/vulkan_core.h>

typedef struct {
    uintptr_t window;   // where the woven picture is shown, 1:1: an HWND, an X11 window's id, else 0
    uint32_t w, h;      // its size in pixels
    VkFormat format;    // both images': B8G8R8A8_UNORM or R8G8B8A8_UNORM
    // the Vulkan device, and the adapter's id with which Direct3D finds the same GPU
    VkPhysicalDevice phys;
    VkDevice device;
    VkQueue queue;
    uint32_t family;
    uint8_t luid[8];
    int has_luid;
} LeiaOpen;

// Windows: NT handles, the caller's to close. Linux: all NULL (the images are Vulkan's own, the weave a part of the frame).
typedef struct {
    void *views;   // a texture of 2w x h: the left eye's picture, then the right one's
    void *woven;   // a texture of w x h
    void *fence;   // a Direct3D fence, which Vulkan has as a timeline semaphore
} LeiaShared;

// no usable runtime installed; no service or no display; (gfx_leia.c) Vulkan's side of it is missing until a restart
enum { LEIA_FAIL_RUNTIME = 1, LEIA_FAIL_DISPLAY, LEIA_FAIL_RESTART };

// Loads the runtime, makes its context and the weaver, and turns the display's lens on: a second or more, on a thread of
// its own. 0, or why not (LEIA_FAIL_*) with the reason for the log in err.
int leia_open(const LeiaOpen *o, LeiaShared *s, char *err, int n);
// The two images as Vulkan has them, before the first weave. 0: they cannot be used.
int leia_attach(VkImageView views, VkImageView woven);
int leia_on_display(void);   // the window is where the runtime can weave (asked now and then: it looks at the screens)
// Windows: queues the weave of what is in the views' texture once the fence has reached `ready`, which a submission Vulkan
// has accepted must signal: Direct3D's queue stops there until it does. The fence becomes `done` when the woven texture is
// complete. 0: the runtime failed (the fence becomes `done` all the same). -1: Direct3D did not take the wait or the
// signal, so nothing may wait for `done`.
int leia_weave(uint64_t ready, uint64_t done);
// Linux: the same into cb, from the views in SHADER_READ_ONLY_OPTIMAL to the woven image in COLOR_ATTACHMENT_OPTIMAL;
// then, once cb is submitted, its queue (the runtime writes the newest eye positions into the waiting weave).
int leia_record(VkCommandBuffer cb);
void leia_submitted(VkQueue q);
int leia_late_latching(void);   // whether that is on: the runtime turns it off by itself with too many frames in flight
// How crosstalk is reduced. act: 0 the runtime's own setting, 1 off, 2 static, 3 dynamic. contrast 0: its own, else 0..1:
// below 1 black is raised a little, which leaves the correction something to take the leaked light from.
void leia_tune(int act, float contrast);
void leia_own_tuning(int *act, float *contrast);   // the runtime's (0 off, 1 static, 2 dynamic; -1 unknown)
int leia_runtime_name(char *out, int n);           // where it is and its version, once loaded; 0: none
void leia_lens_off(void);                          // the display back to 2D at the game's end; any thread
void leia_close(void);
