// A display that keeps the swapchain's images does not slow the game. With each acquire allowed 1 s, a player's RTX
// 4050 laptop (exclusive full screen, 165 Hz) that gave one image back every 500 ms ran the game at 0.08x for minutes
// with the GPU and the CPU idle: the replay waits for the present, and the game for the replay (RL230213, v0.1.27).
// An acquire now waits ACQ_WAIT, six frames at 60; past it the display is late, and until it gives two images within
// that time again the acquires do not wait: a picture with no image is left out and the game goes on.
#include <vulkan/vulkan.h>

#include "gfx_acquire.h"
#include "host.h"

#define ACQ_WAIT 100000000ull       // ns
#define ACQ_EVERY 1000000000ull     // ns, for a capture: every picture is wanted
#define ACQ_REMAKE 3000000000ull    // ns with no image at all: the swapchain went bad

static struct {
    int late, errors, remade;
    unsigned skipped;
    uint64_t last;    // when an image last came
    uint64_t since;   // when the acquires without an image began, 0: the last one had it
    uint64_t began;   // when the display became late
} a;

uint64_t gfx_acquire_wait(int every) { return every ? ACQ_EVERY : a.late ? 0 : ACQ_WAIT; }

int gfx_acquire_done(int r, uint64_t t0, uint64_t t1) {
    static unsigned said;
    if (!a.late && t1 - t0 >= ACQ_WAIT) {
        a.late = 1, a.skipped = 0, a.began = t0;
        if (said < 8)
            rt_log("gfx: the display kept the window's images %.0f ms: pictures are left out until it gives them back, "
                   "the game goes on", (t1 - t0) / 1e6);
    }
    if (r == VK_SUCCESS || r == VK_SUBOPTIMAL_KHR) {
        if (a.late && t1 - t0 < ACQ_WAIT && t1 - a.last < ACQ_WAIT) {
            a.late = 0;
            if (said++ < 8)
                rt_log("gfx: the display gives images back again after %.1f s, %u pictures left out", (t1 - a.began) / 1e9,
                       a.skipped);
        }
        a.last = t1, a.since = 0, a.errors = a.remade = 0;
        return 0;
    }
    a.skipped++;
    if (!a.since) a.since = t0;
    int timeout = r == VK_TIMEOUT || r == VK_NOT_READY;
    if (a.remade || (timeout ? t1 - a.since < ACQ_REMAKE : ++a.errors < 3)) return 0;
    a.remade = 1;   // once, until an image comes
    rt_log("gfx: no swapchain image for %.1f s (%d): making the swapchain again", (t1 - a.since) / 1e9, r);
    return 1;
}
