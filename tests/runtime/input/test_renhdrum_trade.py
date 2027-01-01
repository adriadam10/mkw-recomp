"""pads_trade of runtime/input/input.c, cut from the real source: RenHDrum plays player 1's gamepad, so a trade (the
players page, or the game giving player 1's seat to the controller that starts it) takes it off the gamepad player 1 gives
up, before its motors are stopped, and puts it on the one they get. A trade between two others leaves it alone.

Usage: uv run pytest tests/runtime/input/test_renhdrum_trade.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <stdio.h>

typedef struct { const char *name; } SDL_Gamepad;
enum { INPUT_MAX_PLAYERS = 8 };
static SDL_Gamepad *pad, *extra[INPUT_MAX_PLAYERS];
static int sensor_pad[INPUT_MAX_PLAYERS], sensor_ok[INPUT_MAX_PLAYERS];
static SDL_Gamepad **pad_slot(int p) { return p ? &extra[p] : &pad; }
static void SDL_RumbleGamepad(SDL_Gamepad *g, int a, int b, int c) { (void)a, (void)b, (void)c, printf("stop-%s ", g->name); }
static void SDL_RumbleGamepadTriggers(SDL_Gamepad *g, int a, int b, int c) { (void)g, (void)a, (void)b, (void)c; }
static const char *SDL_GetGamepadName(SDL_Gamepad *g) { return g->name; }
static void renhdrum_attach(void *g) { printf("attach-%s ", ((SDL_Gamepad *)g)->name); }
static void renhdrum_detach(void *g) { printf("detach-%s ", ((SDL_Gamepad *)g)->name); }
static void shake_pad_lost(int p) { (void)p; }
static void pad_adopt(void) {}
static void pad_lost(void) {}
static void extra_adopt(int p) { (void)p; }
static void labels_set(int p, SDL_Gamepad *g) { (void)p, (void)g; }
static void rt_log(const char *f, ...) { (void)f; }
#include "trade.inc"

int main(void) {
    SDL_Gamepad a = {"a"}, b = {"b"}, c = {"c"};
    pad = &a, extra[1] = &b;
    pads_trade(0, 1);
    puts("");
    pads_trade(2, 0);   // player 3 has none: player 1 is left without
    puts("");
    pads_trade(0, 2);   // and back
    puts("");
    extra[3] = &c;
    pads_trade(1, 3);
    return 0;
}
"""


def test_renhdrum_follows_player_1(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"trade.inc": srccut.function(SOURCE, "static void pads_trade(int a, int b) {")})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert [line.split() for line in r.stdout.splitlines()] == [
        ["detach-a", "stop-a", "stop-b", "attach-b"],
        ["detach-b", "stop-b"],
        ["stop-b", "attach-b"],
        ["stop-a", "stop-c"],
    ]
