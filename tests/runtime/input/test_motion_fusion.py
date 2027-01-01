"""The shake action's motion (runtime/input/motion_fusion.c motion_shake, discussion #1203), cut from the real source
with the real MotionState of input.h:

- a controller at rest (no gyro, or motion off: ov_input.c six_fill's rest states) becomes a live, connected sensor
  while the key is held: sample times, rising sample numbers, and an acceleration and rotation that swing both ways;
- a live sensor (a DualSense, a Switch controller) keeps what it reads, with the shake added on top;
- states older than the press stay as they were, and nothing changes with the key up.

Usage: uv run pytest tests/runtime/input/test_motion_fusion.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/motion_fusion.c"

HARNESS = r"""
#define _USE_MATH_DEFINES  // M_PI: the UCRT's math.h of a Windows host's clang leaves it out without this (MinGW has it)
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "input.h"
#include "shake.inc"

static MotionState rest(void) {
    MotionState s;
    memset(&s, 0, sizeof s);
    s.acc[2] = -1;
    return s;
}

int main(void) {
    MotionState s[48];
    // at rest, held 500 ms: every state of the last 240 ms live, connected, 5 ms apart, numbered newest first
    for (int i = 0; i < 48; i++) s[i] = rest();
    motion_shake(s, 48, 500000000, 1000000000ull);
    float lo = 0, hi = 0, glo = 0, ghi = 0;
    for (int i = 0; i < 48; i++) {
        assert(s[i].attributes & 1 && s[i].delta_ns == 5000000);
        if (i) assert(s[i].sampling == s[i - 1].sampling - 1);
        lo = fminf(lo, s[i].acc[1]), hi = fmaxf(hi, s[i].acc[1]);
        glo = fminf(glo, s[i].gyro[0]), ghi = fmaxf(ghi, s[i].gyro[0]);
        assert(s[i].acc[2] == -1);   // gravity kept
    }
    printf("acc y %.2f..%.2f G, gyro x %.2f..%.2f rev/s\n", lo, hi, glo, ghi);
    assert(lo < -2 && hi > 2 && glo < -1 && ghi > 1);
    // the next read numbers its samples higher, so the game takes them as new
    MotionState t = rest();
    motion_shake(&t, 1, 520000000, 1020000000ull);
    assert(t.sampling > s[0].sampling);
    // a live sensor: its own times and numbers stay, the shake goes on top; held 12 ms, so only 3 of 4 ms states
    MotionState live[8];
    for (int i = 0; i < 8; i++) {
        live[i] = rest();
        live[i].delta_ns = 4000000, live[i].sampling = 100 - i, live[i].attributes = 1, live[i].acc[1] = 0.5f;
    }
    motion_shake(live, 8, 12000000, 0);
    for (int i = 0; i < 8; i++) assert(live[i].sampling == 100 - i && live[i].delta_ns == 4000000);
    for (int i = 4; i < 8; i++) assert(live[i].acc[1] == 0.5f && live[i].gyro[0] == 0);   // before the press
    assert(live[0].acc[1] != 0.5f);
    // the key up: nothing changes
    MotionState u = rest();
    motion_shake(&u, 1, -1, 5);
    assert(u.attributes == 0 && u.delta_ns == 0 && u.acc[1] == 0);
    puts("ok");
    return 0;
}
"""


def test_the_shake_moves_a_resting_or_live_sensor(tmp_path: Path) -> None:
    cuts = {
        "input.h": (ROOT / "runtime/input/input.h").read_text(encoding="utf-8"),
        "shake.inc": srccut.between(SOURCE, "// The shake action (discussion #1203)", "void motion_shake(")
        + srccut.function(SOURCE, "void motion_shake(MotionState *s, int n, int64_t held_ns, uint64_t now_ns)"),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("ok")


# What the game does with a read (main+0x296ce60 in 1.9.0): the states numbered past the newest one of the last read, 16
# at most, are new; the hand shakes while the newest new state is far from 1 G, and a shake counts when it starts.
GAME = r"""
#define _USE_MATH_DEFINES
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "input.h"
#define rt_fatal(...) assert(0)
static uint64_t now_ns = 5000000000ull, from;
static uint64_t kern_now_ns(void) { return now_ns; }
int64_t input_shake_ns(int player) { (void)player; return from ? (int64_t)(now_ns - from) : -1; }
static int input_motion_enabled_(void) { return 1; }
#define input_motion_enabled input_motion_enabled_
static int six_axis_player(const uint32_t *h, const char *fn) { (void)h, (void)fn; return 0; }
static volatile int32_t six_running[INPUT_MAX_PLAYERS] = {1};
MotionFusion *motion_player(int p) { (void)p; return NULL; }
int motion_read(MotionFusion *m, MotionState *o, int n, uint64_t t) { (void)m, (void)o, (void)n, (void)t; return 0; }
#define once(...) ((void)0)
#include "shake.inc"
#include "six.inc"
static int64_t last;
static int shaking, shakes;
static void frame(void) {
    MotionState s[16];
    six_fill(s, 16, NULL, "t");
    int fresh = (int)(s[0].sampling - last);
    last = s[0].sampling;
    for (int i = fresh > 16 ? 15 : fresh - 1; i >= 0; i--) {
        int far = fabsf(sqrtf(s[i].acc[1] * s[i].acc[1] + s[i].acc[2] * s[i].acc[2]) - 1) > 0.5f;
        if (far && !shaking) shakes++;
        if (far) shaking = 20;   // 100 ms without one far from 1 G: over (each half swing crosses it)
        else if (shaking) shaking--;
    }
    now_ns += 16666667;
}
int main(void) {
    for (int press = 1; press <= 5; press++) {
        for (int i = 0; i < 60; i++) frame();
        from = now_ns;
        for (int i = 0; i < 12; i++) frame();
        from = 0;
        frame();
        printf("press %d: %d shakes\n", press, shakes);
    }
    for (int i = 0; i < 60; i++) frame();
    MotionState s[16];
    six_fill(s, 16, NULL, "t");
    printf("later: still %d, number %d\n", !shaking, (int)s[0].sampling);
    return 0;
}
"""


def test_every_press_of_the_shake_key_is_a_new_shake(tmp_path: Path) -> None:
    """#1466: on a pad without sensors the first press worked and the later ones did nothing: once the key was up the
    samples went back to number 0, and the game, which takes only higher ones, never saw the controller come to rest."""
    ov = ROOT / "runtime/sdk/ov/ov_input.c"
    text = ov.read_text(encoding="utf-8")
    cuts = {
        "input.h": (ROOT / "runtime/input/input.h").read_text(encoding="utf-8"),
        "shake.inc": srccut.between(SOURCE, "// The shake action (discussion #1203)", "void motion_shake(")
        + srccut.function(SOURCE, "void motion_shake(MotionState *s, int n, int64_t held_ns, uint64_t now_ns)"),
        "six.inc": ("#define SHAKE_REST_NS 500000000ull\n" if "SHAKE_REST_NS" in text else "")
        + srccut.function(ov, "static int six_fill("),
    }
    r = srccut.run(srccut.build(tmp_path, GAME, cuts, name="game"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [f"press {i}: {i} shakes" for i in range(1, 6)] + ["later: still 1, number 0"]
