"""Thread SVCs of runtime/core/kernel/kernel_svc.c, cut from the real source with the thread table stubbed, against
Atmosphère's kern_svc_thread.cpp and kern_k_thread_context.cpp:

- CreateThread (0x08): the new thread starts with its creator's FPCR (KThreadContext::CloneFpuStatus).
- SetThreadCoreMask: -1 is "don't care" (no ideal core, a256676d: it was read as the process's), -2 the process's
  core alone, -3 keeps the ideal core, which must be in the new mask; cores past the application's 6 or a mask
  outside them are InvalidCoreId, an empty mask or an ideal core outside it InvalidCombination; a refused call
  changes nothing; a running thread on a core the mask no longer allows moves.
- GetThreadCoreMask: the guest's ideal core (-1 after don't care), not our scheduling hint (de5c3101, #343: the hint
  next to a mask without it made a pair SetThreadCoreMask refused).

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_svc.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/kernel/kernel_svc.c"
KERNEL_INT = ROOT / "runtime/core/kernel/kernel_int.h"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#define R_OK 0u
#define R_BAD_HANDLE 0xE401u
#include "consts.inc"
typedef struct RtThread { int ideal, core, cur_core; uint64_t mask; } RtThread;
enum { O_THREAD = 1 };
static RtThread thr = {0, 0, -1, 1};
static RtThread *tcur;
static int moves;
static void lock(void) {}
static void unlock(void) {}
static RtThread *h_get(uint32_t h, int kind) { (void)kind; return h == 0x1234 ? &thr : NULL; }
static int core_allowed(const RtThread *t, int core) { return t->mask >> core & 1; }
static void core_put(RtThread *t) { t->cur_core = -1; }
static void core_take(RtThread *t) { t->cur_core = t->core; moves++; }

static int svc(uint32_t imm, uint64_t *x) {
    switch (imm) {
#include "cases.inc"
    }
    return 0;
}

static uint64_t set(int core, uint64_t mask) {
    uint64_t x[8] = {0x1234, (uint64_t)(int64_t)core, mask};
    svc(0x0F, x);
    return x[0];
}

static void get(int *core, uint64_t *mask) {
    uint64_t x[8] = {0, 0, 0x1234};
    svc(0x0E, x);
    assert(x[0] == R_OK);
    *core = (int)(uint32_t)x[1], *mask = x[2];
}

int main(void) {
    int core;
    uint64_t mask;
    assert(set(2, 0x6) == R_OK && thr.ideal == 2 && thr.core == 2 && thr.mask == 0x6);
    get(&core, &mask);
    assert(core == 2 && mask == 0x6);
    assert(set(-1, 0x3f) == R_OK && thr.ideal == -1 && thr.core == 2);   // don't care: our hint stays
    get(&core, &mask);
    assert(core == -1 && mask == 0x3f);                                 // the guest's ideal, not the hint (#343)
    assert(set(-2, 0x30) == R_OK && thr.ideal == 0 && thr.mask == 1);   // the process's core alone
    assert(set(4, 0x30) == R_OK);
    assert(set(-3, 0x18) == R_OK && thr.ideal == 4 && thr.mask == 0x18);   // no update: 4 kept, in the mask
    assert(set(-3, 0x3) == R_INVALID_COMBINATION && thr.mask == 0x18);     // the kept ideal outside it: refused
    assert(set(6, 0x40) == R_INVALID_CORE && set(1, 0x42) == R_INVALID_CORE && set(-4, 1) == R_INVALID_CORE);
    assert(set(1, 0) == R_INVALID_COMBINATION && set(1, 0x4) == R_INVALID_COMBINATION);
    assert(thr.ideal == 4 && thr.mask == 0x18);                         // nothing changed by the refusals
    tcur = &thr, thr.cur_core = 3;
    assert(set(5, 0x20) == R_OK && moves == 1 && thr.cur_core == 5);    // off a core it may no longer use
    assert(set(5, 0x30) == R_OK && moves == 1);
    uint64_t x[8] = {0x9999, 1, 2};
    svc(0x0F, x);
    assert(x[0] == R_BAD_HANDLE);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    consts = "".join(
        srccut.between(KERNEL_INT, f"#define {name} ", "\n") + "\n"
        for name in ("R_INVALID_CORE", "R_INVALID_COMBINATION", "NCORE", "APP_MASK", "MAIN_CORE")
    )
    cases = srccut.between(SOURCE, "    case 0x0E: {   // GetThreadCoreMask", "    case 0x10: {")
    cuts = {"consts.inc": consts, "cases.inc": cases}
    return srccut.build(tmp_path_factory.mktemp("kernel_svc"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_core_mask_svcs(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


CREATE = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define R_OK 0u
#define KERN_R_BAD_STATE 0xFA01u   // kernel.h
#include "consts.inc"
typedef struct Cpu { uint64_t x[31], fpcr; } Cpu;
typedef struct RtThread { Cpu *cpu; uint64_t entry, arg, stack_top; int ideal; uint32_t handle; } RtThread;
static Cpu new_cpu;
static RtThread thr = {&new_cpu};
static int rt_trace;
#define RT_TRACE_SVC 1
static RtThread *thr_new(int prio, int core, uint64_t mask) { (void)prio, (void)core, (void)mask; return &thr; }
static void thr_link(RtThread *t) { (void)t; }
static void lock(void) {}
static void unlock(void) {}
static void thread_main(void *t) { (void)t; }
#define HOST_STACK 0
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)fn, (void)arg, (void)name, (void)stack;
    return 1;
}
static void rt_fatal(const char *m) { puts(m); exit(1); }
static void rt_log(const char *f, ...) { (void)f; }
static const char *ldr_describe(uint64_t a, char *d, size_t n) { (void)a, (void)n; return d; }

static int svc(Cpu *c, uint32_t imm) {
    uint64_t *x = c->x;
    switch (imm) {
#include "cases.inc"
    }
    return 0;
}

int main(void) {
    Cpu creator = {.x = {0, 0x1000, 0x2000, 0x3000, 44, 1}, .fpcr = 0x1000000};   // FZ set
    svc(&creator, 0x08);
    assert(creator.x[0] == R_OK && new_cpu.fpcr == 0x1000000);   // Horizon's CloneFpuStatus
    puts("ok");
    return 0;
}
"""


def test_create_thread_clones_fpcr(tmp_path: Path) -> None:
    """CreateThread gives the new thread its creator's FPCR (Atmosphère KThreadContext::CloneFpuStatus): 46 of MKW's
    first 102 threads are made from one with FZ set, and before they began with 0."""
    consts = "".join(
        srccut.between(KERNEL_INT, f"#define {n} ", "\n") + "\n"
        for n in ("R_BAD_STATE", "NCORE", "APP_MASK", "MAIN_CORE")
    )
    cases = srccut.between(SOURCE, "    case 0x08: {   // CreateThread", "    case 0x09: {")
    exe = srccut.build(tmp_path, CREATE, {"consts.inc": consts, "cases.inc": cases}, name="create",
                       flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


SIGNAL = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#define R_OK 0u
#define KERN_R_INVALID_ENUM 0xF001u   // kernel.h
#define KERN_R_BAD_STATE 0xFA01u
#include "consts.inc"
enum { W_NONE, W_ADDRESS };
typedef int PlatMutex;
typedef struct RtThread { struct RtThread *next; int wkind; uint64_t waddr; } RtThread;
typedef struct { PlatMutex *m; RtThread **list; } AddrQueue;
static PlatMutex m;
static RtThread *head;
static AddrQueue addr_queue(uint64_t a) { (void)a; return (AddrQueue){&m, &head}; }
static void plat_mutex_lock(PlatMutex *p) { (void)p; }
static void plat_mutex_unlock(PlatMutex *p) { (void)p; }
static int32_t word;
static int cas32(uint64_t a, uint32_t *e, uint32_t v) {
    (void)a;
    if ((uint32_t)word != *e) return 0;
    word = (int32_t)v;
    return 1;
}
static RtThread *pick_in(RtThread *l, int k, uint64_t a) { return l && l->wkind == k && l->waddr == a ? l : NULL; }
static void wake_in(RtThread **l, RtThread *w, int r) { (void)r; *l = w->next; }

static int svc(uint32_t imm, uint64_t *x) {
    switch (imm) {
#include "cases.inc"
    }
    return 0;
}

static int signal2(int waiters, int count) {   // SignalAndModifyByWaitingCountIfEqual of 10: the value it leaves
    RtThread t[3];
    head = NULL;
    for (int i = 0; i < waiters; i++) t[i] = (RtThread){head, W_ADDRESS, 0x100}, head = &t[i];
    word = 10;
    uint64_t x[8] = {0x100, 2, 10, (uint64_t)(int64_t)count};
    svc(0x35, x);
    assert(x[0] == R_OK);
    return word;
}

int main(void) {
    assert(signal2(0, -1) == 11 && signal2(0, 1) == 11);   // nobody waits
    assert(signal2(1, -1) == 8 && signal2(3, 0) == 8);     // everyone woken by a count of 0 or less
    assert(signal2(1, 1) == 9 && signal2(3, 3) == 9);      // a positive count that wakes them all
    assert(signal2(3, 1) == 10);                           // some stay
    puts("ok");
    return 0;
}
"""


def test_signal_by_waiting_count(tmp_path: Path) -> None:
    """SignalToAddress type 2 leaves the value Horizon does since 7.0.0 (Atmosphère's KAddressArbiter): 2 less when a
    count of 0 or less wakes the waiters; it was 1 less, the rule of the firmware before."""
    consts = "".join(
        srccut.between(KERNEL_INT, f"#define {n} ", "\n") + "\n" for n in ("R_BAD_STATE", "R_INVALID_ENUM")
    )
    cases = srccut.between(SOURCE, "    case 0x35: {   // SignalToAddress", "    case 0x45: {")
    exe = srccut.build(tmp_path, SIGNAL, {"consts.inc": consts, "cases.inc": cases}, name="signal",
                       flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
