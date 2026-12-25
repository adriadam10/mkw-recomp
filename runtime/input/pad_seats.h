// Which of the gamepads SDL lists are players when Steam reads some of the controllers itself (Steam Input). One such
// controller can be listed twice: as itself and as Steam's virtual gamepad. Pure, checked by
// tests/runtime/input/test_pad_seats.py; input.c scan_pads and waits_update act on it.
//
// In a game Steam starts the virtual gamepads are the players and the controllers behind them are not: those of Steam's
// list (SDL_GAMECONTROLLER_IGNORE_DEVICES, made when the game starts) and those a virtual gamepad says it stands for (a
// controller turned on later is in no list, and was two players: its owner's friend then got player 3). Where Steam
// shows fewer virtual gamepads than it hides controllers, the hidden ones wait for a button.
// In a game started from the desktop it is the other way round: the controllers are the players, and a virtual gamepad
// waits for a button, since a controller only Steam reads has nothing else.
// A waiting gamepad joins at a press that no gamepad of the other kind made with it: a copy's press comes twice.
#pragma once
#include <stdint.h>

enum { PAD_SEATS_MAX = 16, STEAM_VENDOR = 0x28de, STEAM_VIRTUAL = 0x11ff };
enum { PAD_PLAYS, PAD_WAITS, PAD_HIDDEN };
#define PAD_SHORT_NS 4000000000ull   // Steam's virtual gamepad comes after its controller, and SDL reads which one it stands for every 3 s
#define PAD_TWIN_NS 150000000ull     // two presses this close may be one, seen twice

typedef struct {
    uint16_t vendor, product;            // the device's own
    uint16_t for_vendor, for_product;    // a virtual gamepad's: the controller it stands for
    uint8_t virt, hidden;                // Steam's virtual gamepad; a controller of a type Steam reads
} PadInfo;

// Steam hides more controllers than it plays for.
static inline int pad_seats_short(const PadInfo *in, int n) {
    int more = 0;
    for (int i = 0; i < n; i++) more += in[i].virt ? -1 : in[i].hidden != 0;
    return more > 0;
}

// steam: Steam started the game. missing: pad_seats_short for PAD_SHORT_NS. Only Linux tells a virtual gamepad by its
// ids: elsewhere a hidden controller stays hidden.
static inline void pad_seats(const PadInfo *in, int n, int steam, int missing, uint8_t *what) {
#ifndef __linux__
    missing = 0;
#endif
    for (int i = 0; i < n; i++)
        what[i] = in[i].virt ? (steam ? PAD_PLAYS : PAD_WAITS) : !in[i].hidden ? PAD_PLAYS : missing ? PAD_WAITS : PAD_HIDDEN;
}

typedef struct { uint32_t held; int seen; uint64_t at; } PadPress;   // the buttons at the last look; the last press's time

// What a gamepad holds when first looked at is no press.
static inline void pad_press(PadPress *p, uint32_t held, uint64_t now) {
    if (p->seen && (held & ~p->held)) p->at = now;
    p->held = held, p->seen = 1;
}

// 1: the waiting gamepad's press was its own. other: the last press of the gamepads of the other kind.
static inline int pad_joins(PadPress *p, uint64_t other, uint64_t now) {
    if (!p->at || now - p->at < PAD_TWIN_NS) return 0;
    uint64_t gap = other > p->at ? other - p->at : p->at - other;
    int own = !other || gap >= PAD_TWIN_NS;
    p->at = 0;
    return own;
}
