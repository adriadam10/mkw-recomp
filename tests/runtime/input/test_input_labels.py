"""The button labels each player's icons follow (runtime/input/input.c labels_set and input_player_label, #1400), cut from
the real source against a scripted SDL: every player has their own gamepad's, a player who loses theirs has none, and
input_pad_label stays player 1's.

Usage: uv run pytest tests/runtime/input/test_input_labels.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>

enum { INPUT_MAX_PLAYERS = 8, PAD_NONE = 0, PAD_SOUTH, PAD_EAST, PAD_WEST, PAD_NORTH, PAD_COUNT };
typedef enum { SDL_GAMEPAD_BUTTON_LABEL_UNKNOWN, SDL_GAMEPAD_BUTTON_LABEL_A, SDL_GAMEPAD_BUTTON_LABEL_B,
               SDL_GAMEPAD_BUTTON_LABEL_X, SDL_GAMEPAD_BUTTON_LABEL_Y, SDL_GAMEPAD_BUTTON_LABEL_CROSS,
               SDL_GAMEPAD_BUTTON_LABEL_CIRCLE, SDL_GAMEPAD_BUTTON_LABEL_SQUARE,
               SDL_GAMEPAD_BUTTON_LABEL_TRIANGLE } SDL_GamepadButtonLabel;
enum { PAD_LABEL_NONE, PAD_LABEL_A, PAD_LABEL_B, PAD_LABEL_X, PAD_LABEL_Y, PAD_LABEL_CROSS, PAD_LABEL_CIRCLE,
       PAD_LABEL_SQUARE, PAD_LABEL_TRIANGLE };
typedef struct { int first; } SDL_Gamepad;   // the label of its south button; east, west and north the next ones
typedef int SDL_GamepadButton;
static const SDL_GamepadButton pad_sdl[PAD_COUNT] = {-1, 0, 1, 2, 3};
static SDL_GamepadButtonLabel SDL_GetGamepadButtonLabel(SDL_Gamepad *g, int b) { return (SDL_GamepadButtonLabel)(g->first + b); }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static int32_t plat_cas32(volatile int32_t *p, int32_t want, int32_t old) { int32_t o = *p; if (o == old) *p = want; return o; }
static volatile int32_t pad_labels[INPUT_MAX_PLAYERS][4];
#include "set.inc"
#include "player.inc"
#include "pad.inc"

static void show(void) {
    printf("%d%d %d%d %d|", input_player_label(0, PAD_SOUTH), input_player_label(0, PAD_NORTH),
           input_player_label(1, PAD_SOUTH), input_player_label(1, PAD_NORTH), input_pad_label(PAD_SOUTH));
}

int main(void) {
    SDL_Gamepad ps = {SDL_GAMEPAD_BUTTON_LABEL_CROSS}, xbox = {SDL_GAMEPAD_BUTTON_LABEL_A};
    show();
    labels_set(0, &ps), labels_set(1, &xbox), show();
    labels_set(0, &xbox), labels_set(1, &ps), show();   // they trade
    labels_set(1, NULL), show();
    printf("%d%d%d", input_player_label(-1, PAD_SOUTH), input_player_label(8, PAD_SOUTH), input_player_label(0, PAD_NONE));
    return 0;
}
"""


def test_each_player_has_their_gamepads_labels(tmp_path: Path) -> None:
    cuts = {
        "set.inc": srccut.function(SOURCE, "static void labels_set("),
        "player.inc": srccut.function(SOURCE, "int input_player_label("),
        "pad.inc": srccut.function(SOURCE, "int input_pad_label("),
    }
    out = srccut.run(srccut.build(tmp_path, HARNESS, cuts)).stdout
    assert out == "00 00 0|58 14 5|14 58 1|14 00 1|000"
