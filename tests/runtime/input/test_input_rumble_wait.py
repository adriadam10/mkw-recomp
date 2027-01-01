"""The gamepads' thread and the polls that ask it for a sample while it sends rumble (runtime/input/input.c
snap_publish_locked, pads_main, snap_fresh_locked), cut from the real source and run with real threads against a gamepad
driver that keeps the rumble call until it is told to answer (InputPlumber's virtual gamepad on Linux):

- MKW_RUMBLE_NOWAIT=1: a poll in that time goes on at once with the last sample, also one that was already waiting when
  the thread began to send, and the thread reads a new sample for it as soon as the driver answers;
- if the driver keeps the call for 100 ms the polls warn once per upload, while the driver is still holding it.
- MKW_RUMBLE_NOWAIT=0: it waits SNAP_WAIT_MS and goes on with the same sample, as before;
- without rumble a poll gets a sample made after it asked, with either.

Usage: uv run pytest tests/runtime/input/test_input_rumble_wait.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/input/input.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
#define plat_mutex_lock pthread_mutex_lock
#define plat_mutex_unlock pthread_mutex_unlock
#define plat_cond_signal pthread_cond_signal
#define plat_cond_broadcast pthread_cond_broadcast
#define PLAT_PRIO_HIGHEST 0
#define plat_thread_priority(p) ((void)0)
#define plat_inc32(p) (++*(p))
#define rt_log(...) do { \
    int held = __atomic_load_n(&sending_now, __ATOMIC_ACQUIRE); \
    if (held) { if (pthread_mutex_trylock(&snap_lock)) abort(); plat_mutex_unlock(&snap_lock); } \
    fprintf(stderr, "%s ", held ? "sending" : "answered"); \
    fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); \
} while (0)
#define RT_KNOB_ON(m) (m)
#define INPUT_MAX_PLAYERS 2
#define DS5_EFFECTS 4
static int rt_knob(const char *n, const char *d) { (void)n; const char *e = getenv("MKW_RUMBLE_NOWAIT"); return atoi(e ? e : d); }
static __thread uint64_t poll_time;
static uint64_t plat_now_ns(void) {
    if (poll_time) return poll_time;
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
static __thread int polling;
static int timeouts;   // of the polls' waits
static int sending_now, answer;   // the driver: in the call, may return
// A poll's wait runs out only while the driver keeps the rumble call: otherwise the thread does answer, later than
// SNAP_WAIT_MS when the processors are busy, which is not what is asked here.
static void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, uint32_t ms) {
    if (polling && !__atomic_load_n(&sending_now, __ATOMIC_ACQUIRE)) { pthread_cond_wait(c, m); return; }
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_nsec += (long)(ms % 1000) * 1000000, t.tv_sec += ms / 1000 + t.tv_nsec / 1000000000, t.tv_nsec %= 1000000000;
    if (pthread_cond_timedwait(c, m, &t) == ETIMEDOUT && polling) timeouts++;
}
typedef struct { uint8_t on, rumble; int seq; } PadSnap;
typedef struct { int dummy; } SDL_Gamepad;
static SDL_Gamepad the_pad, *pad = &the_pad, *extra[INPUT_MAX_PLAYERS];
static PlatMutex lock = PLAT_MUTEX_INIT;
static uint8_t force_out[DS5_EFFECTS];
static int force_new, pad_ds5, pads_stop, samples;
static void pads_update(void) {}
static void SDL_SendGamepadEffect(SDL_Gamepad *g, const void *d, int n) { (void)g, (void)d, (void)n; }
static void SDL_RumbleGamepad(SDL_Gamepad *g, uint16_t l, uint16_t h, uint32_t ms) {
    (void)g, (void)l, (void)h, (void)ms;
    __atomic_store_n(&sending_now, 1, __ATOMIC_RELEASE);
    while (!__atomic_load_n(&answer, __ATOMIC_ACQUIRE)) usleep(100);
    __atomic_store_n(&answer, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&sending_now, 0, __ATOMIC_RELEASE);
}
static void SDL_RumbleGamepadTriggers(SDL_Gamepad *g, uint16_t l, uint16_t h, uint32_t ms) { (void)g, (void)l, (void)h, (void)ms; }
static void snap_publish_locked(uint64_t want);
static void snap_collect(PadSnap out[INPUT_MAX_PLAYERS]) { memset(out, 0, sizeof(PadSnap) * INPUT_MAX_PLAYERS); out[0].on = out[0].rumble = 1, out[0].seq = ++samples; }
#include "snap.inc"
static int poll(unsigned age_ms) {   // set the age only for a poll that will not wait on the clock
    polling = 1;
    plat_mutex_lock(&snap_lock);
    if (age_ms) poll_time = snap_at + age_ms * 1000000ull;
    snap_fresh_locked();
    poll_time = 0;
    int s = snap[0].seq;
    plat_mutex_unlock(&snap_lock);
    return s;
}
static void rumble(void) {
    plat_mutex_lock(&snap_lock);
    rumble_q[0] = (RumbleReq){1, 1, 50, 1}, rumble_waiting = 1;
    plat_cond_signal(&snap_req);
    plat_mutex_unlock(&snap_lock);
}
static int have(void) { plat_mutex_lock(&snap_lock); int s = snap[0].seq; plat_mutex_unlock(&snap_lock); return s; }
static void *run(void *a) { pads_main(a); return NULL; }
int main(void) {
    pthread_t t;
    pthread_create(&t, NULL, run, NULL);
    int a = poll(0);
    usleep(1000);   // past SNAP_REUSE_NS
    int b = poll(0);
    printf("plain newer %d timeouts %d\n", b > a, timeouts);
    int nowait = rumble_nowait();
    for (int i = 0; i < 2; i++) {
        int t0 = timeouts;
        rumble();
        while (!__atomic_load_n(&sending_now, __ATOMIC_ACQUIRE)) usleep(100);
        usleep(1000);
        int last = have(), c = poll(nowait ? 8 : 0);
        int d = poll(nowait ? 99 : 0);
        if (nowait && (poll(100) != last || poll(200) != last)) return 1;
        printf("sending same %d %d timeouts %d\n", c == last, d == last, timeouts - t0);
        __atomic_store_n(&answer, 1, __ATOMIC_RELEASE);
        int n = 0;
        while (have() == last && n < 20000) usleep(100), n++;
        printf("answered: a new sample %d sending %d\n", have() > last, snap_sending);
        usleep(1000);
        int before = have(), t1 = timeouts, e = poll(0);
        printf("after newer %d timeouts %d\n", e > before, timeouts - t1);
    }
    plat_mutex_lock(&snap_lock);
    pads_stop = 1;
    plat_cond_signal(&snap_req);
    plat_mutex_unlock(&snap_lock);
    pthread_join(t, NULL);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if os.name == "nt":
        pytest.skip("pthreads")
    cut = srccut.between(SOURCE, "enum { SNAP_WAIT_MS", "// Under lock, state 1: every open gamepad") + "".join(
        srccut.function(SOURCE, f)
        for f in (
            "static void snap_publish_locked(uint64_t want) {",
            "static void pads_main(void *arg) {",
            "static void snap_fresh_locked(",
        )  # fmt: skip
    )
    flags = ("-std=gnu11", "-O1", "-Wall", "-pthread")
    return srccut.build(tmp_path_factory.mktemp("rumble"), HARNESS, {"snap.inc": cut}, flags=flags)


@pytest.mark.parametrize(("nowait", "timeouts"), [("1", 0), ("0", 1)])
def test_a_poll_while_rumble_is_sent(exe: Path, nowait: str, timeouts: int) -> None:
    # 0: the first poll waits SNAP_WAIT_MS out, the second does not wait (the thread is known to be held)
    r = subprocess.run(
        [str(exe)], capture_output=True, text=True, timeout=60, env=os.environ | {"MKW_RUMBLE_NOWAIT": nowait}
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["plain newer 1 timeouts 0"] + 2 * [
        f"sending same 1 1 timeouts {timeouts}",
        "answered: a new sample 1 sending 0",
        "after newer 1 timeouts 0",
    ], r.stderr
    lines = r.stderr.splitlines()
    assert len(lines) == 2, lines
    for line in lines:
        if nowait == "1":
            assert "sending input: the gamepads were not read for 100 ms" in line and "rumble" in line
        else:
            assert line.startswith("answered input: the gamepads were not read for ")
