// --probe-pads: players and their gamepads (input/input.c) with four virtual SDL gamepads, without the game: each one's
// button reaches its player only, input_pad_swap makes it reach the other (players 1 and 2, then 2 and 4), twice puts it
// back, a gamepad goes to a player without one, player 1 keeps the keyboard with MKW_PAD_P2 (no swap; turned on live, the
// gamepad moves), and bad indices do
// nothing. Why: which controller is which player is decided by the order they connect, and the menu's Controls tab
// changes it. Gamepads connected to the machine come first and only shift the players checked.
// Steam Input (#882): a fifth virtual gamepad with a DualSense's ids and a gyro, listed in SDL_GAMECONTROLLER_IGNORE_DEVICES
// as Steam does, is no player's, and its motion feeds player 1, whose gamepad has none.
// A game not started by Steam (pad_seats.h): Steam's virtual gamepad is no player until a button of its own; a press that another
// gamepad makes with it is a copy's.
// The touchpad's menu toggle follows MKW_MENU_TOUCHPAD (discussion #1039).
// A player whose gamepad is not the first listed, with the game reading nobody else (22/12/2026): the menu, the text
// entry and the remapping rows read it, its shortcut opens the menu, and its buttons work again after the menu closes; and
// the game's own trade of two players' controllers (input_pads_trade).
#include <SDL3/SDL.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>

#include "cfg.h"
#include "host.h"
#include "input.h"
#include "menu.h"
#include "platform/platform.h"

static int failures;
#define CHECK(cond, ...)                                                                                               \
    do {                                                                                                               \
        int ok_ = (cond);                                                                                              \
        printf("%s: ", ok_ ? "ok  " : "FAIL");                                                                         \
        printf(__VA_ARGS__);                                                                                           \
        printf("\n");                                                                                                  \
        failures += !ok_;                                                                                              \
    } while (0)

enum { PADS = 4 };

static SDL_Joystick *vj[PADS];

// A state set on a virtual gamepad, before the poll that checks it: polls within half a millisecond of a sample share
// it (input.c SNAP_REUSE_NS: the game reads its players one after the other), so the one that follows asks for a new one.
static void settle(void) {
    SDL_UpdateJoysticks();
    plat_wait_ns(1000000);
}

static uint64_t held(int player) {
    uint64_t b = 0;
    int32_t x[4];
    input_poll_player(player, &b, &x[0], &x[1], &x[2], &x[3]);
    return b;
}

// The player (from base, else -1 none, -2 several) that gets the button of virtual gamepad i held.
static int who(int i, int base) {
    SDL_SetJoystickVirtualButton(vj[i], SDL_GAMEPAD_BUTTON_SOUTH, true);
    settle();
    int found = -1;
    for (int p = base; p < INPUT_MAX_PLAYERS; p++)
        if (held(p)) found = found == -1 ? p : -2;
    SDL_SetJoystickVirtualButton(vj[i], SDL_GAMEPAD_BUTTON_SOUTH, false);
    settle();
    return found;
}

// The controller Steam hides (#882): attached after the gamepads started, as a DualSense with a gyro and an
// accelerometer. Its button reaches no player, and with no gamepad of the machine before the virtual ones, its motion
// (lying flat, a quarter turn a second about the vertical) is what player 1 reads.
static void steam_hidden_check(int base) {
    const SDL_VirtualJoystickSensorDesc sens[2] = {{SDL_SENSOR_GYRO, 250.0f}, {SDL_SENSOR_ACCEL, 250.0f}};
    SDL_VirtualJoystickDesc d;
    SDL_INIT_INTERFACE(&d);
    d.type = SDL_JOYSTICK_TYPE_GAMEPAD;
    d.vendor_id = 0x054c;
    d.product_id = 0x0ce6;
    d.naxes = SDL_GAMEPAD_AXIS_COUNT;
    d.nbuttons = SDL_GAMEPAD_BUTTON_COUNT;
    d.nsensors = 2;
    d.sensors = sens;
    d.name = "hidden DualSense";
    SDL_JoystickID id = SDL_AttachVirtualJoystick(&d);
    SDL_Joystick *j = id ? SDL_OpenJoystick(id) : NULL;
    CHECK(j != NULL, "Steam Input: the controller Steam hides is listed (%s)", j ? "attached" : SDL_GetError());
    if (!j) return;
    uint64_t b = 0;
    int32_t x[4];
    plat_wait_ns(1100000000ull);   // past RESCAN_MS: the next poll looks for new gamepads
    input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, true);
    settle();
    int any = 0;
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) any |= held(p) != 0;
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, false);
    settle();
    CHECK(!any, "Steam Input: it is no player's (Steam's virtual gamepad plays for it)");
    if (!base) {
        input_motion_start();
        const float g[3] = {0, 1.5707963f, 0}, a[3] = {0, SDL_STANDARD_GRAVITY, 0};
        for (int i = 0; i < 400; i++) {
            uint64_t t = SDL_GetTicksNS();
            SDL_SendJoystickVirtualSensorData(j, SDL_SENSOR_GYRO, t, g, 3);
            SDL_SendJoystickVirtualSensorData(j, SDL_SENSOR_ACCEL, t, a, 3);
            plat_wait_ns(4000000);
        }
        MotionState st;
        int n = motion_read(motion_player(0), &st, 1, kern_now_ns());
        CHECK(n == 1 && fabsf(st.gyro[2] - 0.25f) < 0.01f && fabsf(st.acc[2] + 1) < 0.05f,
              "Steam Input: its motion feeds player 1 (rate z %.3f rev/s, acc z %.2f G)", n ? st.gyro[2] : 0.0f,
              n ? st.acc[2] : 0.0f);
    }
    SDL_CloseJoystick(j);
    SDL_DetachVirtualJoystick(id);
}

// Player p (from 1) plays alone: no other player is polled here, as in a race.
static void second_pad_check(SDL_Joystick *j, int p) {
    uint64_t b = 0;
    int32_t x[4] = {0};
    int id = 0;
    input_capture(1, &id);
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, true);
    settle();
    int read = input_pad_read(&b, &x[0], &x[1]);
    CHECK(read && b, "the menu reads player %d's gamepad", p + 1);
    CHECK(input_capture(0, &id) == INPUT_CAPTURE_PAD, "the remapping rows read it");
    input_poll_ui(&b, &x[0], &x[1], &x[2], &x[3]);
    CHECK(b != 0, "the text entry reads it");
    CHECK(held(p) != 0, "a held button reaches the game");
    input_menu(1);
    CHECK(!held(p), "the open menu blocks it");
    input_menu(0);
    CHECK(!held(p), "the button held at the close stays ignored");
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, false);
    settle();
    held(p);
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, true);
    settle();
    CHECK(held(p) != 0, "after the release it works again though the game never reads player 1");
    SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_SOUTH, false);
    settle();
    held(p);
    for (int t = 0; t < 2; t++) {
        SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_START, true);
        SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_BACK, true);
        settle();
        uint64_t in = held(p);
        CHECK(menu_is_open() == !t && !in, "its Minus and Plus %s the menu and stay out of the game", t ? "close" : "open");
        SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_START, false);
        SDL_SetJoystickVirtualButton(j, SDL_GAMEPAD_BUTTON_BACK, false);
        settle();
        held(p);
    }
}

static void press(SDL_Joystick *a, SDL_Joystick *b, int down) {
    uint64_t v;
    int32_t x[4];
    SDL_SetJoystickVirtualButton(a, SDL_GAMEPAD_BUTTON_EAST, down != 0);
    if (b) SDL_SetJoystickVirtualButton(b, SDL_GAMEPAD_BUTTON_EAST, down != 0);
    for (int i = 0; i < 10; i++) plat_wait_ns(20000000), input_poll(&v, &x[0], &x[1], &x[2], &x[3]);
}

static void steam_virtual_check(int base) {
    SDL_VirtualJoystickDesc d;
    SDL_INIT_INTERFACE(&d);
    d.type = SDL_JOYSTICK_TYPE_GAMEPAD;
    d.vendor_id = 0x28de;
    d.product_id = 0x11ff;
    d.naxes = SDL_GAMEPAD_AXIS_COUNT;
    d.nbuttons = SDL_GAMEPAD_BUTTON_COUNT;
    d.name = "Steam's gamepad";
    SDL_JoystickID id = SDL_AttachVirtualJoystick(&d);
    SDL_Joystick *j = id ? SDL_OpenJoystick(id) : NULL;
    CHECK(j != NULL, "outside Steam: its virtual gamepad is listed (%s)", j ? "attached" : SDL_GetError());
    if (!j) return;
    uint32_t before = input_player_mask(), next = 1u << (base + PADS);
    input_hotplug();
    settle();
    CHECK(input_player_mask() == before, "outside Steam: it is no player before a button");
    press(j, vj[1], 1), press(j, vj[1], 0);
    CHECK(input_player_mask() == before, "outside Steam: nor for a press another gamepad made too");
    press(j, NULL, 1), press(j, NULL, 0);
    CHECK(input_player_mask() == (before | next), "outside Steam: it joins at a button of its own, as player %d", base + PADS + 1);
    SDL_CloseJoystick(j);
    SDL_DetachVirtualJoystick(id);
    input_hotplug();
    settle();
    CHECK(input_player_mask() == before, "outside Steam: and leaves when it goes");
}

int probe_pads(void) {
    plat_setenv("MKW_VIRTUAL_PADS", "4");
    plat_setenv("MKW_PAD_P2", "0");
    plat_setenv("MKW_KEYBOARD_MOUSE", "0");
    plat_setenv("SDL_GAMECONTROLLER_IGNORE_DEVICES", "0x28de/0x1205,0x054c/0x0ce6");   // as Steam sets it (Deck, DualSense)
    (void)input_player_mask();   // starts the gamepads
    int n = 0, k = 0, base = 0;
    SDL_JoystickID *ids = SDL_GetGamepads(&n);
    for (int i = 0; i < n; i++) {
        Uint16 v, d;
        SDL_GetJoystickGUIDInfo(SDL_GetGamepadGUIDForID(ids[i]), &v, &d, NULL, NULL);
        if (v == 0x28de && d == 0x11ff && !cfg_steam_started()) continue;   // Steam's virtual gamepad waits: no player's
        if (SDL_IsJoystickVirtual(ids[i]) && k < PADS) vj[k++] = SDL_OpenJoystick(ids[i]);
        else if (!k) base++;
    }
    SDL_free(ids);
    if (k < PADS || base + PADS > INPUT_MAX_PLAYERS) {
        printf("probe-pads: %d virtual gamepads after %d others: not enough to check\n", k, base);
        return 1;
    }
    printf("probe-pads: %d gamepad(s) of the machine first\n", base);
    for (int i = 0; i < PADS; i++) CHECK(who(i, 0) == base + i, "gamepad %d is player %d's only", i + 1, base + i + 1);
    CHECK(input_pad_swap(base, base + 1), "players %d and %d trade", base + 1, base + 2);
    CHECK(who(0, 0) == base + 1 && who(1, 0) == base, "their gamepads follow");
    CHECK(who(2, 0) == base + 2 && who(3, 0) == base + 3, "the others stay");
    CHECK(input_pad_swap(base + 1, base + 3) && who(0, 0) == base + 3 && who(3, 0) == base + 1, "players %d and %d trade", base + 2, base + 4);
    CHECK(input_pad_swap(base + 1, base + 3) && input_pad_swap(base, base + 1), "traded back");
    for (int i = 0; i < PADS; i++) CHECK(who(i, 0) == base + i, "gamepad %d is player %d's again", i + 1, base + i + 1);
    second_pad_check(vj[1], base + 1);
    CHECK(input_pads_trade(base, base + 1, 0) && who(0, 0) == base + 1 && who(1, 0) == base, "the game has players %d and %d trade",
          base + 1, base + 2);
    CHECK(input_pads_trade(base, base + 1, 1) && who(0, 0) == base && who(1, 0) == base + 1, "and back, with several playing");
    if (base + PADS < INPUT_MAX_PLAYERS)
        CHECK(!input_pads_trade(base, base + PADS, 0) && who(0, 0) == base, "not with a player without a gamepad: the ids trade");
    CHECK(!input_pads_trade(0, 0, 0) && !input_pads_trade(-1, 1, 0) && !input_pads_trade(0, INPUT_MAX_PLAYERS, 0),
          "nor for bad indices");
    if (base + PADS < INPUT_MAX_PLAYERS) {
        CHECK(input_pad_swap(base + 1, base + PADS) && who(1, 0) == base + PADS, "a gamepad goes to a player without one");
        CHECK(!input_pad_can_move_up(base + 1), "no row to move for the player left without one");
        CHECK(input_pad_swap(base + 1, base + PADS), "and back");
    }
    CHECK(input_pad_can_move_up(base + 1) && !input_pad_can_move_up(0), "player 1 cannot move up, the next can");
    CHECK(!input_pad_swap(0, 0) && !input_pad_swap(-1, 1) && !input_pad_swap(0, INPUT_MAX_PLAYERS), "bad indices do nothing");
    CHECK(!input_pad_swap(INPUT_MAX_PLAYERS - 2, INPUT_MAX_PLAYERS - 1) || base + PADS > INPUT_MAX_PLAYERS - 2,
          "two players without a gamepad do nothing");
    if (!base) {
        // The menu's release wait (#582): a button held when it closes stays ignored until let go, the others work.
        uint64_t b = 0;
        int32_t x[4];
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_SOUTH, true);
        settle();
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        CHECK(b != 0, "a held button reaches the game");
        input_menu(1);
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        CHECK(b == 0, "the open menu blocks the game's input");
        input_menu(0);
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        CHECK(b == 0, "the button held at the close stays ignored");
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_EAST, true);
        settle();
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        CHECK(__builtin_popcountll(b) == 1, "another button reaches the game while the first is still held");
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_SOUTH, false);
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_EAST, false);
        settle();
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_SOUTH, true);
        settle();
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        CHECK(b != 0, "after the release the same button works again");
        SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_SOUTH, false);
        settle();
        input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
        // The touchpad (DualShock 4, DualSense) opens and closes the menu unless MKW_MENU_TOUCHPAD=0 (discussion #1039)
        const char *mode[] = {"0", "1", "1"};
        int want[] = {0, 1, 0};
        for (int t = 0; t < 3; t++) {
            plat_setenv("MKW_MENU_TOUCHPAD", mode[t]);
            SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_TOUCHPAD, true);
            settle();
            input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
            SDL_SetJoystickVirtualButton(vj[0], SDL_GAMEPAD_BUTTON_TOUCHPAD, false);
            settle();
            input_poll(&b, &x[0], &x[1], &x[2], &x[3]);
            CHECK(menu_is_open() == want[t], "MKW_MENU_TOUCHPAD=%s: a touchpad press leaves the menu %s", mode[t],
                  want[t] ? "open" : "closed");
        }
        plat_setenv("MKW_MENU_TOUCHPAD", "1");
    }
    steam_hidden_check(base);
    if (base + PADS < INPUT_MAX_PLAYERS && !cfg_steam_started()) steam_virtual_check(base);
    if (!base && PADS < INPUT_MAX_PLAYERS) {
        // The Controls row turns MKW_PAD_P2 on and off while the game runs: the open gamepad follows at the next scan
        plat_setenv("MKW_PAD_P2", "1");
        input_hotplug();
        CHECK(who(0, 0) == PADS && who(1, 0) == 1, "MKW_PAD_P2 on: player 1's gamepad goes to player %d, the free one",
              PADS + 1);
        plat_setenv("MKW_PAD_P2", "0");
        input_hotplug();
        CHECK(who(1, 0) == 0, "MKW_PAD_P2 off: player 2's gamepad comes back to player 1");
    }
    plat_setenv("MKW_PAD_P2", "1");
    CHECK(!input_pad_swap(0, 1) && !input_pad_can_move_up(1), "MKW_PAD_P2: player 1 keeps the keyboard");
    CHECK(!input_pads_trade(0, 1, 0), "MKW_PAD_P2: also when the game has them trade");
    CHECK(input_pad_swap(1, 2) && input_pad_swap(1, 2), "MKW_PAD_P2: players 2 and 3 can trade");
    printf("probe-pads: %s\n", failures ? "FAILED" : "passed");
    return failures != 0;
}
