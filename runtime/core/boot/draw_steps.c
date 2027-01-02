// MKW_DRAW_STEPS=<mask, hex> (measurement; unset: the game's own choice): which steps of the 3D layer are recorded
// beside the others, and, with MKW_TRACE=perf, what each step takes.
//
// A race's command lists are recorded by the engine's layers (agl::lyr::Renderer), a layer a job. The 3D layer's job is
// 7.9 ms of processor of the 12.6 the game's frame waits for, with four of the six drawing threads idle beside it
// (1.9.0, 660M, 02/01/2027: tools/run/gamejobs.py). The engine can record a layer in two jobs: for each of its steps it
// asks the layer whether that one goes to the second (a virtual method); each job's lists carry the layer and the step
// as their key and are submitted in that order. The game only says yes to step 2, the shadow maps. Whole steps are not
// worth moving: step 4, the scene, is 3.85 of the 4.3 ms of the others together (dst1, 1.0.0, 02/01/2027). Here the answer comes
// from a host function in the method's vtable slots, as in lod_distance.c: a bit of the mask for each step.
#include <stdlib.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "version.h"

enum { STEPS = 11, COMPUTE_STEP = 1, LAYER_FLAGS = 0x901, LAYER_SPLITS = 2 };   // the layer's byte with the bit that lets a step go apart

static uint64_t orig, mask;
static int given;

static struct { uint64_t ns, n; } took[2][STEPS];   // [in the second job][step]
static _Thread_local struct { uint64_t layer, at; uint32_t step; int apart; } open_step;

// The engine asks before it records a step and once more at its start: from one question to the next on a thread is the
// step asked about last. Going back to an earlier step or another layer, a new job began, and the time between is none's.
// The step of the compute queue is a third job's, asked about once a frame on its thread: not timed.
static void time_step(uint64_t layer, uint32_t step, int apart) {
    if (step == COMPUTE_STEP) return;
    uint64_t now = plat_now_ns();
    if (open_step.layer == layer && step >= open_step.step && open_step.step < STEPS) {
        __atomic_fetch_add(&took[open_step.apart][open_step.step].ns, now - open_step.at, __ATOMIC_RELAXED);
        if (step != open_step.step) __atomic_fetch_add(&took[open_step.apart][open_step.step].n, 1, __ATOMIC_RELAXED);
    }
    open_step.layer = layer, open_step.step = step, open_step.at = now, open_step.apart = apart;
    static uint64_t jobs;
    if (step || (__atomic_add_fetch(&jobs, 1, __ATOMIC_RELAXED) % 1200)) return;
    char line[512];
    int k = 0;
    for (int a = 0; a < 2; a++)
        for (int s = 0; s < STEPS; s++) {
            uint64_t ns = __atomic_exchange_n(&took[a][s].ns, 0, __ATOMIC_RELAXED);
            uint64_t n = __atomic_exchange_n(&took[a][s].n, 0, __ATOMIC_RELAXED);
            if (n && ns > 20000 * n && k < (int)sizeof line - 40)
                k += snprintf(line + k, sizeof line - (size_t)k, " %d%s %.2f", s, a ? " (apart)" : "", (double)ns / 1e6 / (double)n);
        }
    if (k) rt_log("draw steps: ms of each step of the 3D layer:%s", line);
}

static void host_step_apart(Cpu *c) {   // x0: the layer, x1: the step; 1: in the second job
    uint64_t layer = c->x[0];
    uint32_t step = (uint32_t)c->x[1];
    rt_call(c, orig, 2, layer, step);
    if (given && step < STEPS && (LD8(layer + LAYER_FLAGS) & LAYER_SPLITS)) c->x[0] = mask >> step & 1;
    if (rt_trace & RT_TRACE_PERF) time_step(layer, step, (int)(c->x[0] & 1));
}

void draw_steps_init(void) {
    const RtVersion *v = rt_version();
    const char *m = cfg_get("MKW_DRAW_STEPS");
    given = m && *m;
    if (given) mask = strtoull(m, NULL, 16);
    if (!given && !(rt_trace & RT_TRACE_PERF)) return;
    uint64_t at = 0;
    for (int i = 0; i < 2; i++) {
        uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->step_apart_slots[i]);
        if (!slot || *slot != rt_main_addr(v->step_apart_fn)) {
            rt_log("draw steps: not in game version %s (MKW_DRAW_STEPS)", v->display);
            return;
        }
        if (!at) at = hostfn_register("<draw step apart>", host_step_apart);
        orig = *slot;
        *slot = at;
    }
    if (given) rt_log("draw steps: steps %#llx of the 3D layer recorded beside the others (MKW_DRAW_STEPS)", (unsigned long long)mask);
}
