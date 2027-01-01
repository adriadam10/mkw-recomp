"""The waits on the recorder's ring (runtime/gfx/vk/device/vk_rec.c), its consumer and producer cut from the real source
and run on real threads (pthreads, or Win32's on Windows) with packets that take as long as the test says:

- the recorder sleeps while the producer puts packets one by one, is called when there is a batch and makes it beside the
  producer. It spun for 50 us at each packet and so never slept: 3.7 ms of processor a frame on a PC with 4 (30/12/2026).
- what is left at a drain is made by the producer when the recorder sleeps, and also when it was called and has no
  processor yet: the producer has one. Packets nobody drains are made all the same.
- a drain that comes just as the recorder gives the turn up is seen: it does not wait for the recorder's next timeout.
- rec_drain and a full ring: a producer that waits for a late recorder sleeps. It yielded for as long as it took, which
  on Windows gives the processor only to a thread of the same queue: with the other processors held by game threads the
  recorder stayed without any for some 90 ms at a time (six processors, 30/12/2026).
- the recorder wakes it once past the packets it waits for: no wait is left to its 2 ms timeout, not even one that ends
  just as the producer falls asleep (the fence in publish_tail: with it none in ten runs of half a second, without it 14
  to 43 in each, on 24 processors).
- rec_drain returns with every packet made, once, in order and whole, through waits of both kinds and the ring's wrap.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_rec.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_rec.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
typedef struct { SRWLOCK m; CONDITION_VARIABLE c; int set; } PlatEvent;
#define EV_LOCK(e) AcquireSRWLockExclusive(&(e)->m)
#define EV_UNLOCK(e) ReleaseSRWLockExclusive(&(e)->m)
#define EV_SIGNAL(e) WakeConditionVariable(&(e)->c)
static void ev_sleep(PlatEvent *e, uint64_t ns) {
    SleepConditionVariableSRW(&e->c, &e->m, (DWORD)((ns + 999999) / 1000000), 0);
}
static uint64_t plat_now_ns(void) {
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t), QueryPerformanceFrequency(&f);
    return (uint64_t)((double)t.QuadPart * 1e9 / (double)f.QuadPart);
}
static uint64_t ft(FILETIME f) { return (uint64_t)f.dwHighDateTime << 32 | f.dwLowDateTime; }
static uint64_t cpu_ns(void) {   // the calling thread's processor time
    FILETIME a, b, k, u;
    GetThreadTimes(GetCurrentThread(), &a, &b, &k, &u);
    return 100 * (ft(k) + ft(u));
}
static void sleep_ms(int ms) { Sleep((DWORD)ms); }
static void plat_yield(void) { SwitchToThread(); }
static DWORD WINAPI enter(void *fn) { ((void (*)(void *))fn)(NULL); return 0; }
static HANDLE recorder;
static void spawn(void (*fn)(void *)) { recorder = CreateThread(NULL, 0, enter, (void *)fn, 0, NULL); }
static uint64_t recorder_cpu_ns(void) {
    FILETIME a, b, k, u;
    GetThreadTimes(recorder, &a, &b, &k, &u);
    return 100 * (ft(k) + ft(u));
}
#else
#include <pthread.h>
#include <sched.h>
#include <time.h>
#include <unistd.h>
typedef struct { pthread_mutex_t m; pthread_cond_t c; int set; } PlatEvent;
#define EV_LOCK(e) pthread_mutex_lock(&(e)->m)
#define EV_UNLOCK(e) pthread_mutex_unlock(&(e)->m)
#define EV_SIGNAL(e) pthread_cond_signal(&(e)->c)
static uint64_t clock_ns(clockid_t c) {
    struct timespec t;
    clock_gettime(c, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
static void ev_sleep(PlatEvent *e, uint64_t ns) {
    uint64_t at = clock_ns(CLOCK_REALTIME) + ns;
    struct timespec t = {.tv_sec = (time_t)(at / 1000000000ull), .tv_nsec = (long)(at % 1000000000ull)};
    pthread_cond_timedwait(&e->c, &e->m, &t);
}
static uint64_t plat_now_ns(void) { return clock_ns(CLOCK_MONOTONIC); }
static uint64_t cpu_ns(void) { return clock_ns(CLOCK_THREAD_CPUTIME_ID); }
static void sleep_ms(int ms) { usleep((useconds_t)ms * 1000); }
static void plat_yield(void) { sched_yield(); }
static void *enter(void *fn) { ((void (*)(void *))fn)(NULL); return NULL; }
static pthread_t recorder;
static void spawn(void (*fn)(void *)) { pthread_create(&recorder, NULL, enter, (void *)fn); }
static uint64_t recorder_cpu_ns(void) {
    clockid_t c;
    pthread_getcpuclockid(recorder, &c);
    return clock_ns(c);
}
#endif
static void plat_pause(void) {
#if defined(__x86_64__) || defined(_M_X64)
    __builtin_ia32_pause();
#elif defined(__aarch64__)
    __asm__ volatile("isb");
#endif
}
static void plat_event_init(PlatEvent *e, int manual, int set) { (void)manual; memset(e, 0, sizeof *e), e->set = set; }
static void plat_event_set(PlatEvent *e) { EV_LOCK(e), e->set = 1, EV_SIGNAL(e), EV_UNLOCK(e); }
static PlatEvent tail_ev, wake_ev;  // the source's own: here for the lines below, and for a source without them to build
static volatile int late_ms;        // how long the recorder has no processor once called
static volatile int only_called;    // the recorder's waits end when it is called, never by their time
static volatile int asleep;         // it is in such a wait
static int quick;                   // the producer's are polled and end after 50 us: many more in the same time
static int untold, passed(void);   // timeouts of a producer whose words were all read: the recorder did not wake it
static int plat_event_wait_ns(PlatEvent *e, uint64_t ns) {
    static int alone;
    int rec = e == &wake_ev, poll = quick && !rec;
    uint64_t end = plat_now_ns() + (poll ? 50000 : ns), now;
    while (poll && !__atomic_load_n(&e->set, __ATOMIC_ACQUIRE) && plat_now_ns() < end) plat_pause();
    EV_LOCK(e);
    while (!poll && !e->set && ((now = plat_now_ns()) < end || (rec && only_called)))
        asleep |= rec && only_called, ev_sleep(e, now < end ? end - now : 1000000);
    int got = e->set;
    e->set = 0;
    EV_UNLOCK(e);
    untold += !rec && !got && passed();
    if (only_called && !rec && !got && ++alone == 100) puts("the producer waits for a recorder nobody called"), exit(3);
    if (got && rec && late_ms) sleep_ms(late_ms);
    return got;
}
static volatile int given_up;   // times the recorder had no more to make and was about to give the turn up
static int linger;
// From here on the recorder sleeps until it is called. Waited for: its thread can take over 20 ms to begin on a busy PC, and
// one that begins after the call finds the turn given and never sleeps (Windows CI, 01/01/2027)
static void until_asleep(void) {
    only_called = 1;
    while (!asleep) sleep_ms(1);
}
static void gives_up(void) {    // called there in the source (build): a moment in which a drain can come, if linger
    given_up++;
    for (uint64_t end = plat_now_ns() + 20000; linger && plat_now_ns() < end;) plat_pause();
}

typedef void *VkCommandBuffer;
typedef struct PlatThread PlatThread;
static void vk_frame_thread(void) {}
static _Noreturn void rt_fatal(const char *fmt, ...) { puts(fmt); exit(2); }
enum { R_PAD, R_Dispatch = 100, R_DrawIndirectCount, R_DrawMesh, R_SLOW, R_WORK, R_DATA };
static int rec_diff_on, rec_slots_on;
static void rec_diff_packet(uint32_t op, uint64_t *p, uint32_t n, int draw, uint64_t *a, uint64_t *b, uint32_t *z,
                            int nz) {
    (void)op, (void)p, (void)n, (void)draw, (void)a, (void)b, (void)z, (void)nz;
}
static void rec_slot_note(uint32_t op, uint64_t *p, uint32_t n) { (void)op, (void)p, (void)n; }
#include "ring.inc"
#include "sides.inc"
static int passed(void) { return tail == head; }

static volatile uint64_t made, wrong;   // data packets made; those out of order or not whole, and drains that left some
static uint64_t made_here;              // of them, those the producer made itself
static _Thread_local int producer;
static volatile uint64_t begun, asked;  // R_SLOW and R_WORK packets the recorder is at or past; those put
static void exec_packet(uint32_t op, void *p) {
    uint64_t *a = p;
    begun += (op == R_SLOW || op == R_WORK) && !producer;
    if (op == R_SLOW) {   // argument: ms the recorder is away, asleep as when it has no processor; under 0, us it works
        int64_t v = (int64_t)a[0];
        if (v > 0) sleep_ms((int)v);
        for (uint64_t end = plat_now_ns() + (uint64_t)(v < 0 ? -v : 0) * 1000; v < 0 && plat_now_ns() < end;)
            plat_pause();
        return;
    }
    if (op == R_WORK) {   // argument: pauses it works for
        for (uint64_t i = 0; i < a[0]; i++) plat_pause();
        return;
    }
    if (op != R_DATA || a[0] != made || a[a[1]] != made) wrong++;   // number, index of the last word, ..., number
    made++, made_here += (uint64_t)producer;
}
static uint64_t sent;
// Work for the recorder, which is at it when this returns: the producer is left to wait for its end.
static void busy(uint32_t op, int64_t v) {
    *(int64_t *)rec_put(op, 8) = v, rec_pub(), asked++;
    while (begun != asked) plat_pause(), rec_pub();   // as the next packet's would: it may miss that nobody has the turn
}
static void slow(int64_t v) { busy(R_SLOW, v); }
static void data(uint64_t words) {   // 3 or more
    uint64_t *a = rec_put(R_DATA, 8 * words);
    a[0] = sent, a[1] = words - 1, a[words - 1] = sent, sent++;
    rec_pub();
}

int main(int argc, char **argv) {
    (void)argc;
    plat_event_init(&wake_ev, 0, 0);
    plat_event_init(&tail_ev, 0, 0);
    rec_thread = (PlatThread *)1;
    producer = 1;
    spawn(rec_main);
    if (!strcmp(argv[1], "steady")) {       // a packet every 2 us for 400 ms
        until_asleep();
        uint64_t c = recorder_cpu_ns(), t = plat_now_ns();
        for (uint64_t at = t; at < t + 400000000ull; at += 2000) {
            while (plat_now_ns() < at) plat_pause();
            data(13);
        }
        uint64_t before = made;
        rec_drain();
        printf("%d %d %d\n", (int)((recorder_cpu_ns() - c) / 1000000), (int)(100 * before / sent), (int)(100 * made_here / sent));
    } else if (!strcmp(argv[1], "few")) {   // ten packets for a recorder that sleeps, drained and then not
        until_asleep();
        for (int i = 0; i < 10; i++) data(3);
        rec_drain();
        printf("%d %d\n", (int)made, (int)made_here);
        only_called = 0;
        for (int i = 0; i < 10; i++) data(3);
        for (int i = 0; i < 500 && made != sent; i++) sleep_ms(1);
        printf("%d %d\n", (int)made, (int)made_here);
    } else if (!strcmp(argv[1], "called")) {   // a batch for a recorder that then has no processor for 400 ms
        late_ms = 400, until_asleep();
        uint64_t t = plat_now_ns();
        for (int i = 0; i < 200; i++) data(30);
        rec_drain();
        printf("%d %d %d\n", (int)((plat_now_ns() - t) / 1000000), (int)made, (int)made_here);
        sleep_ms(500);   // it has one again, too late for those: the next ones are its own
        only_called = late_ms = 0;
        for (int i = 0; i < 200; i++) data(30);
        for (int i = 0; i < 500 && made != sent; i++) sleep_ms(1);
        printf("%d %d\n", (int)made, (int)made_here);
    } else if (!strcmp(argv[1], "late")) {         // the recorder has no processor for 400 ms
        slow(400), data(3);
        uint64_t c = cpu_ns(), t = plat_now_ns();
        rec_drain();
        printf("%d %d\n", (int)((cpu_ns() - c) / 1000000), (int)((plat_now_ns() - t) / 1000000));
    } else if (!strcmp(argv[1], "full")) {  // the same, met while there is no room for a packet
        slow(400);
        uint64_t c = cpu_ns(), t = plat_now_ns();
        for (int i = 0; i < 5; i++) data(RING_WORDS / 4 - 1);
        printf("%d %d\n", (int)((cpu_ns() - c) / 1000000), (int)((plat_now_ns() - t) / 1000000));
        rec_drain();
    } else if (!strcmp(argv[1], "given")) { // 200 drains that come just as the recorder gives the turn up
        only_called = linger = 1;
        for (int i = 0, n; i < 200; i++) {
            n = given_up, data(3);
            while (given_up == n) plat_pause(), rec_pub();
            data(3), rec_drain(), wrong += made != sent;
        }
    } else if (!strcmp(argv[1], "edge")) {  // half a second of waits that end just as the producer falls asleep
        quick = 1;
        uint64_t end = plat_now_ns() + 500000000ull;
        for (uint64_t i = 0; plat_now_ns() < end; i++) busy(R_WORK, (int64_t)(i % 70)), rec_drain();
        printf("%d\n", untold);
    } else {                                // 400 waits past the polling, 20000 within it, or 5 s of each on a busy PC
        uint64_t end = plat_now_ns() + 5000000000ull;
        for (int i = 0; i < 400 && plat_now_ns() < end; i++)
            slow(-1500), data(3 + i % 7), rec_drain(), wrong += made != sent;
        end = plat_now_ns() + 5000000000ull;
        for (int i = 0; i < 20000 && plat_now_ns() < end; i++)
            data(3 + i % 90), data(5), rec_drain(), wrong += made != sent;
        printf("%d\n", untold);
    }
    printf("%llu %llu\n", (unsigned long long)(made - sent), (unsigned long long)wrong);
    return 0;
}
"""


def build(folder: Path, spin_ns: int | None = None, wake_words: int | None = None) -> Path:
    ring = srccut.between(SOURCE, "#define RING_WORDS", "static const char *const r_names")
    sides = "static uint64_t now_ns(void) { return plat_now_ns(); }\n" + srccut.between(
        SOURCE, "// ---- consumer", "int rec_suspend(void)"
    )
    if spin_ns is not None:
        assert sides.count("TAIL_SPIN_NS 300000ull") == 1
        sides = sides.replace("TAIL_SPIN_NS 300000ull", f"TAIL_SPIN_NS {spin_ns}ull")
    if wake_words is not None:
        assert sides.count("WAKE_WORDS 4096") == 1
        sides = sides.replace("WAKE_WORDS 4096", f"WAKE_WORDS {wake_words}")
    gives = "        __atomic_store_n(&turn, NOBODY, __ATOMIC_SEQ_CST);\n        // Until the producer calls it"
    assert sides.count(gives) == 1
    sides = sides.replace(gives, "        gives_up();\n" + gives)
    return srccut.build(folder, HARNESS, {"ring.inc": ring, "sides.inc": sides},
                        flags=("-std=gnu11", *(() if os.name == "nt" else ("-pthread",))))  # fmt: skip


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("vk_rec"))


@pytest.fixture(scope="module")
def awake(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Told of every packet, so that it is at work at each drain: the waits of the producer."""
    return build(tmp_path_factory.mktemp("vk_rec"), wake_words=1)


def run(exe: Path, how: str) -> list[list[int]]:
    r = srccut.run(exe, how)
    assert r.returncode == 0, r.stdout + r.stderr
    return [[int(x) for x in line.split()] for line in r.stdout.splitlines()]


def test_the_recorder_sleeps_until_there_is_a_batch(exe: Path) -> None:
    (cpu, beside, here), left = run(exe, "steady")
    assert left == [0, 0]
    assert cpu < 130, f"{cpu} ms of processor in 400 ms, for packets that take none"
    # it works beside the producer, which is left with the last few
    assert beside >= 90 and here <= 10, f"{beside} % made before the drain, {here} % by the producer"


def test_what_is_left_is_made_at_once_or_soon(exe: Path) -> None:
    drained, alone, left = run(exe, "few")
    assert drained == [10, 10], "the producer waited for a recorder that slept"
    assert alone == [20, 10], "packets below a batch were left there"
    assert left == [0, 0]


def test_a_recorder_without_a_processor_is_not_waited_for(exe: Path) -> None:
    (waited, drained, here), after, left = run(exe, "called")
    assert [drained, here] == [200, 200]
    assert waited < 300, f"{waited} ms for a recorder that was called and had not begun"
    assert after == [400, here], "it did not work again once it had a processor"
    assert left == [0, 0]


def test_a_drain_as_the_recorder_falls_asleep_is_seen(awake: Path) -> None:
    assert run(awake, "given") == [[0, 0]]


@pytest.mark.parametrize("how", ["late", "full"])
def test_the_producer_sleeps_while_the_recorder_is_away(awake: Path, how: str) -> None:
    (cpu, waited), left = run(awake, how)
    assert waited >= 300, "the recorder was not late: nothing was tested"
    assert cpu < 120, f"{cpu} ms of processor for a wait of {waited}"
    assert left == [0, 0]


@pytest.mark.parametrize("wake_words", [1, 40, 4096])
def test_packets_are_whole_and_in_order(tmp_path: Path, wake_words: int) -> None:
    (untold,), left = run(build(tmp_path, wake_words=wake_words), "many")
    assert left == [0, 0]
    assert untold < 8, f"{untold} timeouts with the recorder already past the packets waited for (400 waits)"


def test_a_wait_that_ends_as_the_producer_falls_asleep_is_told(tmp_path: Path) -> None:
    # asleep after 0.4 us, against 0 to 1 us of work
    (untold,), left = run(build(tmp_path, spin_ns=400, wake_words=1), "edge")
    assert left == [0, 0]
    assert untold < 8, f"{untold} wakes missed in half a second"
