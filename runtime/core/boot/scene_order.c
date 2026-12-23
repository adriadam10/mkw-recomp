// The race's haze flickered: a faint white flash over the sky and the far course for a frame or a few, up to one frame
// in five while driving (22/12/2026, 1.9.0, in the released builds too).
//
// The game records a frame's command lists on one thread per core, all started together. One list fills the main view's
// scene block (camera, fog, wind: 0x2960 bytes) soon after it starts and sets the view's bit in a mask of the blocks
// ready this frame. Another draws the map of the haze's density about a millisecond into its own work, and the binding
// code takes the block only when the bit is set: otherwise it binds a block of zeros. Nothing in the game waits, the
// console's threads are simply that punctual. Here a woken thread now and then starts 1 to 6 ms late, the map is drawn
// without the wind and the camera, and the haze made from it is denser for that frame.
//
// So the draw waits for the bit. Its virtual method's vtable slot points at a host function, as race_scene.c does (no
// cost on any other call, and the game code library stays as it is), which waits and calls the game's own. Both lists
// have to end before the frame is submitted, so waiting for a list that started late does not make the frame longer.
#include "host.h"
#include "version.h"
#include "platform/platform.h"

#define SCENE_ORDER_HOST 0xc90   // patch page offset of host_haze_map
// A wait that long: the frame has no such block. Measured with two copies of the game running: that happens once at some
// changes of scene, never in a race, whose waits took 3 ms on average and 19 ms at most.
#define WAIT_MAX_NS 20000000ull
#define WAIT_MAX_RACE_NS 100000000ull
#define YIELD_NS 200000ull       // the first part of a wait only yields; the rest sleeps
#define DRAW_STAGE 1             // x2 of the method: the pass that draws (the others return at once)
#define MAIN_VIEW 1u             // view 0, whose block the map is drawn with (two players: no flash seen, waiting or not)

static uint64_t orig;            // the game's own method
static int mode;                 // MKW_SCENE_ORDER (rt_knob): 0 leaves the race as it is, ab measures what the waits cost
static int gave_up;              // the last wait ended without the bit: no more waits until the bit is seen in time
static uint64_t waits, timeouts, longest_ns;

// The object that holds the scene blocks, 0 before the game made it
static uint64_t scene_blocks(void) {
    uint64_t p = LD64(rt_main_addr(rt_version()->scene_blocks));
    return p ? LD64(p) : 0;
}

static int ready(uint64_t o) {
    const uint32_t *w = (const uint32_t *)(uintptr_t)(o + rt_version()->scene_ready);
    return (__atomic_load_n(w, __ATOMIC_ACQUIRE) & MAIN_VIEW) != 0;
}

static void scene_order_wait(void) {
    uint64_t o = scene_blocks();
    if (!o) return;
    if (ready(o)) {
        __atomic_store_n(&gave_up, 0, __ATOMIC_RELAXED);
        return;
    }
    // scene_ready_last: the last frame's mask. Without the bit there the scene has no block to wait for (a menu).
    if (!(LD32(o + rt_version()->scene_ready_last) & MAIN_VIEW) || __atomic_load_n(&gave_up, __ATOMIC_RELAXED)) return;
    int away = kern_core_away();   // the late list may need this very core
    uint64_t t0 = plat_now_ns(), dt = 0, most = race_scene_on() ? WAIT_MAX_RACE_NS : WAIT_MAX_NS;
    int ok;
    while (!(ok = ready(o)) && (dt = plat_now_ns() - t0) < most) {
        if (dt < YIELD_NS) plat_yield();
        else plat_sleep_ns(100000);
    }
    kern_core_back(&away);
    dt = plat_now_ns() - t0;
    uint64_t n = __atomic_add_fetch(&waits, 1, __ATOMIC_RELAXED);
    if (!ok) __atomic_store_n(&gave_up, 1, __ATOMIC_RELAXED), __atomic_fetch_add(&timeouts, 1, __ATOMIC_RELAXED);
    if (dt > longest_ns) longest_ns = dt;
    if (n == 1 || !(n % 1000))
        rt_log("scene order: the haze map waited for the main view's scene block %llu times, longest %.1f ms, %llu "
               "without it", (unsigned long long)n, longest_ns / 1e6, (unsigned long long)timeouts);
}

static void host_haze_map(Cpu *c) {
    if ((uint32_t)c->x[2] == DRAW_STAGE && RT_KNOB_ON(mode)) scene_order_wait();
    rt_call(c, orig, 8, c->x[0], c->x[1], c->x[2], c->x[3], c->x[4], c->x[5], c->x[6], c->x[7]);
}

void scene_order_host(uint64_t patch_page) { rt_register_host(patch_page + SCENE_ORDER_HOST, host_haze_map); }

// With main relocated, before the game runs
void scene_order_init(uint64_t patch_page) {
    const RtVersion *v = rt_version();
    if (!(mode = rt_knob("SCENE_ORDER", "1"))) {
        rt_log("scene order: off (MKW_SCENE_ORDER=0): the race's haze may flicker");
        return;
    }
    if (!v->haze_map_slot || !v->scene_blocks) {
        rt_log("scene order: not known for game version %s: the race's haze may flicker", v->display);
        return;
    }
    uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->haze_map_slot);
    if (*slot != rt_main_addr(v->haze_map_fn)) {
        rt_log("scene order: main+%#llx holds another function: the race's haze may flicker", (unsigned long long)v->haze_map_slot);
        return;
    }
    orig = *slot;
    *slot = patch_page + SCENE_ORDER_HOST;
}
