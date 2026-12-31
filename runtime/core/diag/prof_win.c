// Sampling profiler (MKW_PROFILE=<path>) and per-frame timing (MKW_TRACE=perf). tools/analisis/windows/prof_win.py reads
// the profile.
// A host thread wakes every 1 ms and, for every other thread, suspends it, reads Rip and resumes it. The sampler never
// allocates or takes a lock between SuspendThread and ResumeThread and never runs guest code. The profile is text:
//   mkw-prof 1 / base <hex> / period_us / samples N / window <us> <ticks> <frames> (what was sampled) /
//   thread <tid> <samples> <in-exe samples> <role> <processor time, us> <name> (those that ended too) /
//   module <base> <size> <path> /
//   rip <hex> <count> <role> <tid> <job> (role: 1 main, 2 render, 3 replay, 4 the replay's chunk threads, 5 the other
//   guest threads, 6 the other vk threads, 7 MKW_PROFILE_HANDLE's guest thread, 0 any other; job: with MKW_GAME_JOBS the
//   job of the engine's the thread was in, tools/run/gamejobs.py, else 0) /
//   stack <count> <rip> <caller> ...
//   (MKW_PROFILE_RENDER or MKW_PROFILE_CHAINS only, the top PROF_STACKS call chains). Roles 4-6 come from the thread's
//   name (plat_thread_new_ex's SetThreadDescription): the chunk threads record most of a race frame's submission
//   (vk_exec_par.c) and were counted with every idle thread as "other", so the recording's own cost could not be read.
// MKW_PROFILE_CPU=1: only the threads that run at that moment are sampled (running_now), so the counts are processor
// time, not wall time, and a thread's line has the exact time it ran in the window. A thread that had run since its
// previous sample used to be sampled wherever it was: one that works 60 us and sleeps again weighed as much as a whole
// period of another and was found in its wait, 72 % of a race's samples (4 processors, 30/12/2026). The sampler runs on
// a processor too: with all of them busy the thread it took it from is not counted at that tick.
// With MKW_PROFILE_RENDER (the render thread) or MKW_PROFILE_CHAINS=1 (every thread, chains of all threads summed: for
// short frame ranges, as each sample copies a stack) the sampler also copies up to STK_COPY bytes of the suspended
// thread's stack and, after
// ResumeThread, unwinds the copy with the .pdata tables (RtlVirtualUnwind), so it takes no lock while the thread is
// suspended. The unwind stops at the first frame outside the copy; deeper callers are cut.
// MKW_PROFILE_AT=<frame> writes the profile at that present and stops sampling, for a run that does not end by
// itself (--seconds counts the world clock, which stands still at the title).
// MKW_PROFILE_SLOW=<ms> keeps every thread's chains of the last half second in a ring (a thread outside the exe, mostly
// waiting, copies 8 KiB of stack, one in it STK_COPY; a thread that ran no cycle since its previous sample is not
// suspended and repeats its previous chain; a sample that took over 2 ms to stop its thread, which happens while the
// thread is in a long kernel call, is written as `tstall <tid> <ms into the window> <ms stopping> <rip>...` with the
// chain where the thread stopped) and, after a present at least <ms> after the previous one, writes
// that interval's samples (plus the 20 ms before) to <MKW_PROFILE>.f<frame>: the profile format, one `stack 1` line per
// sample, and `tstack <tid> <ms into the window> <rip>...` lines that keep the thread and the time. At most 64 dumps.
#include <windows.h>
#include <intrin.h>
#include <psapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "flight.h"
#include "gfx.h"
#include "host.h"
#include "perfmon.h"
#include "platform/win32_int.h"
#include "prof.h"

#define render_tid prof_render_tid
#define main_tid prof_main_tid
#define replay_tid prof_replay_tid

#define PROF_BITS 18
#define PROF_SLOTS (1u << PROF_BITS)   // Rip hash table, open addressing; a full table drops new Rips
#define PROF_THREADS 512
#define STK_SLOTS (1u << 15)      // call-chain hash table, open addressing; a full table drops new chains
#define PROF_STACKS 6000
#define STK_COPY (64u << 10)      // stack bytes copied per sample
#define STK_SLACK (64u << 10)     // zeros after the copy: a frame reaching past it reads zeros, and a zero Rip ends the chain

typedef struct { uint64_t rip, n; uint32_t tid, role, job; } RipCount;   // one per Rip, thread and job
#define PROF_DEPTH 24             // frames kept per call chain, the sampled Rip first
// cycles: the thread's cycle count at its previous sample (MKW_PROFILE_SLOW, with depth and last, its chain then) or at
// the previous tick (MKW_PROFILE_CPU, with ran, the cycles it ran since the first tick, once seen)
// role: 4-6 by the thread's name (header), else 0; main, render and replay are told by their ids at each sample
typedef struct {
    DWORD tid;
    HANDLE h;
    uint64_t n, in_exe, cycles, ran;
    uint32_t depth;
    uint8_t role, seen;
    char name[32];
    uint64_t last[PROF_DEPTH];
} ThreadSlot;

static RipCount table[PROF_SLOTS];
typedef struct { uint64_t hash, n; uint32_t depth; uint64_t rip[PROF_DEPTH]; } StackCount;
static StackCount stacks[STK_SLOTS];
static uint64_t stacks_dropped;
static uint8_t stk_buf[STK_COPY + STK_SLACK] __attribute__((aligned(16)));   // the slack is never written
static ThreadSlot threads[PROF_THREADS], ended[PROF_THREADS];   // at the last list; those that were gone at one
static int n_threads, n_ended;
static uint64_t total, dropped;
static const char *out_path;
static HANDLE sampler;
static volatile LONG stop, written;
static uintptr_t exe_lo, exe_hi;
static int only_render;             // MKW_PROFILE_RENDER=1: sample the render thread only
static int only_main;               // MKW_PROFILE_MAIN=1: sample the guest main thread only
static int only_replay;             // MKW_PROFILE_REPLAY=1: sample the replay thread only (MKW_REPLAY_ASYNC)
static int only_roles;              // MKW_PROFILE_ROLES=1: main, render and replay only. With MKW_PROFILE_SLOW the ring then
                                    // holds ~11 s of those three instead of ~0.2 s of ~140 threads (wslow1, 06/11/2026)
static int chains;                  // call chains are kept: MKW_PROFILE_RENDER or MKW_PROFILE_CHAINS
static int cpu_only;                // MKW_PROFILE_CPU=1: only the threads that run at that moment
static uint32_t prof_handle;        // MKW_PROFILE_HANDLE=<guest handle, hex>: that guest thread is role 7 (one thread
                                    // of the ~96 guest ones: crit_path.py names the one on the frame's critical path)
static volatile uint64_t cur_frame; // last presented frame
// The sampled ticks, and the first and the last of them; a window that ends before the profile is written is closed by the
// tick past it, so its time and its frames go from one present to another
static struct { uint64_t ticks, ns[2], tsc[2], frame[2]; int closed; } win;
static uint64_t frame_lo, frame_hi; // MKW_PROFILE_FRAMES=<lo>-<hi>: sample only while presents lo..hi-1 are pending
static int64_t world_lo, world_hi;  // MKW_PROFILE_FRAMES=w<lo>-<hi>: only while the world clock is in [lo, hi) s (us)

#define SLOW_RING (1u << 15)        // MKW_PROFILE_SLOW: about 0.5 s of samples of every thread
#define SLOW_DUMPS 64
typedef struct { uint64_t t; DWORD tid; uint32_t depth; uint64_t rip[PROF_DEPTH]; } Sample;
static Sample ring[SLOW_RING];
static uint64_t ring_n;
#define STALL_RING 1024
static Sample stalls[STALL_RING];   // t: when the stop began; rip[PROF_DEPTH - 1] holds the stop's ns
static uint64_t stall_n;
static uint64_t slow_ns;            // MKW_PROFILE_SLOW in ns, 0 off
static uint64_t write_at;           // MKW_PROFILE_AT, 0 off
static volatile LONG64 dump_lo, dump_hi, dump_frame;   // the render thread asks for a window, the sampler writes it

static void count_rip(uint64_t rip, uint32_t tid, uint32_t role, uint32_t job) {
    const uint64_t mul = 0x9E3779B97F4A7C15ull;
    uint32_t i = (uint32_t)((((uint64_t)tid << 32 | job) * mul ^ rip) * mul >> (64 - PROF_BITS));
    for (uint32_t k = 0; k < 64; k++, i = (i + 1) & (PROF_SLOTS - 1)) {
        RipCount *r = &table[i];
        if (!r->n) *r = (RipCount){.rip = rip, .tid = tid, .role = role, .job = job};
        else if (r->rip != rip || r->tid != tid || r->job != job) continue;
        r->n++;
        return;
    }
    dropped++;
}

// MKW_PROFILE_CPU: whether t runs at this moment. Its cycle count moved since the previous tick, and moves again between
// two reads in a row: it stands still for a thread that sleeps, or is ready and has no processor (4 threads that never
// stop on 4 processors, one of them taken by the sampler: each counted in 3 of 4 ticks; 94 asleep beside them: never).
static int running_now(ThreadSlot *t) {
    ULONG64 a, b;
    if (!QueryThreadCycleTime(t->h, &a)) return 0;
    uint64_t ran = a - t->cycles;
    t->cycles = a;
    if (t->seen) t->ran += ran;
    t->seen = 1;
    return ran && QueryThreadCycleTime(t->h, &b) && b != a;
}

static int win_open(void) { return win.ticks && !win.closed; }

// 1: a tick to sample at; -1: the one that closes the window; 0: outside it
static int window_tick(uint64_t now, uint64_t tsc) {
    uint64_t frame = cur_frame;
    int64_t w = world_hi ? frame_step_world_us() : 0;   // -1 before the world clock starts
    int in = (!frame_hi || (frame >= frame_lo && frame < frame_hi)) && (!world_hi || (w >= world_lo && w < world_hi));
    if (!in && !win_open()) return 0;
    int at = win.ticks != 0;
    win.ns[at] = now, win.tsc[at] = tsc, win.frame[at] = frame;
    win.ticks += (uint64_t)in, win.closed = !in;
    return in ? 1 : -1;
}

static void count_stack(const uint64_t *rip, uint32_t depth) {
    uint64_t h = 0xcbf29ce484222325ull;
    for (uint32_t d = 0; d < depth; d++) h = (h ^ rip[d]) * 0x100000001b3ull;
    h |= 1;   // 0 marks a free slot
    uint32_t i = (uint32_t)(h >> 49);
    for (uint32_t k = 0; k < 64; k++, i = (i + 1) & (STK_SLOTS - 1)) {
        StackCount *s = &stacks[i];
        if (!s->hash) {
            s->hash = h, s->depth = depth;
            memcpy(s->rip, rip, depth * sizeof *rip);
        } else if (s->hash != h || s->depth != depth || memcmp(s->rip, rip, depth * sizeof *rip)) {
            continue;
        }
        s->n++;
        return;
    }
    stacks_dropped++;
}

// Whether rip is in a loaded module, which then stays loaded for good. The sampled thread runs again while its copy is
// unwound, so a DLL freed meanwhile (the drivers probed at boot) took its unwind tables away under RtlVirtualUnwind: an
// access violation in ntdll at boot (wload1, 25/12/2026).
static struct { uintptr_t lo, hi; } pins[512];
static int n_pins;
static int pin_module(uint64_t rip) {
    for (int i = 0; i < n_pins; i++)
        if (rip >= pins[i].lo && rip < pins[i].hi) return 1;
    HMODULE m;
    MODULEINFO mi;
    if (n_pins == (int)(sizeof pins / sizeof *pins) ||
        !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN, (LPCWSTR)(uintptr_t)rip, &m) ||
        !GetModuleInformation(GetCurrentProcess(), m, &mi, sizeof mi))
        return 0;
    pins[n_pins].lo = (uintptr_t)mi.lpBaseOfDll;
    pins[n_pins++].hi = (uintptr_t)mi.lpBaseOfDll + mi.SizeOfImage;
    return 1;
}

// Unwinds the stack copied to stk_buf from real address lo (n bytes). Registers that point into the copied range are
// moved into the copy, so frame-pointer frames read the copy too. Returns the number of frames.
static uint32_t unwind_copy(CONTEXT *c, uintptr_t lo, size_t n, uint64_t *rip) {
    uintptr_t buf = (uintptr_t)stk_buf, end = buf + n;
    // Rax..R15 in CONTEXT order: a frame register (UNWIND_INFO byte 3, low nibble) indexes this table
    DWORD64 *regs[] = {&c->Rax, &c->Rcx, &c->Rdx, &c->Rbx, &c->Rsp, &c->Rbp, &c->Rsi, &c->Rdi,
                       &c->R8,  &c->R9,  &c->R10, &c->R11, &c->R12, &c->R13, &c->R14, &c->R15};
    c->Rsp = buf;
    uint32_t d = 0;
    while (d < PROF_DEPTH && c->Rip && c->Rsp >= buf && c->Rsp + 8 <= end) {
        // Saved registers popped from the copy still hold addresses of the real stack: move them into the copy, so a
        // frame-pointer function unwinds inside it. A frame register left outside the copy ends the chain: unwinding
        // through it read whatever it pointed at (an access violation in ntdll, 06/11/2026, MKW_PROFILE_SLOW).
        for (unsigned i = 0; i < sizeof regs / sizeof *regs; i++)
            if (*regs[i] >= lo && *regs[i] < lo + n) *regs[i] = *regs[i] - lo + buf;
        rip[d++] = c->Rip;
        if (!pin_module(c->Rip)) break;   // its tables may go away while they are read
        DWORD64 base;
        PRUNTIME_FUNCTION f = RtlLookupFunctionEntry(c->Rip, &base, NULL);
        if (f) {
            unsigned fr = *(const uint8_t *)(base + f->UnwindData + 3) & 15;
            if (fr && (*regs[fr] < buf || *regs[fr] >= end)) break;
            void *hd;
            DWORD64 est;
            RtlVirtualUnwind(UNW_FLAG_NHANDLER, base, c->Rip, f, c, &hd, &est, NULL);
        } else {   // a leaf function: the return address is on top
            c->Rip = *(DWORD64 *)c->Rsp;
            c->Rsp += 8;
        }
    }
    return d;
}

// A thread's name, and the role it gives it (header): "vk chunks" 4, a guest thread ("guest", "guest main") 5, another
// "vk " thread 6, anything else (unnamed, the driver's, SDL's) 0. A thread without a name is asked again at the next list.
static void read_name(ThreadSlot *t) {
    PWSTR d = NULL;
    if (FAILED(GetThreadDescription(t->h, &d)) || !d) return;
    t->role = !wcscmp(d, L"vk chunks") ? 4 : !wcsncmp(d, L"guest", 5) ? 5 : !wcsncmp(d, L"vk ", 3) ? 6 : 0;
    snprintf(t->name, sizeof t->name, "%ls", d);
    LocalFree(d);
}

// A thread that is not there any more: its samples stay in the table, so its line and the rest of its time are kept. In a
// race's window 37 threads ended, with 3 % of the samples, and the report shared out their time among nobody
static void thread_ended(ThreadSlot *t) {
    if (cpu_only && win_open()) running_now(t);
    CloseHandle(t->h);
    if ((t->n || t->ran) && n_ended < PROF_THREADS) ended[n_ended++] = *t;
}

// Re-lists the process's threads: keeps the handle of a thread seen before, opens new ones, closes the gone ones.
static void refresh_threads(DWORD self) {
    static ThreadSlot next[PROF_THREADS];
    int n = 0;
    for (HANDLE th = NULL; (th = win32_next_thread(th, THREAD_QUERY_LIMITED_INFORMATION));) {
        DWORD tid = GetThreadId(th);
        if (tid == self || n == PROF_THREADS) continue;
        ThreadSlot *old = NULL;
        for (int i = 0; i < n_threads; i++)
            if (threads[i].tid == tid) old = &threads[i];
        if (old) {
            next[n++] = *old;
            old->h = NULL;
        } else {
            HANDLE h = OpenThread(THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, tid);
            if (!h) continue;
            next[n++] = (ThreadSlot){.tid = tid, .h = h, .seen = win_open()};   // born in the window: all it ran
        }
        if (!next[n - 1].name[0]) read_name(&next[n - 1]);
    }
    for (int i = 0; i < n_threads; i++)
        if (threads[i].h) thread_ended(&threads[i]);
    memcpy(threads, next, sizeof(ThreadSlot) * n);
    n_threads = n;
    uint32_t ht = prof_handle ? kern_thread_tid(prof_handle) : 0;
    for (int i = 0; ht && i < n_threads; i++)
        if (threads[i].tid == ht) threads[i].role = 7;
}

static void write_modules(FILE *f) {
    HMODULE mods[1024];
    DWORD need = 0;
    if (!EnumProcessModules(GetCurrentProcess(), mods, sizeof mods, &need)) return;
    for (DWORD i = 0; i < need / sizeof(HMODULE) && i < 1024; i++) {
        MODULEINFO mi;
        char path[MAX_PATH];
        if (GetModuleInformation(GetCurrentProcess(), mods[i], &mi, sizeof mi) && GetModuleFileNameA(mods[i], path, sizeof path))
            fprintf(f, "module %llx %lx %s\n", (unsigned long long)(uintptr_t)mi.lpBaseOfDll, mi.SizeOfImage, path);
    }
}

// The sampler, between ticks: the samples of the window the render thread asked for.
static void slow_dump(void) {
    uint64_t lo = (uint64_t)dump_lo, hi = (uint64_t)dump_hi, frame = (uint64_t)dump_frame;
    static int dumps;
    char path[1100];
    snprintf(path, sizeof path, "%s.f%llu", out_path, (unsigned long long)frame);
    FILE *f = dumps < SLOW_DUMPS ? fopen(path, "w") : NULL;
    if (f) {
        dumps++;
        fprintf(f, "mkw-prof 1\nbase %llx\nperiod_us 1000\nframe %llu interval_ms %.1f\nmain %u render %u replay %u\n",
                (unsigned long long)(uintptr_t)GetModuleHandleW(NULL), (unsigned long long)frame, (hi - lo) / 1e6 - 20,
                main_tid, render_tid, replay_tid);
        write_modules(f);
        uint64_t first = ring_n > SLOW_RING ? ring_n - SLOW_RING : 0;
        for (int pass = 0; pass < 2; pass++)
            for (uint64_t k = first; k < ring_n; k++) {
                const Sample *s = &ring[k & (SLOW_RING - 1)];
                if (s->t < lo || s->t > hi) continue;
                if (pass) fprintf(f, "tstack %lu %.1f", s->tid, (s->t - lo) / 1e6);
                else fprintf(f, "stack 1");
                for (uint32_t d = 0; d < s->depth; d++) fprintf(f, " %llx", (unsigned long long)s->rip[d]);
                fputc('\n', f);
            }
        for (uint64_t k = stall_n > STALL_RING ? stall_n - STALL_RING : 0; k < stall_n; k++) {
            const Sample *s = &stalls[k & (STALL_RING - 1)];
            if (s->t + s->rip[PROF_DEPTH - 1] < lo || s->t > hi) continue;
            fprintf(f, "tstall %lu %.1f %.1f", s->tid, ((double)s->t - (double)lo) / 1e6, s->rip[PROF_DEPTH - 1] / 1e6);
            for (uint32_t d = 0; d < s->depth; d++) fprintf(f, " %llx", (unsigned long long)s->rip[d]);
            fputc('\n', f);
        }
        fclose(f);
        rt_log("prof: slow frame %llu (%.1f ms) -> %s", (unsigned long long)frame, (hi - lo) / 1e6 - 20, path);
    }
    InterlockedExchange64(&dump_hi, 0);
}

static uint32_t role_of(const ThreadSlot *t) {
    return t->tid == main_tid ? 1 : t->tid == render_tid ? 2 : t->tid == replay_tid ? 3 : t->role;
}

static DWORD WINAPI sampler_main(void *arg) {
    (void)arg;
    DWORD self = GetCurrentThreadId();
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
    HANDLE timer = CreateWaitableTimerExW(NULL, NULL, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    static CONTEXT ctx __attribute__((aligned(16)));
    for (unsigned tick = 0; !stop; tick++) {
        if (timer) {
            LARGE_INTEGER due = {.QuadPart = -10000};   // 1 ms
            SetWaitableTimer(timer, &due, 0, NULL, NULL, FALSE);
            WaitForSingleObject(timer, 10);
        } else {
            Sleep(1);
        }
        if (tick % 64 == 0) refresh_threads(self);
        if (dump_hi) slow_dump();
        uint64_t now = kern_now_ns();
        int in = window_tick(now, __rdtsc());
        for (int i = 0; in < 0 && cpu_only && !slow_ns && i < n_threads; i++) running_now(&threads[i]);
        if (in <= 0) continue;
        for (int i = 0; i < n_threads; i++) {
            ThreadSlot *t = &threads[i];
            if ((only_render && t->tid != render_tid) || (only_main && t->tid != main_tid) ||
                (only_replay && t->tid != replay_tid) ||
                (only_roles && t->tid != main_tid && t->tid != render_tid && t->tid != replay_tid))
                continue;
            uint64_t cyc = 0;
            if (cpu_only && !slow_ns && !running_now(t)) continue;
            if (slow_ns && t->depth && QueryThreadCycleTime(t->h, &cyc) && cyc == t->cycles) {   // still waiting
                Sample *s = &ring[ring_n++ & (SLOW_RING - 1)];
                s->t = now, s->tid = t->tid, s->depth = t->depth;
                memcpy(s->rip, t->last, t->depth * sizeof *t->last);
                continue;
            }
            ctx.ContextFlags = chains ? CONTEXT_CONTROL | CONTEXT_INTEGER : CONTEXT_CONTROL;
            uint64_t stop0 = slow_ns ? kern_now_ns() : 0;
            if (SuspendThread(t->h) == (DWORD)-1) continue;
            BOOL ok = GetThreadContext(t->h, &ctx);   // returns once the thread has stopped in user mode
            uint64_t stop_ns = slow_ns ? kern_now_ns() - stop0 : 0;
            uint32_t job = gamejobs_running(t->tid);   // while it stands still
            size_t n = 0;
            MEMORY_BASIC_INFORMATION mb;
            // a thread stopped between its sub rsp and the stack probe has Rsp in the guard page: touching it would fault
            // (MKW_PROFILE_HANDLE with MKW_PROFILE_CHAINS: that thread's chains only)
            if (ok && chains && (!prof_handle || t->role == 7) && VirtualQuery((void *)ctx.Rsp, &mb, sizeof mb) && mb.State == MEM_COMMIT &&
                !(mb.Protect & (PAGE_GUARD | PAGE_NOACCESS))) {
                n = (uintptr_t)mb.BaseAddress + mb.RegionSize - ctx.Rsp;   // the committed stack above Rsp
                size_t cap = slow_ns && (ctx.Rip < exe_lo || ctx.Rip >= exe_hi) ? 8u << 10 : STK_COPY;
                if (n > cap) n = cap;
                memcpy(stk_buf, (void *)ctx.Rsp, n);
            }
            ResumeThread(t->h);
            if (!ok) continue;
            count_rip(ctx.Rip, t->tid, role_of(t), job);
            uint64_t chain[PROF_DEPTH] = {ctx.Rip};
            uint32_t d = n ? unwind_copy(&ctx, ctx.Rsp, n, chain) : 0;
            if (d) count_stack(chain, d);
            if (slow_ns) {
                Sample *s = &ring[ring_n++ & (SLOW_RING - 1)];
                s->t = now, s->tid = t->tid, s->depth = d ? d : 1;
                memcpy(s->rip, chain, s->depth * sizeof *chain);
                if (stop_ns > 2000000) {
                    Sample *w = &stalls[stall_n++ & (STALL_RING - 1)];
                    *w = *s;
                    w->t = stop0;
                    if (w->depth > PROF_DEPTH - 1) w->depth = PROF_DEPTH - 1;
                    w->rip[PROF_DEPTH - 1] = stop_ns;
                }
                QueryThreadCycleTime(t->h, &t->cycles);   // after ResumeThread: the cycles the sample itself cost
                t->depth = s->depth;
                memcpy(t->last, chain, s->depth * sizeof *chain);
            }
            total++;
            t->n++;
            if (ctx.Rip >= exe_lo && ctx.Rip < exe_hi) t->in_exe++;
        }
    }
    return 0;
}

static int cmp_desc(const void *a, const void *b) {
    uint64_t x = ((const RipCount *)a)->n, y = ((const RipCount *)b)->n;
    return (x < y) - (x > y);
}

static int cmp_stack_desc(const void *a, const void *b) {
    uint64_t x = ((const StackCount *)a)->n, y = ((const StackCount *)b)->n;
    return (x < y) - (x > y);
}

// The sampled window, and its threads with the time each ran in it (MKW_PROFILE_CPU, else 0): the cycle counts are the
// time stamp counter's, whose rate the window gives
static void write_threads(FILE *f) {
    uint64_t us = win.ticks > 1 ? (win.ns[1] - win.ns[0]) / 1000 : 0;
    double per_us = us ? (double)(win.tsc[1] - win.tsc[0]) / us : 0;
    fprintf(f, "window %llu %llu %llu\n", (unsigned long long)us, (unsigned long long)win.ticks,
            (unsigned long long)(us ? win.frame[1] - win.frame[0] : 0));
    for (int i = 0; i < n_threads + n_ended; i++) {
        const ThreadSlot *t = i < n_threads ? &threads[i] : &ended[i - n_threads];
        fprintf(f, "thread %lu %llu %llu %u %.0f %s\n", (unsigned long)t->tid, (unsigned long long)t->n, (unsigned long long)t->in_exe,
                role_of(t), per_us ? t->ran / per_us : 0, t->name[0] ? t->name : "-");
    }
}

void prof_sampler_write(void) {
    if (!out_path || InterlockedExchange(&written, 1)) return;
    InterlockedExchange(&stop, 1);
    if (WaitForSingleObject(sampler, 2000) != WAIT_OBJECT_0) return;   // sampler stuck: no half-written counts
    FILE *f = fopen(out_path, "w");
    if (!f) {
        rt_log("prof: cannot write %s", out_path);
        return;
    }
    fprintf(f, "mkw-prof 1\nbase %llx\nperiod_us 1000\nsamples %llu\ndropped %llu\n", (unsigned long long)(uintptr_t)GetModuleHandleW(NULL),
            (unsigned long long)total, (unsigned long long)dropped);
    write_threads(f);
    write_modules(f);
    int cnt = 0;
    for (uint32_t i = 0; i < PROF_SLOTS; i++)
        if (table[i].n) table[cnt++] = table[i];
    qsort(table, cnt, sizeof *table, cmp_desc);
    for (int i = 0; i < cnt; i++)
        fprintf(f, "rip %llx %llu %u %u %u\n", (unsigned long long)table[i].rip, (unsigned long long)table[i].n, table[i].role,
                table[i].tid, table[i].job);
    int ns = 0;
    for (uint32_t i = 0; i < STK_SLOTS; i++)
        if (stacks[i].hash) stacks[ns++] = stacks[i];
    qsort(stacks, ns, sizeof *stacks, cmp_stack_desc);
    for (int i = 0; i < ns && i < PROF_STACKS; i++) {
        fprintf(f, "stack %llu", (unsigned long long)stacks[i].n);
        for (uint32_t d = 0; d < stacks[i].depth; d++) fprintf(f, " %llx", (unsigned long long)stacks[i].rip[d]);
        fputc('\n', f);
    }
    if (stacks_dropped) fprintf(f, "stacks_dropped %llu\n", (unsigned long long)stacks_dropped);
    fclose(f);
    rt_log("prof: %llu samples, %d Rips -> %s", (unsigned long long)total, cnt, out_path);
}

int prof_sampler_start(void) {
    out_path = cfg_get("MKW_PROFILE");
    if (!out_path || !*out_path) {
        out_path = NULL;
        return 0;
    }
    only_render = cfg_get("MKW_PROFILE_RENDER") != NULL;
    only_main = !only_render && cfg_get("MKW_PROFILE_MAIN") != NULL;
    only_replay = !only_render && !only_main && cfg_get("MKW_PROFILE_REPLAY") != NULL;
    only_roles = cfg_get("MKW_PROFILE_ROLES") != NULL;
    const char *pc = cfg_get("MKW_PROFILE_CPU");
    cpu_only = pc && *pc && strcmp(pc, "0");
    const char *ph = cfg_get("MKW_PROFILE_HANDLE");
    prof_handle = ph ? (uint32_t)strtoul(ph, NULL, 16) : 0;
    const char *ch = cfg_get("MKW_PROFILE_CHAINS");
    const char *sl = cfg_get("MKW_PROFILE_SLOW");
    slow_ns = sl && atoi(sl) > 0 ? (uint64_t)atoi(sl) * 1000000ull : 0;
    chains = only_render || only_main || only_replay || slow_ns || (ch && *ch && strcmp(ch, "0"));
    const char *at = cfg_get("MKW_PROFILE_AT");
    write_at = at ? strtoull(at, NULL, 10) : 0;
    const char *fr = cfg_get("MKW_PROFILE_FRAMES");
    double wl, wh;
    if (fr && fr[0] == 'w' && sscanf(fr + 1, "%lf-%lf", &wl, &wh) == 2 && wl >= 0 && wl < wh)
        world_lo = (int64_t)(wl * 1e6), world_hi = (int64_t)(wh * 1e6);
    else if (fr && sscanf(fr, "%llu-%llu", (unsigned long long *)&frame_lo, (unsigned long long *)&frame_hi) != 2) frame_hi = 0;
    MODULEINFO mi;
    if (GetModuleInformation(GetCurrentProcess(), GetModuleHandleW(NULL), &mi, sizeof mi)) {
        exe_lo = (uintptr_t)mi.lpBaseOfDll;
        exe_hi = exe_lo + mi.SizeOfImage;
    }
    sampler = CreateThread(NULL, 0, sampler_main, NULL, 0, NULL);
    if (!sampler) {
        rt_log("prof: cannot start the sampler (error %lu)", GetLastError());
        out_path = NULL;
        return 0;
    }
    return 1;
}

// perf_present, every present: the frame the sampler's MKW_PROFILE_FRAMES window counts, and a MKW_PROFILE_SLOW
// dump of a present at least slow_ns after the previous one (d 0 on the first present), inside that window only: the
// window has no samples outside it, and the loading's slow presents used up the 64 dumps before the race.
void prof_sampler_frame(uint64_t frame, uint64_t now, uint64_t d) {
    cur_frame = frame;
    if (write_at && frame == write_at) prof_sampler_write();
    int64_t w = world_hi ? frame_step_world_us() : 0;
    int in_window = (!frame_hi || (frame >= frame_lo && frame < frame_hi)) && (!world_hi || (w >= world_lo && w < world_hi));
    if (slow_ns && d >= slow_ns && !dump_hi && in_window) {
        dump_lo = (LONG64)(now - d - 20000000ull);
        dump_frame = (LONG64)frame;
        InterlockedExchange64(&dump_hi, (LONG64)now);
    }
}
