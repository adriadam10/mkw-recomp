"""Which player each controller gets (runtime/input/input.c scan_pads), cut from the real source over a scripted SDL: the
joysticks of vJoy, which SDL lists among the real controllers, come after them, and give their player to a controller
turned on later unless somebody pressed them or moved them in the menu (#1553).

Usage: uv run pytest tests/runtime/input/test_input_seats.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int SDL_JoystickID;
typedef struct { char name; int id, gone, taken; } SDL_Gamepad;
enum { INPUT_MAX_PLAYERS = 8 };
static SDL_Gamepad all[32], *pad, *extra[INPUT_MAX_PLAYERS];
static int listed[32], nlisted, sensor_pad[INPUT_MAX_PLAYERS], sensor_ok[INPUT_MAX_PLAYERS], extra_rumble[INPUT_MAX_PLAYERS];
static SDL_JoystickID *SDL_GetGamepads(int *n) {
    int *ids = malloc(sizeof listed);
    memcpy(ids, listed, sizeof listed);
    *n = nlisted;
    return ids;
}
static void SDL_free(void *p) { free(p); }
static SDL_Gamepad *SDL_OpenGamepad(int id) { return &all[id]; }
static void SDL_CloseGamepad(SDL_Gamepad *g) { (void)g; }
static bool SDL_GamepadConnected(SDL_Gamepad *g) { return !g->gone; }
static int SDL_GetGamepadID(SDL_Gamepad *g) { return g->id; }
static const char *SDL_GetGamepadName(SDL_Gamepad *g) { (void)g; return ""; }
static SDL_Gamepad *SDL_GetGamepadProperties(SDL_Gamepad *g) { return g; }
static bool SDL_GetBooleanProperty(SDL_Gamepad *g, const char *k, bool d) { (void)k, (void)d; return g->taken; }
static void SDL_SetBooleanProperty(SDL_Gamepad *g, const char *k, bool v) { (void)k; g->taken = v; }
static void SDL_RumbleGamepad(SDL_Gamepad *g, int a, int b, int c) { (void)g, (void)a, (void)b, (void)c; }
static void SDL_RumbleGamepadTriggers(SDL_Gamepad *g, int a, int b, int c) { (void)g, (void)a, (void)b, (void)c; }
static void raw_ids(int id, uint16_t *v, uint16_t *p) {   // a lower case name: vJoy's
    int fed = all[id].name >= 'a';
    *v = fed ? 0x1234 : 0x054c, *p = fed ? 0xbead : 0x05c4;
}
static int steam_hidden_id(int id) { (void)id; return 0; }
static const char *cfg_get(const char *k) { return getenv(k); }
static void renhdrum_attach(void *g) { (void)g; }
static void renhdrum_detach(void *g) { (void)g; }
static void shake_pad_lost(int p) { (void)p; }
static void input_wheel_map(void) {}
static void pad_p2_follow(void) {}
static void pad_adopt(void) {}
static void pad_lost(void) {}
static void extra_adopt(int p) { (void)p; }
static void labels_set(int p, SDL_Gamepad *g) { (void)p, (void)g; }
static void rt_log(const char *f, ...) { (void)f; }
static SDL_Gamepad **pad_slot(int p) { return p ? &extra[p] : &pad; }
static void pads_trade(int a, int b);
#include "seats.inc"

// Each argument: +X connected, -X gone, !X pressed, then a scan; the players at the end
int main(int argc, char **argv) {
    for (int a = 1; a < argc; a++) {
        for (const char *s = argv[a]; *s; s += 2) {
            int id = s[1] - 'A' < 26 ? s[1] - 'A' : 26 + s[1] - 'a';
            SDL_Gamepad *g = &all[id];
            if (*s == '+') *g = (SDL_Gamepad){s[1], id, 0, 0}, listed[nlisted++] = id;
            else if (*s == '!') pad_taken(g);
            else {
                g->gone = 1;
                for (int i = 0; i < nlisted; i++)
                    if (listed[i] == id) listed[i--] = listed[--nlisted];
            }
        }
        scan_pads();
    }
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) putchar(*pad_slot(p) ? (*pad_slot(p))->name : '.');
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = "\n".join(
        ['#define PAD_TAKEN "mkw.taken"']
        + [srccut.function(SOURCE, f) for f in (
            "static int pad_is_open(", "static int pad_feeder(", "static int pad_idle_feeder(", "static void pad_taken(",
            "static void pads_trade(int a, int b) {", "static void scan_pads(")]
    )  # fmt: skip
    return srccut.build(tmp_path_factory.mktemp("seats"), HARNESS, {"seats.inc": cuts})


@pytest.mark.parametrize(
    "steps,players",
    [
        (["+A+B+C"], "ABC....."),  # the order SDL lists them in
        (["+a+A+b+B"], "ABab...."),  # vJoy's last
        (["+A+B+a+b", "+C"], "ABCba..."),  # #1553: the third controller comes later
        (["+A+B+a+b", "+C+D"], "ABCDab.."),
        (["+a", "+A"], "Aa......"),
        (["+a", "!a", "+A"], "aA......"),  # somebody plays with it: a wheel through vJoy
        (["+A+a", "!a+B"], "AaB....."),
        (["+A+B+a", "-B", "+B"], "ABa....."),  # its own player again
        (["+A+a", "-A", "+B"], "Ba......"),
    ],
)
def test_who_plays_with_each_controller(exe: Path, steps: list[str], players: str) -> None:
    r = srccut.run(exe, *steps)
    assert r.returncode == 0, r.stderr
    assert r.stdout == players


def test_with_player_1_on_the_keyboard(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MKW_PAD_P2", "1")
    assert srccut.run(exe, "+a", "+A").stdout == ".Aa....."
