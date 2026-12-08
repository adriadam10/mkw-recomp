"""How runtime/input/wheel_ffb.c finds a wheel's force feedback device (haptic_for), cut from the real source and run
against a fake SDL shaped like a Fanatec CSL DD under Windows (#1151): two joysticks with the wheel's USB id and three
haptic devices all named "FANATEC Wheel", where only the second joystick and the second haptic device open (the others
fail with "Resetting device"). The wheel was left without force feedback because only the first device of the
maker's name was tried.

Usage: uv run pytest tests/runtime/input/test_wheel_ffb.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/wheel_ffb.c"

FAKE_SDL = r"""
#include <ctype.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
typedef uint32_t SDL_JoystickID;
typedef uint32_t SDL_HapticID;
typedef struct SDL_Joystick { SDL_JoystickID id; int open; } SDL_Joystick;
typedef struct SDL_Haptic { int via; } SDL_Haptic;
typedef int SDL_JoystickType;
static SDL_Joystick joys[2] = {{1, 1}, {2, 0}};   // joystick 1 is the one input.c reads; 2 opens force feedback
static SDL_Haptic opened = {0};
static const char *err = "";
static const char *SDL_GetError(void) { return err; }
static void SDL_free(void *p) { free(p); }
static size_t SDL_strlcpy(char *d, const char *s, size_t n) { snprintf(d, n, "%s", s); return strlen(s); }
static int SDL_tolower(int c) { return tolower(c); }
static char *SDL_strstr(const char *a, const char *b) { return strstr(a, b); }
static bool SDL_IsJoystickHaptic(SDL_Joystick *j) { (void)j; return true; }
static SDL_Haptic *SDL_OpenHapticFromJoystick(SDL_Joystick *j) {
    if (j->id != 2) { err = "Haptic error Resetting device"; return NULL; }
    opened.via = 100 + (int)j->id; return &opened;
}
static SDL_JoystickID *SDL_GetJoysticks(int *n) {
    SDL_JoystickID *v = malloc(2 * sizeof *v); v[0] = 1, v[1] = 2; *n = 2; return v;
}
static const char *SDL_GetJoystickNameForID(SDL_JoystickID id) { (void)id; return "FANATEC Wheel"; }
static uint16_t SDL_GetJoystickVendorForID(SDL_JoystickID id) { (void)id; return 0x0eb7; }
static uint16_t SDL_GetJoystickProductForID(SDL_JoystickID id) { (void)id; return 0x0020; }
static SDL_JoystickType SDL_GetJoystickTypeForID(SDL_JoystickID id) { (void)id; return 2; }
static uint16_t SDL_GetJoystickVendor(SDL_Joystick *j) { (void)j; return 0x0eb7; }
static uint16_t SDL_GetJoystickProduct(SDL_Joystick *j) { (void)j; return 0x0020; }
static SDL_JoystickID SDL_GetJoystickID(SDL_Joystick *j) { return j->id; }
static SDL_Joystick *SDL_GetJoystickFromID(SDL_JoystickID id) {
    for (int i = 0; i < 2; i++) if (joys[i].id == id && joys[i].open) return &joys[i];
    return NULL;
}
static SDL_Joystick *SDL_OpenJoystick(SDL_JoystickID id) {
    for (int i = 0; i < 2; i++) if (joys[i].id == id) { joys[i].open = 1; return &joys[i]; }
    return NULL;
}
static void SDL_CloseJoystick(SDL_Joystick *j) { j->open = 0; }
static SDL_HapticID *SDL_GetHaptics(int *n) {
    SDL_HapticID *v = malloc(3 * sizeof *v); v[0] = 3, v[1] = 4, v[2] = 5; *n = 3; return v;
}
static const char *SDL_GetHapticNameForID(SDL_HapticID id) { (void)id; return "FANATEC Wheel"; }
static SDL_Haptic *SDL_OpenHaptic(SDL_HapticID id) {
    if (id != 4) { err = "Haptic error Resetting device"; return NULL; }
    opened.via = (int)id; return &opened;
}
static const char *SDL_GetHapticName(SDL_Haptic *h) { (void)h; return "FANATEC Wheel"; }
"""

HARNESS = r"""
#include "fake_sdl.h"
#include "haptic_for.c"

int main(void) {
    // the wheel's other joystick opens force feedback (SDL_OpenHapticFromJoystick on joystick id 2)
    SDL_Haptic *h = haptic_for(&joys[0]);
    printf("joystick route: %d\n", h ? h->via : -1);
    if (!h || h->via != 102) return 1;
    // without it, the haptic devices of the maker's name are tried in turn: device 1 (id 4) opens after 0 fails
    joys[1].id = 9;   // no longer one of SDL_GetJoysticks's ids: only the haptic list is left
    h = haptic_for(&joys[0]);
    printf("haptic list: %d\n", h ? h->via : -1);
    if (!h || h->via != 4) return 2;
    puts("ok");
    return 0;
}
"""


def test_every_device_of_the_wheel_is_tried(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static SDL_Haptic *haptic_for(")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"fake_sdl.h": FAKE_SDL, "haptic_for.c": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("ok")
