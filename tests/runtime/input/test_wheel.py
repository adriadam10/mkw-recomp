"""How runtime/input/wheel.c's input_wheel_map treats the joysticks SDL lists, cut from the real source and run against
a fake SDL: a gamepad, and a controller SDL sees only as a joystick (a GameSir Nova Pro in its Switch mode,
discussion #1187: "Pro Controller" 057e:2009, no mapping). The second left nothing in the log, so nobody could tell
whether SDL saw it at all; now it is named once, with its USB id, however many rescans follow.

Usage: uv run pytest tests/runtime/input/test_wheel.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/wheel.c"

FAKE_SDL = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
typedef uint32_t SDL_JoystickID;
typedef int SDL_JoystickType;
typedef struct { uint8_t data[16]; } SDL_GUID;
typedef struct SDL_Joystick { int unused; } SDL_Joystick;
enum { SDL_JOYSTICK_TYPE_GAMEPAD = 1, SDL_JOYSTICK_TYPE_WHEEL = 2 };
static int opened;
static void SDL_free(void *p) { free(p); }
static const char *SDL_GetError(void) { return ""; }
static SDL_JoystickID *SDL_GetJoysticks(int *n) {
    SDL_JoystickID *v = malloc(2 * sizeof *v); v[0] = 1, v[1] = 2; *n = 2; return v;
}
static bool SDL_IsGamepad(SDL_JoystickID id) { return id == 1; }
static const char *SDL_GetJoystickNameForID(SDL_JoystickID id) { return id == 1 ? "Xbox Controller" : "Pro Controller"; }
static uint16_t SDL_GetJoystickVendorForID(SDL_JoystickID id) { return id == 1 ? 0x045e : 0x057e; }
static uint16_t SDL_GetJoystickProductForID(SDL_JoystickID id) { return id == 1 ? 0x028e : 0x2009; }
static SDL_JoystickType SDL_GetJoystickTypeForID(SDL_JoystickID id) { return id == 1 ? SDL_JOYSTICK_TYPE_GAMEPAD : 0; }
static SDL_Joystick *SDL_OpenJoystick(SDL_JoystickID id) { (void)id; opened++; return NULL; }
static int SDL_GetNumJoystickAxes(SDL_Joystick *j) { (void)j; return 0; }
static int SDL_GetNumJoystickButtons(SDL_Joystick *j) { (void)j; return 0; }
static int SDL_GetNumJoystickHats(SDL_Joystick *j) { (void)j; return 0; }
static const char *SDL_GetJoystickName(SDL_Joystick *j) { (void)j; return ""; }
static SDL_GUID SDL_GetJoystickGUID(SDL_Joystick *j) { (void)j; SDL_GUID g = {{0}}; return g; }
static void SDL_GUIDToString(SDL_GUID g, char *s, int n) { (void)g; snprintf(s, (size_t)n, "0"); }
static int SDL_AddGamepadMapping(const char *m) { (void)m; return 0; }
static void SDL_CloseJoystick(SDL_Joystick *j) { (void)j; }
enum { TRIED_MAX = 16 };
static SDL_JoystickID tried[TRIED_MAX];
static int ntried;
"""

HARNESS = r"""
#include "fake_sdl.h"
#include "cut.c"

int main(void) {
    input_wheel_map();
    input_wheel_map();   // the rescan names nobody again
    printf("opened %d\n", opened);
    return 0;
}
"""


def test_a_joystick_that_is_not_a_gamepad_is_named_once(tmp_path: Path) -> None:
    cut = "\n".join(
        srccut.function(SOURCE, head)
        for head in (
            "static int was_tried(",
            "static int wheel_mapping(",
            "static void log_other_joystick(",
            "void input_wheel_map(void)",
        )
    )
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"fake_sdl.h": FAKE_SDL, "cut.c": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    named = [s for s in lines if s.startswith("input: joystick")]
    assert named == [
        'input: joystick "Pro Controller" 057e:2009 (type 0) is not a gamepad: SDL has no mapping for it (a line for '
        "it in gamecontrollerdb.txt in the game folder adds one)"
    ]
    assert "Xbox" not in r.stdout   # a gamepad is left to the gamepad lines
    assert lines[-1] == "opened 0"   # only a wheel is opened
