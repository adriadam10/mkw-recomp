"""Which gamepads are players when Steam reads some controllers itself (runtime/input/pad_seats.h, input.c scan_pads).

- pad_seats, pad_joins: the rules, for a game Steam starts and one started from the desktop.
- scan_pads and waits_update, cut from the real source over a stand-in for SDL: a controller turned on after the game is
  one player, not two; its virtual gamepad takes its seat, before a friend's; two of one type; Steam showing none.
- steam_reveal, steam_hide: Steam's list longer than the 64 types kept before (20 of 31 players' logs), its repeats, and
  the log line of a list cut at the limit.

Usage: uv run pytest tests/runtime/input/test_pad_seats.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

RULES = r"""
#include <stdio.h>
#include "pad_seats.h"
static void show(const PadInfo *in, int n, int steam, int missing) {
    uint8_t w[PAD_SEATS_MAX];
    pad_seats(in, n, steam, missing, w);
    printf("%d:", pad_seats_short(in, n));
    for (int i = 0; i < n; i++) putchar("PWH"[w[i]]);
    putchar(' ');
}
static int joins(uint64_t at, uint64_t other, uint64_t now) {
    PadPress p = {0};
    pad_press(&p, 0, 1), pad_press(&p, 1, at);
    return pad_joins(&p, other, now);
}
int main(void) {
    PadInfo virt = {.vendor = STEAM_VENDOR, .product = STEAM_VIRTUAL, .virt = 1}, own = {.vendor = 0x45e}, hid = {.vendor = 0x45e, .hidden = 1};
    show((PadInfo[]){virt, hid}, 2, 1, 0);
    show((PadInfo[]){virt, hid, own}, 3, 1, 0);
    show((PadInfo[]){virt, hid, hid}, 3, 1, 0);
    show((PadInfo[]){virt, hid, hid}, 3, 1, 1);
    show((PadInfo[]){virt, own}, 2, 0, 0);
    puts("");
    const uint64_t ms = 1000000, t = 10000 * ms;
    printf("%d%d", joins(t, 0, t + 100 * ms), joins(t, 0, t + 150 * ms));                          // too early to tell; alone
    printf("%d%d", joins(t, t + 20 * ms, t + 200 * ms), joins(t, t - 20 * ms, t + 200 * ms));      // a copy, either order
    printf("%d", joins(t, t - 900 * ms, t + 200 * ms));                                            // another player's
    PadPress held = {0};
    pad_press(&held, 1, t);                                                                        // held when it was opened
    printf("%d\n", pad_joins(&held, 0, t + 900 * ms));
    return 0;
}
"""

SCAN = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pad_seats.h"
typedef uint32_t SDL_JoystickID;
typedef struct { SDL_JoystickID id; int listed, open; uint16_t v, d, fv, fd; uint32_t held; } SDL_Gamepad;
typedef int SDL_GamepadButton;
enum { SDL_GAMEPAD_BUTTON_GUIDE = 5, SDL_GAMEPAD_BUTTON_DPAD_RIGHT = 14 };
enum { INPUT_MAX_PLAYERS = 8 };
static SDL_Gamepad dev[8];   // id 1-8, in SDL's order
static SDL_JoystickID *SDL_GetGamepads(int *n) {
    SDL_JoystickID *r = malloc(sizeof *r * 8);
    *n = 0;
    for (int i = 0; i < 8; i++) if (dev[i].listed) r[(*n)++] = dev[i].id;
    return r;
}
#define SDL_free free
static int SDL_GamepadConnected(SDL_Gamepad *g) { return g->listed; }
static SDL_JoystickID SDL_GetGamepadID(SDL_Gamepad *g) { return g->id; }
static SDL_Gamepad *SDL_OpenGamepad(SDL_JoystickID id) { dev[id - 1].open++; return &dev[id - 1]; }
static void SDL_CloseGamepad(SDL_Gamepad *g) { if (g->open-- < 1) abort(); }
static const char *SDL_GetGamepadName(SDL_Gamepad *g) { (void)g; return ""; }
static uint16_t SDL_GetGamepadVendorForID(SDL_JoystickID id) { return dev[id - 1].fv ? dev[id - 1].fv : dev[id - 1].v; }
static uint16_t SDL_GetGamepadProductForID(SDL_JoystickID id) { return dev[id - 1].fd ? dev[id - 1].fd : dev[id - 1].d; }
static int SDL_GetGamepadButton(SDL_Gamepad *g, int b) { return g->held >> b & 1; }
static void raw_ids(SDL_JoystickID id, uint16_t *v, uint16_t *d) { *v = dev[id - 1].v, *d = dev[id - 1].d; }
static int steam = 1;
static int steam_env(void) { return steam; }
static SDL_Gamepad *pad, *extra[INPUT_MAX_PLAYERS];
static int extra_rumble[INPUT_MAX_PLAYERS], sensor_ok[INPUT_MAX_PLAYERS];
static SDL_JoystickID sensor_pad[INPUT_MAX_PLAYERS];
static uint64_t t = 1000000000;
static uint64_t plat_now_ns(void) { return t; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static int cuts;   // log lines about a list cut at the limit
static void rt_log(const char *f, ...) { cuts += strstr(f, "left out") != NULL; }
static char list[16384];   // Steam's variable
#define getenv(k) (strcmp(k, "SDL_GAMECONTROLLER_IGNORE_DEVICES") ? NULL : list)
#define SDL_HINT_GAMECONTROLLER_IGNORE_DEVICES ""
#define SDL_HINT_OVERRIDE 0
#define SDL_SetHintWithPriority(k, v, p) ((void)0)
static void pad_adopt(void) {}
static void pad_lost(void) {}
static void extra_adopt(int p) { (void)p; }
static void shake_pad_lost(int p) { (void)p; }
static void renhdrum_attach(SDL_Gamepad *g) { (void)g; }
static void renhdrum_detach(SDL_Gamepad *g) { (void)g; }
static void input_wheel_map(void) {}
static void pad_p2_follow(void) {}
#include "list.inc"
#include "ids.inc"
#include "seats.inc"
static void pads_trade(int a, int b) { SDL_Gamepad *g = *pad_slot(a); *pad_slot(a) = *pad_slot(b), *pad_slot(b) = g; }

static void on(int id, uint16_t v, uint16_t d, uint16_t fv, uint16_t fd) { dev[id - 1] = (SDL_Gamepad){id, 1, dev[id - 1].open, v, d, fv, fd, 0}; }
static void run(int ms) {
    for (int k = 0; k < ms; k += 10) {
        t += 10000000;
        if (!(k % 1000)) scan_pads();
        waits_update(t);
    }
}
static void press(int a, int b) {
    dev[a - 1].held = 1; if (b) dev[b - 1].held = 1;
    run(300);
    dev[a - 1].held = 0; if (b) dev[b - 1].held = 0;
    run(300);
}
static void seats(const char *what) {
    printf("%s", what);
    for (int p = 0; p < 4; p++) printf(" %u", *pad_slot(p) ? SDL_GetGamepadID(*pad_slot(p)) : 0);
    puts("");
}
static void types(int n) {   // n types of no controller here, each one twice
    for (int i = 0, at = 0; i < n * 2; i++) at += sprintf(list + at, "%s0x1234/0x%04x", i ? "," : "", i / 2 + 1);
}
#define VIRT 0x28de, 0x11ff
#define XBOX 0x045e, 0x0b12
#define SONY 0x054c, 0x0ce6
int main(int argc, char **argv) {
    (void)argc;
    switch (atoi(argv[1])) {
    case 0:   // the friend's DualSense turned on after player 1's Xbox pad, then a third one
        steam_hidden[0][0] = 0x045e, steam_hidden[0][1] = 0x0b12, steam_hidden_n = 1;
        on(1, VIRT, XBOX), on(2, XBOX, 0, 0), run(1000), seats("start");
        on(3, SONY, 0, 0), run(1000), seats("itself first");
        on(4, VIRT, 0, 0), run(1000), seats("its copy, not told whose");
        on(4, VIRT, SONY), run(1000), seats("told");
        on(5, XBOX, 0, 0), on(6, VIRT, XBOX), run(1000), seats("a third");
        break;
    case 1:   // no controller when the game started: no list at all
        on(1, XBOX, 0, 0), run(1000), on(2, VIRT, XBOX), run(1000), seats("first");
        on(3, XBOX, 0, 0), run(1000), seats("a second of its type");
        on(4, VIRT, XBOX), run(1000), seats("and its copy");
        dev[0].listed = dev[1].listed = 0, run(1000), seats("the first turned off");
        on(7, XBOX, 0, 0), on(8, VIRT, XBOX), run(1000), seats("and on again");
        break;
    case 2:   // Steam hides a controller and plays for none
        steam_hidden[0][0] = 0x045e, steam_hidden[0][1] = 0x0b12, steam_hidden_n = 1;
        on(1, XBOX, 0, 0), run(1000), press(1, 0), seats("too soon");
        run(5000), press(1, 0), seats("its button");
        on(2, VIRT, XBOX), run(1000), seats("Steam plays for it after all");
        break;
    case 3:   // from the desktop: a controller and its copy, then one only Steam reads
        steam = 0;
        on(1, VIRT, 0, 0), on(2, XBOX, 0, 0), run(1000), seats("start");
        press(1, 2), press(2, 1), seats("a copy's press");
        on(3, VIRT, 0, 0), run(1000), press(3, 0), seats("its own press");
        break;
    case 4:   // a list of more than 64 types: its last one is hidden, and one turned on later is learned
        types(100), strcat(list, ",0x045e/0x0b12"), steam_reveal();
        printf("types %d cut %d\n", steam_hidden_n, cuts);
        on(1, VIRT, XBOX), on(2, XBOX, 0, 0), run(1000), seats("the last of the list");
        on(3, SONY, 0, 0), run(1000), on(4, VIRT, SONY), run(1000), seats("one turned on later");
        break;
    case 5:   // the list at our limit, then past it: said once
        types(STEAM_HIDDEN_MAX), steam_reveal();
        printf("full %d cut %d\n", steam_hidden_n == STEAM_HIDDEN_MAX, cuts);
        steam_hidden_n = 0, types(STEAM_HIDDEN_MAX + 9), steam_reveal();
        printf("full %d cut %d\n", steam_hidden_n == STEAM_HIDDEN_MAX, cuts);
        on(1, VIRT, XBOX), run(2000);
        printf("full %d cut %d\n", steam_hidden_n == STEAM_HIDDEN_MAX, cuts);
        break;
    }
    int open = 0, seated = 0;
    for (int i = 0; i < 8; i++) open += dev[i].open;
    for (int p = 0; p < 8; p++) seated += *pad_slot(p) != NULL;
    for (int i = 0; i < PAD_SEATS_MAX; i++) seated += waits[i].g != NULL;
    printf("%s\n", open == seated ? "every open one closed" : "LEAK");
    return 0;
}
"""


def test_the_rules(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, RULES, {"pad_seats.h": (ROOT / "runtime/input/pad_seats.h").read_text()})
    waits = "1:PWW" if sys.platform == "linux" else "1:PHH"
    assert srccut.run(exe).stdout.split("\n") == [f"0:PH 0:PHP 1:PHH {waits} -1:WP ".replace("-1", "0"), "010010", ""]


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux tells Steam's virtual gamepads by their ids")
@pytest.mark.parametrize(
    ("case", "want"),
    [
        (0, ["start 1 0 0 0", "itself first 1 3 0 0", "its copy, not told whose 1 3 4 0", "told 1 4 0 0", "a third 1 4 6 0"]),
        (1, ["first 2 0 0 0", "a second of its type 2 0 0 0", "and its copy 2 4 0 0", "the first turned off 0 4 0 0",
             "and on again 8 4 0 0"]),
        (2, ["too soon 0 0 0 0", "its button 1 0 0 0", "Steam plays for it after all 2 0 0 0"]),
        (3, ["start 2 0 0 0", "a copy's press 2 0 0 0", "its own press 2 3 0 0"]),
        (4, ["types 101 cut 0", "the last of the list 1 0 0 0", "one turned on later 1 4 0 0"]),
        (5, ["full 1 cut 0", "full 1 cut 1", "full 1 cut 1"]),
    ],
)
def test_one_controller_is_one_player(tmp_path: Path, case: int, want: list[str]) -> None:
    cuts = {
        "pad_seats.h": (ROOT / "runtime/input/pad_seats.h").read_text(),
        "list.inc": srccut.between(SOURCE, "enum { STEAM_HIDDEN_MAX", "static SDL_Gamepad *motion_extra;")
        + "".join(srccut.function(SOURCE, h) for h in ("static int steam_hidden_type(", "static int steam_hide(", "static void steam_reveal(")),
        "ids.inc": "".join(srccut.function(SOURCE, f"static int {f}(") for f in ("pad_is_open", "steam_hidden_id", "steam_virtual")),
        "seats.inc": srccut.between(SOURCE, "// Under lock: the open gamepads that are no player's yet", "// Player 1's new gamepad: its rumble"),
    }
    out = srccut.run(srccut.build(tmp_path, SCAN, cuts), str(case))
    assert out.stdout.splitlines() == [*want, "every open one closed"], out.stderr
