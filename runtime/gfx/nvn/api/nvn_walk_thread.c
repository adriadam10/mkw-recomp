// MKW_SUBMIT_WALK_THREAD (default 0, on the thread that submits, until an A/B says what it gives; 1; "ab"): what is left of a submit once it is
// queued, the walk over its ops and the watch of the pages its GPU work writes (MKW_EARLY_READ, MKW_EARLY_SUBMASK), on a
// thread of its own.
// Why: nothing in it goes to the replay, but the game's render thread did it before it could present, and the next frame
// starts from that present: on a GTX 1050 Ti and an i5-8400 that thread's submits were 3.2 of the 27.3 ms of a race frame
// with the game a frame ahead (flatcr1, 02/01/2027).
// What the watch is for is a read the game makes once the submission's sync says it may: nvnSyncWait and nvnQueueFinish
// wait for the walk first, and so does the next submit, which fills the same lists. A read before that is one the console's
// GPU would not have answered yet either.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "platform/platform.h"

static PlatMutex m = PLAT_MUTEX_INIT;
static PlatCond cv = PLAT_COND_INIT;
static int busy;   // a submit's walk is posted or running
static struct { NvnWalkFn fn; uint64_t *h, fence; int n, cap; } job;   // the poster's until busy, then the thread's

static void walk_main(void *u) {
    (void)u;
    for (;;) {
        plat_mutex_lock(&m);
        while (!busy) plat_cond_wait(&cv, &m);
        plat_mutex_unlock(&m);
        job.fn(job.h, job.n, job.fence);
        plat_mutex_lock(&m);
        __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
        plat_cond_broadcast(&cv);
        plat_mutex_unlock(&m);
    }
}

void nvn_walk_join(uint64_t fence) {
    if (!__atomic_load_n(&busy, __ATOMIC_ACQUIRE) || __atomic_load_n(&job.fence, __ATOMIC_RELAXED) > fence) return;
    plat_mutex_lock(&m);
    while (busy) plat_cond_wait(&cv, &m);
    plat_mutex_unlock(&m);
}

// Under the front end's submit lock, the walk before joined.
void nvn_walk_post(NvnWalkFn fn, const uint64_t *handles, int n, uint64_t fence) {
    static int on = -1, started;
    if (on < 0) on = rt_knob("SUBMIT_WALK_THREAD", "0");
    if (RT_KNOB_ON(on) && !started) started = plat_thread_spawn(walk_main, NULL, "nvn submit walk", 0) ? 1 : -1;
    if (!RT_KNOB_ON(on) || started < 0) return fn(handles, n, fence);
    if (n > job.cap && !(job.h = realloc(job.h, sizeof *job.h * (size_t)(job.cap = n))))
        rt_fatal("nvn: out of memory (the walk of a submit of %d handles)", n);
    if (n) memcpy(job.h, handles, sizeof *job.h * (size_t)n);
    job.fn = fn, job.n = n, __atomic_store_n(&job.fence, fence, __ATOMIC_RELAXED);
    plat_mutex_lock(&m);
    __atomic_store_n(&busy, 1, __ATOMIC_RELEASE);
    plat_cond_broadcast(&cv);
    plat_mutex_unlock(&m);
}
