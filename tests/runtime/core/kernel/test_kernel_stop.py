"""The log's `stop:` lines (runtime/core/kernel/kernel_stop.c): what holds a frame that does not end, cut from the source
over made-up threads; and when the watch of kernel_late.c asks for one.

- the waits are followed from the thread that presents: a lock's owner, and for the other waits the thread that ended that
  thread's last one; a circle ends the chain, and so does a thread that waits for nothing.
- the system's list has the threads that do the same once, with their number.
- the game's other threads that wait for nothing are named with what they do and where; those asleep in a wait, ended or
  not started are not, and past eight the rest is a number.
- a host thread that presents has no chain; one line every 5 s, 20 in a run.
- a frame is told once, at 700 ms; one that ends before, or in which the system held the whole game, has no line. A watch
  whose sleep took over 500 ms says so, and one that waited as long for the kernel's lock says that instead, 20 times in all.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_stop.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
STOP = ROOT / "runtime/core/kernel/kernel_stop.c"
LATE = ROOT / "runtime/core/kernel/kernel_late.c"
FLAGS = ("-std=gnu11", "-O2", "-Wall", "-Werror")

COMMON = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static uint64_t clock_ns = 10000000000ull;
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f), vprintf(f, ap), va_end(ap);
    printf("\n");
}
"""

HARNESS = (
    COMMON
    + r"""
static uint64_t kern_now_ns(void) { return clock_ns; }
enum { W_NONE, W_LOCK, W_CONDVAR, W_ADDRESS, W_SYNC };
#define WAITERS_BIT 0x40000000u
typedef struct { uint64_t x[31]; } Cpu;
typedef struct RtThread RtThread;
struct RtThread { uint32_t handle, by; int wkind, host_depth, started, exited; uint64_t waddr, stack_top; Cpu *cpu, *cur; RtThread *all, *cnext; };
static RtThread *g_all, *g_core_wait;
static int held;
static void lock(void) { held++; }
static void unlock(void) { held--; }
static uint32_t ld32(uint64_t a) { return *(uint32_t *)(uintptr_t)a; }
static int system_says = 1;
static int plat_threads_doing(char *out, size_t cap) {
    return system_says && snprintf(out, cap, "guest runs; vk submit waits (7)%s; guest runs; guest run; guest runs", held ? " HELD" : "") > 0;
}
static const char *rt_guest_name(uint64_t pc, char *buf, int size) {
    snprintf(buf, (size_t)size, "%#llx (%s+%#llx)", (unsigned long long)pc, pc < 0x7000005000ull ? "main" : "sdk", (unsigned long long)(pc & 0xffff));
    return buf;
}
#include "stop.inc"

static RtThread t[16];
static Cpu cpu[16];
static uint64_t stack[2] = {0, 0x7000005678ull};

int main(void) {
    static uint32_t word = 0x30 | WAITERS_BIT;
    for (int i = 15; i >= 0; i--) {
        t[i] = (RtThread){.handle = 0x10u * (unsigned)(i + 1), .cpu = &cpu[i], .all = g_all, .started = 1, .wkind = W_ADDRESS};
        cpu[i].x[30] = 0x7000001000ull + 0x10u * (unsigned)i;
        g_all = &t[i];
    }
    t[0].wkind = W_CONDVAR, t[0].by = 0x20;   // it presents; 0x20 woke it last
    cpu[0].x[29] = (uint64_t)(uintptr_t)stack, t[0].stack_top = (uint64_t)(uintptr_t)(stack + 2);
    t[1].wkind = W_LOCK, t[1].waddr = (uint64_t)(uintptr_t)&word;   // the lock is 0x30's
    t[2].wkind = W_NONE, t[2].host_depth = 1;                       // which is in a host call
    t[3].wkind = W_NONE, g_core_wait = &t[3];
    t[4].wkind = W_NONE, cpu[4].x[30] = 0x1234;                     // not an address of the game
    t[5].wkind = W_NONE, t[5].exited = 1;
    t[6].wkind = W_NONE, t[6].started = 0;
    kern_stop_line(7, 701, 0x10);
    kern_stop_line(8, 701, 0x10);   // within 5 s: no line
    clock_ns += 6000000000ull, system_says = 0;
    t[2].wkind = W_SYNC, t[2].by = 0x10;   // a circle
    kern_stop_line(9, 800, 0x10);
    clock_ns += 6000000000ull;
    for (int i = 0; i < 16; i++) t[i].wkind = W_NONE, t[i].exited = t[i].host_depth = 0, t[i].started = 1, cpu[i].x[30] = 0;
    kern_stop_line(10, 900, 0);
    for (int i = 0; i < 40; i++) clock_ns += 6000000000ull, kern_stop_line(11, 900, 0);
    return held;
}
"""
)

WATCH = (
    COMMON
    + r"""
static volatile uint32_t frame_no = 5, frame_by = 0x44;
static volatile int64_t frame_t0;
static void kern_stop_line(uint32_t frame, double ms, uint32_t presents) { printf("line %u %.0f %x\n", frame, ms, presents); }
static uint64_t kern_now_ns(void) { return clock_ns; }
static uint64_t more;
#define STEP_NS 2000000ull
static void plat_sleep_ns(uint64_t ns) { clock_ns += ns + more; }
static void plat_sleep_ms(uint32_t ms) { plat_sleep_ns(ms * 1000000ull); }
#include "watch.inc"
int main(void) {
    uint64_t t0 = clock_ns;
    for (int ms = 0; ms < 1500; ms += 50) late_stop(t0, clock_ns), watch_sleep(50);
    t0 = clock_ns;
    late_stop(t0, t0 + 20000000), late_stop(t0, t0 + 400000000);   // a frame of 400 ms
    late_stop(0, t0 + 450000000);                                  // no frames any more
    frame_t0 = (int64_t)clock_ns;
    more = 3000000000ull, watch_sleep(50), watch_sleep(0);
    late_stop((uint64_t)frame_t0, clock_ns);                       // the system held it all: its threads say nothing
    for (int i = 0; i < 30; i++) watch_since(clock_ns - 600000000, "waiting");
    return 0;
}
"""
)


def test_the_chain_and_the_threads_that_wait_for_nothing(tmp_path: Path) -> None:
    text = STOP.read_text(encoding="utf-8")
    exe = srccut.build(tmp_path, HARNESS, {"stop.inc": text[text.index("#define HOPS") :]}, "stop", FLAGS)
    lines = srccut.run(exe).stdout.splitlines()
    assert lines[0] == (
        "stop: frame 7 has taken 701 ms; the thread that presents: 0x10 waits for a condition variable at main+0x1000<sdk+0x5678, "
        "last woken by 0x20; 0x20 waits for a lock of 0x30 at main+0x1010; 0x30 in a host call at main+0x1020. "
        "The game's threads that wait for nothing: 0x40 waits for a core at main+0x1030; 0x50 in the game's code"
    )
    assert lines[1] == "stop: frame 7: by the system: guest runs x3; vk submit waits (7); guest run"
    assert lines[2].startswith("stop: frame 9 ")
    assert "0x30 waits for an event at main+0x1020, last woken by 0x10. The game's" in lines[2]
    assert "the thread that presents: not one of the game's. " in lines[3]
    assert lines[3].endswith("0x80 in the game's code; and 8 more")
    assert sum(line.startswith("stop: frame") and "has taken" in line for line in lines) == 20


def test_when_the_watch_tells(tmp_path: Path) -> None:
    exe = srccut.build(
        tmp_path,
        WATCH,
        {"watch.inc": srccut.between(LATE, "#define STOP_NS", "static void late_main(")},
        "watch",
        FLAGS,
    )
    lines = srccut.run(exe).stdout.splitlines()
    assert lines[0] == "line 5 700 44"
    assert lines[1].startswith("stop: frame 5: 3050 ms in which this watch did not run either: the system held")
    assert lines[2].startswith("stop: frame 5: 3002 ms in which")
    assert lines[3:] == ["stop: frame 5: 600 ms waiting"] * 18
