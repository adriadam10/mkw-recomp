// The log's `cpu:` line, once a minute: how busy the machine is, how much of it is this game, how much other programs,
// the core clock, and the game's busiest threads. A frame rate that falls with the minutes while the replay and the
// GPU stay as fast (#1324: 60 to 26 fps, a video frame's decode from 0.25 to 3.25 ms) has three causes the other lines
// cannot tell apart: another program taking the processors, threads of ours piling up, or a CPU that lowers its clock.
// And the `memory:` line: a run that ended out of memory said how much it held only then, so nobody could tell one that
// grows from one that started too big for the PC (#1548).
// Its own thread, asleep between samples: nothing here runs on a thread of the frame.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "host.h"
#include "platform/platform.h"

#define EVERY_MS 60000
#define MAX_THREADS 512
#define MAX_NAMES 64
#define SHOWN 6

typedef struct { char name[32]; int64_t ns; int threads; } Group;

static int64_t before(const PlatThreadCpu *old, int nold, const PlatThreadCpu *t) {
    for (int i = 0; i < nold; i++)   // an id is reused once its thread ends: the same thread only with the same name
        if (old[i].id == t->id && !strcmp(old[i].name, t->name) && old[i].cpu_ns <= t->cpu_ns) return old[i].cpu_ns;
    return 0;
}

static int by_time(const void *a, const void *b) {
    int64_t x = ((const Group *)a)->ns, y = ((const Group *)b)->ns;
    return (x < y) - (x > y);
}

// The busiest threads since the last sample, those of one name together, in percent of one processor.
static void busiest(char *out, size_t cap, const PlatThreadCpu *old, int nold, const PlatThreadCpu *now, int nnow,
                    uint64_t ns) {
    Group g[MAX_NAMES];
    int n = 0;
    size_t at = 0;
    out[0] = 0;
    for (int i = 0; i < nnow; i++) {
        const char *name = now[i].name[0] ? now[i].name : "unnamed";
        int k = 0;
        while (k < n && strcmp(g[k].name, name)) k++;
        if (k == n) {
            if (n == MAX_NAMES) continue;
            memset(&g[n], 0, sizeof g[n]);
            snprintf(g[n++].name, sizeof g->name, "%s", name);
        }
        g[k].ns += now[i].cpu_ns - before(old, nold, &now[i]);
        g[k].threads++;
    }
    qsort(g, (size_t)n, sizeof *g, by_time);
    for (int k = 0; k < n && k < SHOWN; k++) {
        double pct = ns ? 100.0 * (double)g[k].ns / (double)ns : 0;
        if (pct < 1) break;
        int w = snprintf(out + at, cap - at, "%s%s %.0f%%", at ? ", " : "", g[k].name, pct);
        if (w > 0 && at + (size_t)w < cap && g[k].threads > 1) {
            at += (size_t)w;
            w = snprintf(out + at, cap - at, " (%d threads)", g[k].threads);
        }
        if (w < 0 || at + (size_t)w >= cap) break;
        at += (size_t)w;
    }
}

// The clock of the core this thread is on, in GHz: a chain of multiplications, 3 cycles each on every x86-64 CPU of
// the last decade. The best of 40 ms of short rounds: a core coming out of idle, or a thread taken off it, reads low.
// 5 ms were too few for a governor that looks every 10 ms or more: a Xeon read its lowest clock, 1.20 GHz, for two whole
// races while /proc/cpuinfo had its busy cores at 2.89 (#1244, 01/01/2027).
static double core_ghz(void) {
    enum { MULS = 20000 };
    uint64_t start = plat_now_ns(), best = ~0ull, x = 3;
    for (uint64_t t0 = start; t0 - start < 40000000;) {
        for (int i = 0; i < MULS; i++) {
            x *= x;
            __asm__ volatile("" : "+r"(x));
        }
        uint64_t t1 = plat_now_ns();
        if (t1 > t0 && t1 - t0 < best) best = t1 - t0;
        t0 = t1;
    }
    return best == ~0ull ? 0 : 3.0 * MULS / (double)best;
}

uint64_t (*gpu_memory_bytes)(void);

static void memory_line(void) {
    uint64_t res, prv, com, com_lim, gpu = gpu_memory_bytes ? gpu_memory_bytes() : 0;
    float used, total, proc;
    plat_process_memory(&res, &prv);
    plat_mem_info(&used, &total, &proc);
    plat_commit_info(&com, &com_lim);
    rt_log("memory: this game %.0f MiB resident, %.0f MiB private, %.0f MiB allocated for the GPU; system %.0f of %.0f MiB in "
           "use, commit %llu of %llu MiB", (double)res / 1048576, (double)prv / 1048576, (double)gpu / 1048576, used, total,
           (unsigned long long)com, (unsigned long long)com_lim);
}

static void cpuload_main(void *arg) {
    (void)arg;
    plat_thread_background();
    PlatThreadCpu *old = calloc(MAX_THREADS, sizeof *old), *now = calloc(MAX_THREADS, sizeof *now);
    PlatLoad *l = plat_load_open_cpu();
    if (!old || !now || !l) {
        rt_log("cpu: no memory for the load samples");
        free(old), free(now), plat_load_close(l);
        return;
    }
    float all, game, temp;
    plat_cpu_load(l, &all, &game, &temp);
    int nold = plat_threads_cpu(old, MAX_THREADS);
    uint64_t t0 = plat_now_ns();
    for (;;) {
        plat_sleep_ms(EVERY_MS);
        plat_cpu_load(l, &all, &game, &temp);
        int n = plat_threads_cpu(now, MAX_THREADS);
        uint64_t t1 = plat_now_ns();
        char top[400];
        busiest(top, sizeof top, old, nold, now, n, t1 - t0);
        float others = all > game ? all - game : 0;
        if (all >= 0)
            rt_log("cpu: %.0f s: the machine %.0f%% busy: this game %.0f%%, other programs %.0f%% (of %u processors); core "
                   "clock %.2f GHz; %d threads, the busiest in %% of one processor: %s", (double)(t1 - t0) / 1e9, all,
                   game, others, plat_cpu_count(), core_ghz(), n, top);
        memory_line();
        PlatThreadCpu *swap = old;
        old = now, now = swap, nold = n, t0 = t1;
    }
}

void cpuload_start(void) {
    if (!plat_thread_spawn(cpuload_main, NULL, "cpu load", 0)) rt_log("cpu: no thread for the load line");
}
