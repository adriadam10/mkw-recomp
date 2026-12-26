"""The gamepad reading of runtime/input/input.c that decides without SDL devices, cut from the real source:

- gate: after a menu, text entry or plugin overlay closes, only the buttons held at the first poll stay ignored, each
  until it is let go (#582: a stuck button or drifting stick kept every control dead after the menu closed).
- gates: each player gets their input back by themselves, also when the game reads no other player (22/12/2026: only a
  poll of player 1 ended the wait, and a race reads only the controllers that play).
- input_pads_trade: when the game has two players trade controllers, the gamepads trade; not with one of them missing,
  with MKW_PAD_P2 or, with several people playing, while player 1 is on the keyboard.
- shortcut_once: one controller seen as two players (Steam Input, DS4Windows) opens the menu once, not open and shut.
- dead_zone_for / dead_zone_get: an Xbox controller gets Microsoft's dead zones (7849 and 8689 of 32767) unless the
  player set one (7e184017), Steam's virtual pad the default, a set value clamped to 0-40 % and read live.
- trigger_on: how far a trigger is pulled to be ZL or ZR: 16384 of 32767 by default as it always was, MKW_TRIGGER_THRESHOLD
  in % read live and held to 1-95.
- stick: a round dead zone with the tilt past it rescaled to the whole range, y flipped to the game's.
- stick_bits: the stick directions as buttons past half tilt.

Usage: uv run pytest tests/runtime/input/test_input.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { STICK_MAX = 32767, STICK_DIR = 16384 };
enum { B_SL_LEFT = 16, B_SL_UP, B_SL_RIGHT, B_SL_DOWN, B_SR_LEFT, B_SR_UP, B_SR_RIGHT, B_SR_DOWN };
typedef int SDL_GamepadType;
enum { SDL_GAMEPAD_TYPE_STANDARD = 1, SDL_GAMEPAD_TYPE_XBOX360, SDL_GAMEPAD_TYPE_XBOXONE, SDL_GAMEPAD_TYPE_PS5 };
typedef struct { SDL_GamepadType type; uint16_t vendor; } SDL_Gamepad;
static SDL_GamepadType SDL_GetGamepadType(SDL_Gamepad *g) { return g->type; }
static uint16_t SDL_GetGamepadVendor(SDL_Gamepad *g) { return g->vendor; }
static const char *set_dz;
static unsigned version = 1;
static const char *cfg_get(const char *k) { (void)k; return set_dz; }
static double set_trigger = 50;
static double cfg_double(const char *k) { return strstr(k, "TRIGGER") ? set_trigger : set_dz ? atof(set_dz) : 8; }
static unsigned cfg_version(void) { return version; }
static int32_t plat_cas32(volatile int32_t *p, int32_t want, int32_t old) {   // the value before
    int32_t was = *p;
    if (was == old) *p = want;
    return was;
}

static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
enum { INPUT_MAX_PLAYERS = 8 };
static volatile int32_t g_block[INPUT_MAX_PLAYERS], g_menu[INPUT_MAX_PLAYERS], g_plugin[INPUT_MAX_PLAYERS];

enum { INPUT_DEVICE_KEYBOARD = 1, INPUT_DEVICE_PAD = 2 };
static volatile int32_t last_device;
static int lock, state = 1, pads_thread, p2_on;
static SDL_Gamepad *slots[INPUT_MAX_PLAYERS];
static SDL_Gamepad **pad_slot(int p) { return &slots[p]; }
static int pad_first(void) { return p2_on; }
static void pads_trade(int a, int b) { SDL_Gamepad *g = slots[a]; slots[a] = slots[b], slots[b] = g; }
static void snap_publish_locked(uint64_t want) { (void)want; }
static void plat_mutex_lock(int *l) { assert(!*l), *l = 1; }
static void plat_mutex_unlock(int *l) { assert(*l), *l = 0; }

static float dead_zone = -1;
static unsigned dead_zone_seen;
#include "dead_zone.inc"
#include "stick.inc"
#include "stick_bits.inc"
#include "gate.inc"
#include "block_set.inc"
#include "trade.inc"
#include "twin.inc"

#define NEAR(a, b) (fabsf((a) - (b)) < 1e-4f)

static void dead_zones(void) {
    SDL_Gamepad xbox = {SDL_GAMEPAD_TYPE_XBOXONE, 0x045e}, steam = {SDL_GAMEPAD_TYPE_XBOX360, 0x28de};
    SDL_Gamepad ps5 = {SDL_GAMEPAD_TYPE_PS5, 0x054c};
    assert(NEAR(dead_zone_for(&xbox, 0), 7849 / 32767.f) && NEAR(dead_zone_for(&xbox, 1), 8689 / 32767.f));
    assert(NEAR(dead_zone_for(&steam, 0), 0.08f));   // Steam Input applied its own already
    assert(NEAR(dead_zone_for(&ps5, 1), 0.08f));
    set_dz = "15", version++;
    assert(NEAR(dead_zone_for(&xbox, 0), 0.15f));    // the player's value wins
    set_dz = "90", version++;
    assert(NEAR(dead_zone_for(&ps5, 0), 0.4f));
    set_dz = "-3", version++;
    assert(NEAR(dead_zone_for(&ps5, 0), 0.f));
    set_dz = NULL, version++;
}

static void sticks(void) {
    int32_t o[2];
    stick(2000, -2000, 0.1f, o);
    assert(o[0] == 0 && o[1] == 0);                  // inside the round dead zone (a per-axis one let it through)
    stick(32767, 0, 0.1f, o);
    assert(o[0] == 32767 && o[1] == 0);
    stick(-32768, 0, 0.1f, o);
    assert(o[0] == -32767);
    stick(0, -32767, 0.1f, o);
    assert(o[0] == 0 && o[1] == 32767);              // SDL's y down is the game's up
    stick(4000, 0, 0.1f, o);                         // just past it: a small move, not a jump to the dead zone's edge
    assert(o[0] > 0 && o[0] < 1500);
    uint64_t b = 0;
    stick_bits(&b, -20000, 20000, B_SL_LEFT);
    assert(b == (1ull << B_SL_LEFT | 1ull << B_SL_UP));
    b = 0;
    stick_bits(&b, 16000, -16000, B_SR_LEFT);
    assert(b == 0);
}

static void one_gate(void) {
    volatile int32_t flag = 1;
    wait_t w = {0};
    uint64_t b = 0x5;
    int32_t ax[4] = {100, 200, 300, 400};
    assert(gate(&flag, &w, &b, ax) == 1);            // open: the caller zeroes all
    flag = 2;
    uint64_t stuck = 1ull << 0 | 1ull << B_SL_LEFT;  // A held when it closed, the left stick drifting left
    b = stuck;
    assert(gate(&flag, &w, &b, ax) == 0 && b == 0 && ax[0] == 0 && ax[1] == 0 && ax[2] == 300);
    b = stuck | 1ull << 1;                           // B pressed while A and the drift stay: B goes through (#582)
    ax[0] = -30000, ax[2] = 500;
    assert(gate(&flag, &w, &b, ax) == 0 && b == 1ull << 1 && ax[0] == 0 && ax[2] == 500);
    b = 1ull << B_SL_LEFT;                           // A let go, the drift stays
    assert(gate(&flag, &w, &b, ax) == 0 && b == 0 && flag == 2);
    b = 1ull << B_SL_LEFT | 1ull << 0;               // A pressed again: it counts now
    assert(gate(&flag, &w, &b, ax) == 0 && b == 1ull << 0 && flag == 2);
    b = 1ull << 0;                                   // nothing left held: the wait ends
    assert(gate(&flag, &w, &b, ax) == 0 && b == 1ull << 0 && flag == 0);
}

static void one_plays(void) {   // the game reads player 2 and nobody else
    uint64_t b = 2;
    int32_t ax[4] = {0};
    block_set(g_menu, 1);
    assert(gates(1, &b, ax) && b == 0);
    block_set(g_menu, 0);
    b = 2;
    assert(!gates(1, &b, ax) && b == 0);             // B closed the menu: not the game's
    b = 0;
    assert(!gates(1, &b, ax) && g_menu[1] == 0 && g_menu[0] == 2);
    b = 2, ax[0] = 9;
    assert(!gates(1, &b, ax) && b == 2 && ax[0] == 9);
    b = 1;
    assert(!gates(0, &b, ax) && b == 0);             // player 1's own wait goes on, for what they held
}

static void twins(void) {   // 1 the menu, 2 the overlay
    const uint64_t ms = 1000000, t = 5000 * ms;
    assert(shortcut_once(0, 1, t) == 1 && shortcut_once(2, 1, t + 3 * ms) == 0);   // one controller, two players
    assert(shortcut_once(2, 2, t + 4 * ms) == 2);                                  // the other shortcut is its own
    assert(shortcut_once(0, 1, t + 90 * ms) == 1);                                 // the same player again, fast
    assert(shortcut_once(2, 1, t + 400 * ms) == 1 && shortcut_once(0, 0, t + 401 * ms) == 0);
}

static void trades(void) {
    SDL_Gamepad one = {0}, two = {0};
    slots[0] = &one, slots[1] = &two;
    assert(input_pads_trade(0, 1, 0) && slots[0] == &two && slots[1] == &one && script_seat[0] == 1 && script_seat[1] == 0);
    assert(!input_pads_trade(0, 2, 0) && slots[0] == &two && script_seat[0] == 1);   // player 3 has none
    last_device = INPUT_DEVICE_KEYBOARD;
    assert(!input_pads_trade(1, 0, 1) && slots[0] == &two);                          // the keyboard's player changes seats
    assert(input_pads_trade(1, 0, 0) && slots[0] == &one && script_seat[0] == 0);    // alone, both are theirs
    last_device = INPUT_DEVICE_PAD;
    assert(input_pads_trade(1, 0, 1) && slots[0] == &two);
    p2_on = 1;
    assert(!input_pads_trade(0, 1, 0) && slots[0] == &two);
    p2_on = state = 0;
    assert(!input_pads_trade(0, 1, 0) && !input_pads_trade(1, 1, 0) && !input_pads_trade(-1, 1, 0) && !input_pads_trade(1, 8, 0));
}

static void triggers(void) {
    assert(trigger_on() == 16384);
    set_trigger = 10;
    assert(trigger_on() == 16384);   // the same settings version: the value read before
    version++;
    assert(trigger_on() == 3276);
    set_trigger = 100, version++;
    assert(trigger_on() < STICK_MAX);
    set_trigger = 0, version++;
    assert(trigger_on() > 0);
}

int main(void) {
    one_plays();
    trades();
    twins();
    dead_zones();
    sticks();
    one_gate();
    triggers();
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "dead_zone.inc": srccut.function(SOURCE, "static float dead_zone_get(")
        + srccut.function(SOURCE, "static float dead_zone_for(")
        + srccut.function(SOURCE, "static int trigger_on("),
        "stick.inc": srccut.function(SOURCE, "static void stick("),
        "stick_bits.inc": srccut.function(SOURCE, "static void stick_bits("),
        "gate.inc": srccut.between(SOURCE, "typedef struct { uint64_t held; int armed; } wait_t;", "void input_poll("),
        "twin.inc": srccut.between(SOURCE, "#define SHORT_TWIN_NS", "// The controller's shortcuts, any player's:"),
        "block_set.inc": srccut.function(SOURCE, "static void block_set("),
        "trade.inc": srccut.between(SOURCE, "static volatile int32_t script_seat", "static int pad_p2_on(void)")
        + srccut.function(SOURCE, "int input_pads_trade("),
    }
    return srccut.build(tmp_path_factory.mktemp("input"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_input_pieces(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
