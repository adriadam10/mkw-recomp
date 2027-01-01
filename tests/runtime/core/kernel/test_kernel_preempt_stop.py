"""A waiter that stops the owner of a virtual core (runtime/core/kernel/kernel_preempt.c ap_try, thr_stop, thr_resume;
kernel_cores.c core_take_gated; kernel.c thread_finish), cut from the real sources over made-up threads and a made-up
clock. The OS stops a thread only when it has a processor, so the stop may take milliseconds:

- the kernel lock is free while the owner is being stopped, and taken again after.
- the owner goes on at kern_ap_stub from game code, and where it was from a host call, a host function or a stretch with
  preemption disabled, one that did not stop or did not move is not counted as interrupted.
- a second waiter leaves an owner that is being stopped alone, and a thread being stopped stops nobody: two threads that
  stop each other would never run again.
- a core given to the waiter while it stopped the owner ends its wait: the signal came before it slept.
- a waiter spins for AP_FIRST_NS and not longer before it stops the owner.
- a thread that ends while a waiter stops it is freed only after.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_preempt_stop.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
PREEMPT = ROOT / "runtime/core/kernel/kernel_preempt.c"
CORES = ROOT / "runtime/core/kernel/kernel_cores.c"
KERNEL = ROOT / "runtime/core/kernel/kernel.c"
INT_H = ROOT / "runtime/core/kernel/kernel_int.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define NCORE 6
#define AP_GAP_NS 1000000ull
#define AP_LOG_N 0
enum { S_OFF, S_RUN, S_CORE };
enum { AP_NONE, AP_RETRY, AP_SENT };
enum { DG_GAME, DG_HOST };
typedef struct { uint64_t pc; } Cpu;
typedef struct { uint64_t rip; int stops, moves, stopped, freed; uint64_t to; } PlatIntr;   // stops, moves: the OS does it
typedef struct RtThread {
    int preempt, host_depth, prio, core, cur_core, cv, ap_pending, ap_busy, dg_cls, exited, closed;
    uint32_t handle;
    uint64_t mask, cseq, dg_since, grant_at, lg_ns, lg_n, lg_max, ap_rip, ap_last;
    struct { int h; } dg_rel;
    struct RtThread *cnext, *target;
    Cpu *cur;
    void *base_fiber;
    PlatIntr *hthr;
    uint16_t tl[2];   // TLR+0x100
} RtThread;

static RtThread *g_core_owner[NCORE], *g_core_wait, *tcur;
int g_held, g_ap_int = 1, g_ap_log, g_diag, G;   // (not static: clang 23 refuses a static one that is only written)
uint64_t g_wseq, g_ap_sent, g_ap_host, g_ap_pc, g_ap_deferred, g_ap_fail, g_ap_spin_ok;
static uintptr_t g_gen_lo = 0x10000, g_gen_hi = 0x40000;
static void kern_ap_stub(void) {}

static int held, held_at_stop = -1, sleeps, naps;   // the kernel lock
static uint64_t clock_ns = 5000000, slept_at;
static RtThread w = {.handle = 1, .prio = 30, .core = 2, .cur_core = -1, .mask = 0x3f}, w2 = {.handle = 2, .prio = 31, .cur_core = -1};
static Cpu cpu = {.pc = 0x70};
static PlatIntr os = {.rip = 0x15010, .stops = 1, .moves = 1};
static RtThread o = {.handle = 3, .prio = 44, .cur_core = 2, .preempt = 1, .hthr = &os, .cur = &cpu};
static void (*stopping)(void), (*pausing)(void);

static void die(const char *why) { printf("%s\n", why), fflush(stdout), exit(1); }
static void lock(void) { if (held++) die("the lock is taken twice"); }
static void unlock(void) { if (held-- != 1) die("the lock was free"); }
static uint64_t kern_now_ns(void) { return clock_ns += 25; }
static void plat_pause(void) { clock_ns += 40; if (pausing) pausing(); }
static void give(RtThread *t) { t->cur_core = 2, g_core_owner[2] = t, g_core_wait = NULL; }
static void plat_cond_wait_ms(int *cv, int *m, uint32_t ms) {
    (void)cv, (void)m;
    if (!sleeps++) slept_at = clock_ns;
    clock_ns += ms * 1000000ull;
    give(&w);
}
static void plat_cond_wait(int *cv, int *m) { plat_cond_wait_ms(cv, m, 5); }
static void plat_sleep_ms(uint32_t ms) {
    (void)ms;
    if (held) die("it slept with the lock");
    if (os.freed) die("freed while it was being stopped");
    if (++naps == 3) o.ap_busy = 0;
}
static int plat_intr_stop(PlatIntr *t, uint64_t *rip, uint64_t *rsp) {
    held_at_stop = held;
    t->stopped++;
    if (stopping) stopping();
    return *rip = t->rip, *rsp = 0x1000, t->stops;
}
static int plat_intr_resume(PlatIntr *t, uint64_t to) { return t->to = to, !to || t->moves; }
static void plat_intr_free(PlatIntr *t) { t->freed = 1; }
static void plat_fiber_unself(void) {}
static uint64_t plat_exe_base(void) { return 0; }
static void hostfn_refused(uint64_t pc) { (void)pc; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { die(f); }
static volatile uint16_t *ap_tlr(RtThread *t) { return t->tl; }
static int core_allowed(const RtThread *t, int c) { return (int)(t->mask >> c & 1); }
#define simtrace(...) ((void)0)
static void core_count(void) {}
static void core_kick(void) { w.target = &o; }
static void core_put(RtThread *t) { t->cur_core = -1; }
static void acct(RtThread *t, int st) { (void)t, (void)st; }
static int dg_class0(const RtThread *t) { (void)t; return 0; }
static void dg_done(RtThread *t) { (void)t; }
static void dg_sample(RtThread *t) { (void)t; }
static void wake_sync_waiters(void) {}
static void thr_free(RtThread *t) { (void)t; }

#include "cuts.inc"

static int second = -1;
static void other(RtThread *t, RtThread *owner) {   // meanwhile thread t tries to stop owner
    tcur = t, clock_ns += 2 * AP_GAP_NS, lock(), t->target = owner, second = ap_try(t), unlock(), tcur = &w;
}
static void second_waiter(void) { other(&w2, &o); }
static PlatIntr ws = {.rip = 0x15010, .stops = 1, .moves = 1};
static void swap(void) {   // the owner gives its core up to the waiter and wants it back
    stopping = NULL, o.cur_core = -1, w.preempt = 1, w.hthr = &ws, w.cur = &cpu, give(&w);
    other(&o, &w);
}
static void turns_off(void) { o.tl[0] = 1; }
static void calls_host(void) { o.host_depth = 1; }
static void grant(void) { lock(), give(&w), unlock(); }
static void grant_soon(void) { if (clock_ns > 5010000 && w.cur_core < 0) grant(); }

int main(int argc, char **argv) {
    const char *c = argc > 1 ? argv[1] : "";
    w.target = &o, tcur = &w;
    for (int i = 0; i < NCORE; i++) g_core_owner[i] = &o;
    lock();
    if (!strcmp(c, "finish")) {
        unlock();
        o.ap_busy = 1;
        thread_finish(&o);
        printf("freed %d after %d naps\n", os.freed, naps);
        return 0;
    }
    if (!strcmp(c, "granted") || !strcmp(c, "short") || !strcmp(c, "long")) {
        w.target = NULL;
        if (*c == 'g') stopping = grant;
        if (*c == 's') pausing = grant_soon;
        if (*c == 'l') o.host_depth = 1;
        core_take_gated(&w);
        printf("core %d, %d stops, %d sleeps, %llu us to the first\n", w.cur_core, os.stopped, sleeps,
               slept_at ? (unsigned long long)(slept_at - 5000000) / 1000 : 0ull);
        return !held;
    }
    if (!strcmp(c, "each other")) {
        stopping = swap;
        ap_try(&w);
        printf("the waiter is stopped %d times, the owner %s\n", ws.stopped, second == AP_RETRY ? "tries again" : "?");
        return w.ap_busy || o.ap_busy;
    }
    if (!strcmp(c, "outside")) os.rip = 0x50000;
    if (!strcmp(c, "host")) o.host_depth = 1;
    if (!strcmp(c, "disabled")) o.tl[0] = 1;
    if (!strcmp(c, "unstopped")) os.stops = 0;
    if (!strcmp(c, "unmoved")) os.moves = 0;
    if (!strcmp(c, "second")) stopping = second_waiter;
    if (!strcmp(c, "disabled by then")) stopping = turns_off;
    if (!strcmp(c, "host by then")) stopping = calls_host;
    int r = ap_try(&w);
    printf("%s, lock %d %d, stops %d, to %s, pending %d busy %d, sent %d host %d pc %d off %d fail %d, flag %d, second %d\n",
           r == AP_SENT ? "sent" : r == AP_RETRY ? "again" : "none", held_at_stop, held, os.stopped,
           os.to == (uint64_t)(uintptr_t)kern_ap_stub ? "stub" : os.to ? "?" : "same", o.ap_pending, o.ap_busy, (int)g_ap_sent,
           (int)g_ap_host, (int)g_ap_pc, (int)g_ap_deferred, (int)g_ap_fail, o.tl[1], second);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = PREEMPT.read_text(encoding="utf-8")
    heads = [h for h in ("int thr_stop(", "int thr_resume(", "int ap_try(") if h in text]
    cuts = next(x for x in INT_H.read_text(encoding="utf-8").splitlines() if x.startswith("#define AP_FIRST_NS")) + "\n"
    cuts += "".join(srccut.function(PREEMPT, h) for h in heads)
    cuts += srccut.function(CORES, "static void core_take_gated(RtThread *t) {")
    cuts += srccut.function(KERNEL, "static void thread_finish(")
    flags = ("-std=gnu11", "-Wall", "-Wno-unused-function", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("stop"), HARNESS, {"cuts.inc": cuts}, flags=flags)


def run(exe: Path, case: str) -> str:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize(
    ("case", "said"),
    [
        (
            "game",
            "sent, lock 0 1, stops 1, to stub, pending 1 busy 0, sent 1 host 0 pc 0 off 0 fail 0, flag 0, second -1",
        ),
        (
            "outside",
            "again, lock 0 1, stops 1, to same, pending 0 busy 0, sent 0 host 0 pc 1 off 0 fail 0, flag 0, second -1",
        ),
        (
            "host",
            "again, lock -1 1, stops 0, to same, pending 0 busy 0, sent 0 host 1 pc 0 off 0 fail 0, flag 0, second -1",
        ),
        (
            "disabled",
            "again, lock -1 1, stops 0, to same, pending 0 busy 0, sent 0 host 0 pc 0 off 1 fail 0, flag 1, second -1",
        ),
        (
            "host by then",
            "again, lock 0 1, stops 1, to same, pending 0 busy 0, sent 0 host 1 pc 0 off 0 fail 0, flag 0, second -1",
        ),
        (
            "disabled by then",
            "again, lock 0 1, stops 1, to same, pending 0 busy 0, sent 0 host 0 pc 0 off 1 fail 0, flag 1, second -1",
        ),
        (
            "unstopped",
            "again, lock 0 1, stops 1, to same, pending 0 busy 0, sent 0 host 0 pc 0 off 0 fail 1, flag 0, second -1",
        ),
        (
            "unmoved",
            "again, lock 0 1, stops 1, to stub, pending 0 busy 0, sent 0 host 0 pc 0 off 0 fail 1, flag 0, second -1",
        ),
        (
            "second",
            "sent, lock 0 1, stops 1, to stub, pending 1 busy 0, sent 1 host 0 pc 0 off 0 fail 0, flag 0, second 1",
        ),
    ],
)
def test_the_owner_is_stopped_without_the_lock(exe: Path, case: str, said: str) -> None:
    assert run(exe, case) == said


def test_two_threads_never_stop_each_other(exe: Path) -> None:
    assert run(exe, "each other") == "the waiter is stopped 0 times, the owner tries again"


def test_a_core_given_during_the_stop_ends_the_wait(exe: Path) -> None:
    assert run(exe, "granted").startswith("core 2, 1 stops, 0 sleeps")


def test_a_short_wait_ends_in_the_spin(exe: Path) -> None:
    assert run(exe, "short").startswith("core 2, 0 stops, 0 sleeps")


def test_a_long_wait_sleeps_soon(exe: Path) -> None:
    said = run(exe, "long")
    assert said.startswith("core 2, 0 stops, 1 sleeps") and int(said.split()[-5]) <= 50, said


def test_a_thread_being_stopped_is_freed_after(exe: Path) -> None:
    assert run(exe, "finish") == "freed 1 after 3 naps"
