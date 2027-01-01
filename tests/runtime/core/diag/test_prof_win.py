"""The counting and the frame window of the Windows sampling profiler, runtime/core/diag/prof_win.c (count_rip,
count_stack, running_now, window_tick, thread_ended, write_threads, the MKW_PROFILE_FRAMES parsing, prof_sampler_frame),
cut from the real source and built without windows.h, so it runs on every CI:

- each sampled Rip and each call chain is counted in its own slot, the same one again in the same slot; a chain is the
  same only with the same frames and depth, and a slot found full after 64 probes drops the sample and counts it.
- a Rip is counted apart for each thread and for each job of the engine's, and written with them and the thread's role.
- MKW_PROFILE_CPU samples a thread only while its cycle count moves between two reads in a row; one that has run and
  sleeps again is not sampled, and its time counts all the same, from the first tick of the window on.
- the window and its threads are written with the time each ran, from its cycles and the time stamp counter's rate; the
  window goes from its first present to the one past its last, and a thread that ended in it has its line and its time.
- MKW_PROFILE_FRAMES=<lo>-<hi> is a range of presents, w<lo>-<hi> a range of the world clock in seconds; anything else
  is no window.
- MKW_PROFILE_SLOW asks for a dump of a present at least that late, from 20 ms before the slow interval, only inside
  that window (cb1bd7ff: the loading's slow presents used up the 64 dumps before the race) and not while one is pending;
  MKW_PROFILE_AT writes the profile at its present.

Usage: uv run pytest tests/runtime/core/diag/test_prof_win.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/prof_win.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t DWORD;
typedef uint64_t ULONG64;
typedef void *HANDLE;
typedef int64_t LONG64;
typedef long LONG;
static void InterlockedExchange64(volatile LONG64 *p, LONG64 v) { *p = v; }
static int64_t world_us;
static int64_t frame_step_world_us(void) { return world_us; }
static int writes;
static void prof_sampler_write(void) { writes++; }
static const char *frames_knob;
static const char *cfg_get(const char *name) { return !strcmp(name, "MKW_PROFILE_FRAMES") ? frames_knob : NULL; }

static uint32_t main_tid = 11, render_tid = 12, replay_tid = 13;
static uint64_t reads[8];   // what the next reads of a thread's cycle count give
static int n_read;
static uint64_t cycles_of;   // else, of every thread
static int closed_handles;
static void CloseHandle(HANDLE h) { (void)h, closed_handles++; }
static int QueryThreadCycleTime(HANDLE h, ULONG64 *c) {
    (void)h;
    *c = cycles_of ? cycles_of : reads[n_read++];
    return *c != 0;
}
#include "state.inc"
#include "count.inc"
#include "ended.inc"
#include "role.inc"
#include "threads.inc"
#include "desc.inc"
#include "frame.inc"

static void parse(void) {
    const char *fr = cfg_get("MKW_PROFILE_FRAMES");
#include "parse.inc"
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "rips")) {
        for (int i = 2; i < argc; i++) count_rip(strtoull(argv[i], NULL, 16), 0, 0, 0);
        uint64_t slots = 0, sum = 0;
        for (uint32_t i = 0; i < PROF_SLOTS; i++) slots += !!table[i].n, sum += table[i].n;
        printf("slots %llu samples %llu dropped %llu\n", (unsigned long long)slots, (unsigned long long)sum,
               (unsigned long long)dropped);
    } else if (!strcmp(argv[1], "write")) {   // rip:thread:role:job
        FILE *f = stdout;
        for (int i = 2; i < argc; i++) {
            unsigned long long rip;
            uint32_t tid, role, job;
            sscanf(argv[i], "%llx:%u:%u:%u", &rip, &tid, &role, &job);
            count_rip(rip, tid, role, job);
        }
#include "write.inc"
    } else if (!strcmp(argv[1], "running")) {   // the two reads of each tick, as cycles:cycles (0: a read that fails)
        ThreadSlot *s = &threads[0];
        for (int i = 2; i < argc; i++) {
            unsigned long long a, b;
            sscanf(argv[i], "%llu:%llu", &a, &b);
            reads[0] = a, reads[1] = b, n_read = 0;
            int on = running_now(s);
            printf("%d ran %llu\n", on, (unsigned long long)s->ran);
        }
    } else if (!strcmp(argv[1], "threads")) {   // frames of 10 ms, a tick each 2 ms, 3000 cycles a microsecond
        frames_knob = argv[2];
        parse();
        int last = atoi(argv[3]), sampled = 0, closing = 0;
        cpu_only = 1;
        threads[0] = (ThreadSlot){.tid = 11, .n = 5, .in_exe = 3, .ran = 6000000, .role = 5, .name = "guest main"};
        threads[1] = (ThreadSlot){.tid = 40, .n = 7, .ran = 1500, .role = 6, .name = "vk recorder"};
        threads[2] = (ThreadSlot){.tid = 41};
        n_threads = 3;
        for (int i = 0; i <= 5 * last; i++) {
            if (i % 5 == 0) world_us = 10000ll * (i / 5), prof_sampler_frame((uint64_t)i / 5, 0, 0);
            int in = window_tick(5000000000ull + 2000000ull * (uint64_t)i, 1000 + 6000000ull * (uint64_t)i);
            sampled += in > 0, closing += in < 0;
            if (i != 160) continue;   // in frame 32: one ends, that had run 3 ms, and one that never ran
            threads[3] = (ThreadSlot){.tid = 50, .n = 2, .ran = 3000000, .cycles = 1000000, .seen = 1, .role = 5, .name = "guest"};
            threads[4] = (ThreadSlot){.tid = 51, .cycles = 7000000, .seen = 1};
            cycles_of = 7000000, thread_ended(&threads[3]), thread_ended(&threads[4]);
        }
        write_threads(stdout);
        printf("sampled %d closing %d handles %d\n", sampled, closing, closed_handles);
    } else if (!strcmp(argv[1], "stacks")) {
        uint64_t a[3] = {1, 2, 3}, b[3] = {1, 2, 4}, c[2] = {1, 2};
        count_stack(a, 3), count_stack(a, 3), count_stack(b, 3), count_stack(c, 2), count_stack(a, 2);
        uint64_t slots = 0;
        for (uint32_t i = 0; i < STK_SLOTS; i++)
            if (stacks[i].hash) {
                slots++;
                printf("chain depth %u n %llu last %llu\n", stacks[i].depth, (unsigned long long)stacks[i].n,
                       (unsigned long long)stacks[i].rip[stacks[i].depth - 1]);
            }
        printf("slots %llu dropped %llu\n", (unsigned long long)slots, (unsigned long long)stacks_dropped);
    } else if (!strcmp(argv[1], "collide")) {   // two one-frame chains
        uint64_t a = strtoull(argv[2], NULL, 16), b = strtoull(argv[3], NULL, 16);
        count_stack(&a, 1), count_stack(&b, 1), count_stack(&b, 1);
        for (uint32_t i = 0; i < STK_SLOTS; i++)
            if (stacks[i].hash) printf("%llx %llu\n", (unsigned long long)stacks[i].rip[0], (unsigned long long)stacks[i].n);
    } else if (!strcmp(argv[1], "window")) {
        frames_knob = argv[2][0] ? argv[2] : NULL;
        parse();
        printf("frames %llu-%llu world %lld-%lld\n", (unsigned long long)frame_lo, (unsigned long long)frame_hi,
               (long long)world_lo, (long long)world_hi);
        slow_ns = 50000000ull;   // MKW_PROFILE_SLOW=50
        write_at = 7;
        // presents: frame, world clock in ms, interval since the previous in ms; "done" lets a pending dump go
        for (int i = 3; i < argc; i++) {
            if (!strcmp(argv[i], "done")) { dump_hi = 0; continue; }
            unsigned long long f, w, d;
            sscanf(argv[i], "%llu:%llu:%llu", &f, &w, &d);
            world_us = (int64_t)w * 1000;
            uint64_t now = 1000000000ull * f;
            prof_sampler_frame(f, now, d * 1000000ull);
            if (dump_hi)
                printf("frame %llu dump %lld from %lld ms before\n", f, (long long)dump_frame,
                       (long long)((LONG64)now - dump_lo) / 1000000);
        }
        printf("writes %d\n", writes);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "#define PROF_BITS", "static uint8_t stk_buf[")
    state += srccut.between(SOURCE, "static ThreadSlot threads[PROF_THREADS]", "static const char *out_path;")
    state += "static int cpu_only;\n"
    state += srccut.between(SOURCE, "static volatile uint64_t cur_frame;", "static uint64_t frame_lo, frame_hi;")
    state += srccut.between(SOURCE, "static uint64_t frame_lo, frame_hi;", "#define SLOW_RING")
    state += srccut.between(SOURCE, "static uint64_t slow_ns;", "static void count_rip(")
    count = srccut.between(SOURCE, "static void count_rip(", "// Whether rip is in a loaded module")
    frame = srccut.function(SOURCE, "void prof_sampler_frame(")
    parse = srccut.between(SOURCE, "    double wl, wh;", "    MODULEINFO mi;")
    cuts = {"state.inc": state, "count.inc": count, "frame.inc": frame, "parse.inc": parse}
    cuts["desc.inc"] = srccut.function(SOURCE, "static int cmp_desc(")
    cuts["ended.inc"] = srccut.function(SOURCE, "static void thread_ended(")
    cuts["role.inc"] = srccut.function(SOURCE, "static uint32_t role_of(")
    cuts["threads.inc"] = srccut.function(SOURCE, "static void write_threads(")
    cuts["write.inc"] = srccut.between(SOURCE, "    int cnt = 0;", "    int ns = 0;")
    return srccut.build(tmp_path_factory.mktemp("prof"), HARNESS, cuts)


def run(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_rips_one_slot_each(exe: Path) -> None:
    assert run(exe, "rips", "140001000", "140001000", "140002000", "7ffd0000", "140001000") == [
        "slots 3 samples 5 dropped 0"
    ]


def test_rips_dropped_after_64_probes(exe: Path) -> None:
    # 70 Rips whose hash (count_rip's golden-ratio multiply, top 18 bits) is the same slot
    back = pow(0x9E3779B97F4A7C15, -1, 2**64)
    same = [(0x1234 << 46 | k) * back % 2**64 for k in range(70)]
    assert run(exe, "rips", *(f"{r:x}" for r in same)) == ["slots 64 samples 64 dropped 6"]


def test_rips_apart_by_thread_and_job(exe: Path) -> None:
    # one address in two threads, and in one thread in a job, in another job and outside of any
    seen = ["7fffffffffff:9:5:8192", "140001000:9:5:3", "7fffffffffff:9:5:8192", "140001000:9:5:0", "140001000:8:3:0"]
    seen += ["140001000:9:5:3", "7fffffffffff:9:5:8192", "140001000:9:5:4"]
    out = run(exe, "write", *seen)
    assert out[:2] == ["rip 7fffffffffff 3 5 9 8192", "rip 140001000 2 5 9 3"]
    assert sorted(out[2:]) == ["rip 140001000 1 3 8 0", "rip 140001000 1 5 9 0", "rip 140001000 1 5 9 4"]


def test_only_a_running_thread_is_sampled(exe: Path) -> None:
    out = run(exe, "running", "900:900", "900:900", "950:950", "2000:2100", "3000:3000", "0:0", "3500:3501")
    assert out == [
        "0 ran 0",  # the first tick: what it ran before the window is not counted
        "0 ran 0",  # asleep since
        "0 ran 50",  # has run and sleeps again: not sampled, its time counts
        "1 ran 1100",  # runs now
        "0 ran 2100",
        "0 ran 2100",  # the count could not be read
        "1 ran 2600",
    ]


def test_threads_with_the_time_they_ran(exe: Path) -> None:
    # frames 20-49 of a run of 60; at 119 frames of a window of 120 every time was 0.8 % too long, at one frame there was none
    assert run(exe, "threads", "20-50", "60") == [
        "window 300000 150 30",
        "thread 11 5 3 1 2000 guest main",  # the main thread by its id, whatever its name's role
        "thread 40 7 0 6 0 vk recorder",  # half a microsecond
        "thread 41 0 0 0 0 -",
        "thread 50 2 0 5 3000 guest",  # it ended, with 2 ms more than at its last tick; one with nothing to say has no line
        "sampled 150 closing 1 handles 2",
    ]


@pytest.mark.parametrize(
    ("frames", "last", "window", "ticks"),
    [
        ("20-21", "60", "window 10000 5 1", "sampled 5 closing 1"),
        ("w0.2-0.5", "60", "window 300000 150 30", "sampled 150 closing 1"),  # the world clock's
        ("20-50", "40", "window 200000 101 20", "sampled 101 closing 0"),  # written before the window's end
        ("20-50", "20", "window 0 1 0", "sampled 1 closing 0"),  # a single tick has no length
        ("", "30", "window 300000 151 30", "sampled 151 closing 0"),  # no window: the whole run
    ],
)
def test_the_window_that_was_sampled(exe: Path, frames: str, last: str, window: str, ticks: str) -> None:
    out = run(exe, "threads", frames, last)
    assert out[0] == window and out[-1].startswith(ticks)


def test_a_thread_that_ended_outside_the_window(exe: Path) -> None:
    # frame 32 is past it: what the thread ran since the window closed is not the window's
    assert "thread 50 2 0 5 1000 guest" in run(exe, "threads", "20-30", "60")


def test_chains_same_frames_and_depth(exe: Path) -> None:
    out = run(exe, "stacks")
    assert sorted(out[:-1]) == sorted(
        ["chain depth 3 n 2 last 3", "chain depth 3 n 1 last 4", "chain depth 2 n 2 last 2"]
    )  # {1,2} twice: once alone, once as the first two frames of {1,2,3}
    assert out[-1] == "slots 3 dropped 0"


def test_chains_whose_hashes_meet_stay_apart(exe: Path) -> None:
    # count_stack sets the hash's low bit (0 marks a free slot): two chains whose FNV-1a hashes differ only there share it
    basis, prime, mask = 0xCBF29CE484222325, 0x100000001B3, 2**64 - 1
    a = 0x140001000
    b = ((((basis ^ a) * prime & mask) ^ 1) * pow(prime, -1, 2**64) & mask) ^ basis
    assert sorted(run(exe, "collide", f"{a:x}", f"{b:x}")) == sorted([f"{a:x} 1", f"{b:x} 2"])


@pytest.mark.parametrize(
    ("knob", "said"),
    [
        ("", "frames 0-0 world 0-0"),
        ("100-200", "frames 100-200 world 0-0"),
        ("w12.5-30", "frames 0-0 world 12500000-30000000"),
        ("w30-12", "frames 0-0 world 0-0"),  # an empty range
        ("100", "frames 100-0 world 0-0"),  # malformed: no window
    ],
)
def test_frames_window_parsing(exe: Path, knob: str, said: str) -> None:
    assert run(exe, "window", knob)[0] == said


def test_slow_dumps_only_inside_the_frame_window(exe: Path) -> None:
    # a slow present before the window (the loading), one inside, one inside while that dump is pending, one after
    out = run(exe, "window", "5-9", "2:0:80", "6:0:80", "7:0:90", "done", "8:0:30", "8:0:60", "done", "9:0:200")
    assert out[1:] == [
        "frame 6 dump 6 from 100 ms before",  # the interval and 20 ms before it
        "frame 7 dump 6 from 1100 ms before",  # pending: frame 7's slow present asks for none
        "frame 8 dump 8 from 80 ms before",
        "writes 1",  # MKW_PROFILE_AT=7
    ]


def test_slow_dumps_inside_the_world_clock_window(exe: Path) -> None:
    out = run(exe, "window", "w10-20", "1:5000:90", "2:10000:90", "done", "3:20000:90")
    assert out[1:] == ["frame 2 dump 2 from 110 ms before", "writes 0"]


def test_no_window_dumps_every_slow_present(exe: Path) -> None:
    out = run(exe, "window", "", "1:0:10", "2:0:60", "done", "3:0:49", "4:0:50")
    assert out[1:] == ["frame 2 dump 2 from 80 ms before", "frame 4 dump 4 from 70 ms before", "writes 0"]


PIN_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
typedef void *HMODULE;
typedef const uint16_t *LPCWSTR;
typedef struct { void *lpBaseOfDll; uint32_t SizeOfImage; } MODULEINFO;
#define GET_MODULE_HANDLE_EX_FLAG_PIN 1
#define GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS 4
static int asked, flags_seen;
static void *GetCurrentProcess(void) { return 0; }
static int GetModuleHandleExW(uint32_t flags, LPCWSTR at, HMODULE *m) {   // one module, at 0x10000-0x14000
    asked++, flags_seen = (int)flags;
    if ((uintptr_t)at < 0x10000 || (uintptr_t)at >= 0x14000) return 0;
    *m = (void *)0x10000;
    return 1;
}
static int GetModuleInformation(void *p, HMODULE m, MODULEINFO *mi, uint32_t n) {
    (void)p, (void)n;
    mi->lpBaseOfDll = m, mi->SizeOfImage = 0x4000;
    return 1;
}
#include "pin.inc"
int main(void) {
    int first = pin_module(0x10010), again = pin_module(0x13fff);
    printf("%d %d asked %d flags %d\n", first, again, asked, flags_seen);
    int past = pin_module(0x14000), before = pin_module(0xffff);
    printf("%d %d asked %d\n", past, before, asked);
    return 0;
}
"""


def test_a_module_is_pinned_before_its_unwind_tables_are_read(tmp_path: Path) -> None:
    pin = srccut.between(SOURCE, "static struct { uintptr_t lo, hi; } pins[", "// Unwinds the stack copied")
    exe = srccut.build(tmp_path, PIN_HARNESS, {"pin.inc": pin})
    assert run(exe) == ["1 1 asked 1 flags 5", "0 0 asked 3"]
    unwind = srccut.function(SOURCE, "static uint32_t unwind_copy(")
    assert unwind.index("pin_module(c->Rip)") < unwind.index("RtlLookupFunctionEntry(")
