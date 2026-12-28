"""Whose controller the button icons show (runtime/ui/glyphs/glyphs.c, #1400), cut from the real source with the input
stood in: each player's icons and bindings follow their own gamepad; player 1's the device they used last; a player
without a gamepad has player 1's; MKW_BUTTON_ICONS and MKW_PAD_LAYOUT hold for everybody.

Usage: uv run pytest tests/runtime/ui/glyphs/test_glyphs_players.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/glyphs/glyphs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { GLYPHS_NINTENDO, GLYPHS_XBOX, GLYPHS_PLAYSTATION, GLYPHS_KEYBOARD };
enum { INPUT_DEVICE_KEYBOARD = 1, INPUT_DEVICE_PAD = 2 };
enum { PAD_NONE, PAD_SOUTH, PAD_EAST, PAD_WEST, PAD_NORTH };
enum { PAD_LABEL_NONE, PAD_LABEL_A, PAD_LABEL_B, PAD_LABEL_CROSS = 5, PAD_LABEL_CIRCLE };
enum { PAD_LAYOUT_NINTENDO, PAD_LAYOUT_XBOX };
enum { KEY_NONE, ACTION_COUNT = 2 };
typedef struct { int pad, action; } PadBinding;
typedef struct { int key, action; } KeyBinding;
typedef struct { PadBinding pads[2][2]; int npads[2]; KeyBinding keys[2]; int nkeys; } InputMap;
static const char *icons, *layout, *pads;   // pads: a letter a player: x, p, n(intendo), - none
static int device;
static const char *cfg_value(const char *k) { return strstr(k, "ICONS") ? icons : layout; }
static int has(int p) { return p < (int)strlen(pads) && pads[p] != '-'; }
static uint32_t input_player_mask(void) { uint32_t m = 1; for (int p = 1; p < 8; p++) m |= (uint32_t)has(p) << p; return m; }
static int input_last_device(void) { return device; }
static int input_player_label(int p, int b) {
    char k = has(p) ? pads[p] : 0;
    return k == 'x' ? (b == PAD_SOUTH ? PAD_LABEL_A : PAD_LABEL_B) : k == 'n' ? (b == PAD_SOUTH ? PAD_LABEL_B : PAD_LABEL_A)
         : k == 'p' ? (b == PAD_SOUTH ? PAD_LABEL_CROSS : PAD_LABEL_CIRCLE) : PAD_LABEL_NONE;
}
static int input_pad_layout_pick(const char *set, int east_a) {
    return !strcmp(set, "nintendo") ? PAD_LAYOUT_NINTENDO : !strcmp(set, "xbox") ? PAD_LAYOUT_XBOX
         : east_a ? PAD_LAYOUT_NINTENDO : PAD_LAYOUT_XBOX;
}
static int input_pad_layout(void) { return has(0) ? input_pad_layout_pick(layout, pads[0] == 'n') : -1; }
static void input_map_snapshot(InputMap *m) {   // the two layouts press action 0 with different buttons
    *m = (InputMap){{{{PAD_EAST, 0}, {PAD_SOUTH, 1}}, {{PAD_SOUTH, 0}, {PAD_EAST, 1}}}, {2, 2}, {{1, 0}, {2, 1}}, 2};
}
static void input_pointer_map(InputMap *m) { (void)m; }
#include "look.inc"

int main(int argc, char **argv) {
    (void)argc, pads = argv[1], device = atoi(argv[2]), icons = argv[3], layout = argv[4];
    for (int p = 0; p < 4; p++) {
        Look l;
        look_now(p, &l);
        printf("%c%d%c ", "nxpk"[l.kind], pad_of(&l.map, 0, l.layout),
               glyphs_player_generation(p) == glyphs_generation() ? '=' : '!');
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "// ---- which icons", "// ---- icons")
    return srccut.build(tmp_path_factory.mktemp("glyphs"), HARNESS, {"look.inc": cut})


@pytest.mark.parametrize(
    ("pads", "device", "icons", "layout", "want"),
    [
        # icons (n, x, p, k), the button that presses the first action, = as player 1's or ! their own
        ("px", 2, "auto", "auto", "p1= x1! p1= p1="),  # the report: player 2's Xbox controller showed PlayStation buttons
        ("xpnx", 2, "auto", "auto", "x1= p1! n2! x1="),
        ("xx", 1, "auto", "auto", "k1= x1! k1= k1="),  # player 1 on the keyboard
        ("-p", 1, "auto", "auto", "k1= p1! k1= k1="),
        ("x-p", 2, "auto", "auto", "x1= x1= p1! x1="),
        ("pxn", 2, "xbox", "auto", "x1= x1= x2! x1="),  # the setting's icons, each layout's buttons
        ("pxn", 2, "keyboard", "auto", "k1= k1= k2= k1="),
        ("xxn", 2, "auto", "xbox", "x1= x1= n1! x1="),
    ],
)
def test_each_player_has_their_controllers_icons(exe: Path, pads, device, icons, layout, want) -> None:
    assert srccut.run(exe, pads, str(device), icons, layout).stdout.strip() == want
