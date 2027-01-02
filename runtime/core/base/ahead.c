// MKW_GAME_AHEAD (default 0; 1; "ab"): the game a frame ahead of the GPU, as on the console, as one switch. Its parts are
// only right together, so each takes this one's value as its default and one named on its own keeps what it says:
//   MKW_FENCE_LATE     the wait for the frame presented last waits for the one before it (nvn_api_core.c)
//   MKW_EARLY_PART     what the game reads early waits for the part of the submission that writes it (memory_early_sub.c)
//   MKW_MIRROR_STAGE   the mirrors' uploads are copied while recording, before the game rewrites them (vk_mem_mstage.c)
//   MKW_HOIST          the dispatches whose results the game waits for run as soon as their inputs are ready (vk_exec_hoist.c)
//   MKW_EARLY_READ=3   on Windows, where it is off by default: the watches those waits start from (memory_early.c). Never
//                      "ab": the watch is set up once, so it is on in both blocks
// It needs a mirror of the pools in the GPU's memory and no shadow (vk_mem_log.c): with imported memory the GPU reads
// what the game is already writing for the next frame, and the shadow's own copies are not ordered for it. So it can be on
// with a discrete card on Windows and with NVIDIA's driver on Linux. A frame that used a pool without room for its mirror
// is waited for as before (vk_mem_mirror_gap).
// The timestamps the game times the GPU with are kept as it reads them behind the GPU (MKW_STAMPS_LATE, vk_exec_stamps.c).
// Off until measured with that: without it, whole races of two players on a GTX 1050 Ti and an i5-8400 took 38.9 and 39.0
// ms a frame against 27.3 and 26.3 (def2a-d, 02/01/2027): the game's scale jumped, and every size was another set of
// render targets. The A/Bs inside a run (-2.5 ms with one player, -2.1 with two) had the watches on and the wait at each
// submission off in both sides, and did not show it.
// Still off with both causes mended (the scale, and the early reads that took the frame before's shadow ranges,
// memory_early.c wait_for): 24.5 and 28.1 ms with one and two players against 22.8 and 26.9 (v1b, v2b). Each frame the
// game reads a block of depth ranges whose two dispatches are the last of the scene (op ~49 000 of 49 600), so it waits
// for nearly the whole frame of the GPU. All they read is the quarter-size depth, done at ~57 % of the ops.
#include <string.h>

#include "cfg.h"
#include "host.h"

static int fits;   // the memory mode allows it: set once, with the device, before any part is read

void rt_ahead_fits(int yes) {
    fits = yes;
    const char *v = rt_ahead();
    rt_log("run: the game a frame ahead of the GPU: %s (MKW_GAME_AHEAD)",
           !yes ? "off, it needs mirrored pools and no shadow" : !strcmp(v, "0") ? "off" : !strcmp(v, "ab") ? "in the B blocks" : "on");
}

const char *rt_ahead(void) {
    const char *v = cfg_get("MKW_GAME_AHEAD");
    return !fits ? "0" : v && *v ? v : "0";
}
