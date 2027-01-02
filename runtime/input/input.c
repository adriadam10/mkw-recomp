// Host input for nn::hid (runtime/ov_input.c): an SDL3 gamepad (no SDL window needed), the keyboard and the mouse,
// merged into Switch npad button bits and stick axes. Button order follows libnx HidNpadButton (ISC). The key and pad
// bindings are the tables in input_map.c (mkw.ini overrides them). The keyboard and the mouse come from the window
// system's back end (input_wsys.h: input_sdl.c), which also owns the cursor capture.
// Keys and their map: runtime/input/README.md.
// The gamepad also rumbles (input_rumble) and, when it has a gyro and an accelerometer, feeds the six-axis sensor from a
// thread of its own (input_motion_start). Every SDL call on the gamepad is made under `lock`.
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <SDL3/SDL.h>

#include "benchmark.h"
#include "cfg.h"
#include "drive_triggers.h"
#include "dsu.h"
#include "hacks.h"
#include "host.h"
#include "input.h"
#include "input_map.h"
#include "input_script.h"
#include "input_wsys.h"
#include "switch2.h"
#include "wheel.h"
#include "nvn_api.h"
#include "plugin.h"
#include "renhdrum_host.h"
#include "ui/menu/hdrumble_rows.h"
#include "ui/menu/menu.h"
#include "vk.h"
#include "platform/platform.h"
#ifdef __linux__
#include "linux_power.h"
#endif

enum { STICK_MAX = 32767, STICK_DIR = 16384, RESCAN_MS = 1000 };

static PlatMutex lock = PLAT_MUTEX_INIT;
static int state;                    // 0 not started, 1 running, -1 disabled or SDL failed
static SDL_Gamepad *pad;
static uint64_t next_scan;
static int pad_rumble;               // the open gamepad has rumble motors
static volatile int32_t pad_labels[INPUT_MAX_PLAYERS][4];  // by player: the labels of their gamepad's south, east, west, north
                                                           // buttons (PAD_LABEL_*), any thread
static int pad_east_a;               // ... and labels its east face button A (Nintendo layout under MKW_PAD_LAYOUT=auto)
static int pad_layout = -1;          // PAD_LAYOUT_* in effect for the open gamepad, -1 to pick again; live (cfg_version)
static unsigned pad_layout_seen;
static volatile int32_t pad_dz_shown = -1;       // the open gamepad's default left dead zone in tenths of a %, for the menu (any thread), -1 none
static volatile int32_t pad_layout_shown = -1;   // pad_layout for the menu (any thread), -1 without a gamepad
static volatile int32_t last_device;           // INPUT_DEVICE_* the player used last, 0 none yet (input_last_device)
static SDL_JoystickID sensor_pad[8]; // by player: the gamepad whose sensors the motion thread set up, 0 none
static int sensor_ok[8];             // ... and it has both sensors, enabled
static int motion_thread;            // 0 not started, 1 running, -1 off (MKW_MOTION=0, no SDL)
static volatile int32_t started;     // start() ran, whatever state it left: what a poll checks without `lock`
static volatile int32_t pad_layout_reset;   // player 1 has another gamepad: pad_layout_get picks again (any thread)

// Game-side state (the binding tables, the layout in effect, the hacks' latches, each poll's own memory) has a lock of
// its own, taken after `lock` where a caller holds both. The game's polls take this one and the snapshot's, not `lock`:
// that one is held across SDL's calls (the pads' thread below, the motion and battery threads), and SDL's joystick
// lock is held for hundreds of ms while a gamepad arrives or leaves.
static PlatMutex glock = PLAT_MUTEX_INIT;

// A leaf lock: a pad generation and both sources of its shake must change together.
static PlatMutex shake_lock = PLAT_MUTEX_INIT;
typedef struct { uint64_t from, generation; int pad, key; } ShakeState;
static ShakeState shake_state[INPUT_MAX_PLAYERS];
static uint64_t shake_generation(int player) {
    plat_mutex_lock(&shake_lock);
    uint64_t gen = shake_state[player].generation;
    plat_mutex_unlock(&shake_lock);
    return gen;
}
static void shake_pad_lost(int player) {
    plat_mutex_lock(&shake_lock);
    ShakeState *s = &shake_state[player];
    s->generation++;
    s->pad = 0;
    if (!s->key) s->from = 0;
    plat_mutex_unlock(&shake_lock);
}

// What the pads' thread publishes of each player's gamepad (snap_lock): all a poll reads of it.
typedef struct {
    uint64_t generation;      // controller ownership when this sample was read
    uint8_t on;               // a connected gamepad plays this slot
    uint8_t wheel;            // ... a racing wheel: polled on the caller's thread as before (wheel.c counts the game's polls)
    uint8_t rumble, east_a;   // it has motors; its east face button is labelled A
    uint8_t guide, touch;     // its Guide and touchpad buttons
    uint8_t pd[PAD_COUNT];    // gamepad_physical
    int16_t ax[4];            // SDL's left x, y and right x, y
    float dz[2];              // dead_zone_for: left, right
} PadSnap;
static volatile int32_t pads_thread;   // 1 once the pads' thread runs
static volatile int32_t pad_ds5;       // player 1's gamepad is a DualSense (force triggers), any thread
static volatile int32_t pad_hd_kind = -1; // HDR_PAD_* for the HDrumble page, -1 none (any thread)
static volatile int32_t pad_hd_bt;        // 1 when player 1's gamepad is wireless (any thread)
static PlatMutex pad_info_lock = PLAT_MUTEX_INIT;
static char pad_info_name[128];
static uint8_t force_out[DS5_EFFECTS];   // snap_lock: what its triggers do now, sent when force_new
static int force_new;                    // snap_lock
static volatile int32_t pads_stop;     // input_pads_stop: the pads' thread returns at its next wake
static volatile int32_t pads_again;    // stopped by input_pads_stop: the next poll starts it again
static PlatThread *pads_handle;
static void pads_spawn(void);
static void snap_publish_locked(uint64_t want);
static void pads_main(void *arg);

// MKW_INPUT_THREAD (default 1; 0 as before; "ab"): the gamepads are read by a thread of their own and the game's polls
// take its last sample, asking for a fresh one and waiting for it SNAP_WAIT_MS at most. Why: the poll ran SDL on the
// game's thread, and when a gamepad connects or goes to sleep SDL's joystick lock is held for the whole enumeration
// (SDL_UpdateJoysticks runs every driver's Detect under it: DirectInput and XInput listed again at once and 300 ms and
// 2 s after each WM_DEVICECHANGE, SDL 3.4.18). Measured with MKW_INPUT_STALL_LOG, 4 XInput pads going to sleep one
// by one (w4p, 01/12/2026): the game's poll waited 198, 284 and 334 ms for this file's lock (the motion thread held it
// inside SDL_UpdateGamepads, 250 times a second) and once 320 ms in its own SDL_UpdateGamepads; frames of 226 to 740 ms,
// three or four per gamepad. With the thread a stalled SDL costs the game one wait of SNAP_WAIT_MS and the sample it
// already had until SDL answers. A racing wheel's slot is still read on the caller's thread.
static int thread_mode(void) {
    static int mode = -1;
    if (mode < 0) mode = rt_knob("INPUT_THREAD", "1");
    return mode;
}

static int thread_on(void) { return pads_thread && RT_KNOB_ON(thread_mode()); }

// SDL buttons of the gamepad inputs (input_map.h PAD_*), by position; PAD_ZL and PAD_ZR are the triggers (axes).
static const SDL_GamepadButton pad_sdl[PAD_COUNT] = {
    [PAD_SOUTH] = SDL_GAMEPAD_BUTTON_SOUTH, [PAD_EAST] = SDL_GAMEPAD_BUTTON_EAST, [PAD_WEST] = SDL_GAMEPAD_BUTTON_WEST,
    [PAD_NORTH] = SDL_GAMEPAD_BUTTON_NORTH, [PAD_LSTICK] = SDL_GAMEPAD_BUTTON_LEFT_STICK,
    [PAD_RSTICK] = SDL_GAMEPAD_BUTTON_RIGHT_STICK, [PAD_L] = SDL_GAMEPAD_BUTTON_LEFT_SHOULDER,
    [PAD_R] = SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER, [PAD_START] = SDL_GAMEPAD_BUTTON_START, [PAD_BACK] = SDL_GAMEPAD_BUTTON_BACK,
    [PAD_DPAD_LEFT] = SDL_GAMEPAD_BUTTON_DPAD_LEFT, [PAD_DPAD_UP] = SDL_GAMEPAD_BUTTON_DPAD_UP,
    [PAD_DPAD_RIGHT] = SDL_GAMEPAD_BUTTON_DPAD_RIGHT, [PAD_DPAD_DOWN] = SDL_GAMEPAD_BUTTON_DPAD_DOWN,
};

static float mouse_sens = -1;              // MKW_MOUSE_SENS, 0 = mouse camera off; live (cfg_version)
static unsigned mouse_sens_seen;

static float mouse_sens_get(void) {
    unsigned ver = cfg_version();
    if (mouse_sens >= 0 && ver == mouse_sens_seen) return mouse_sens;
    mouse_sens_seen = ver;
    double v = cfg_double("MKW_MOUSE_SENS");
    mouse_sens = (float)(v < 0 ? 0 : v > 10 ? 10 : v);
    return mouse_sens;
}


static int kbm_on = -1;   // MKW_KEYBOARD_MOUSE, 0 = the keyboard and the mouse give the game no input (#663); live
static unsigned kbm_seen;

static int kbm_get(void) {
    unsigned ver = cfg_version();
    if (kbm_on >= 0 && ver == kbm_seen) return kbm_on;
    kbm_seen = ver;
    kbm_on = cfg_int("MKW_KEYBOARD_MOUSE") != 0;
    return kbm_on;
}

// MKW_TOUCH and MKW_MOUSE_TOUCH (input_touch.c), live
static int touch_on = -1, mouse_touch_on;
static unsigned touch_seen;

static void touch_cfg(void) {
    unsigned ver = cfg_version();
    if (touch_on >= 0 && ver == touch_seen) return;
    touch_seen = ver;
    touch_on = cfg_int("MKW_TOUCH") != 0;
    mouse_touch_on = cfg_int("MKW_MOUSE_TOUCH") != 0;
}

// The game's own pointer (core/boot/photo_pointer.c, the photo mode's stickers): while the game asks for the mouse's
// motion every frame, that motion is the pointer's and not the camera's, the left button is A and the right one does
// what the left one is bound to (Y by default, the stickers' menu, which no other key has).
#define POINTER_KEEP_NS 100000000ull   // asked for within this long: the pointer is on screen
static uint64_t pointer_ns;

static int pointer_active(void) {
    uint64_t at = __atomic_load_n(&pointer_ns, __ATOMIC_RELAXED);
    return at && plat_now_ns() - at < POINTER_KEEP_NS;
}

// The keyboard and mouse table as the pointer changes it, for the button icons; a copy, not the one in effect
void input_pointer_map(InputMap *m) {
    if (!pointer_active()) return;
    int l = -1, r = -1;
    for (int i = 0; i < m->nkeys; i++) {
        if (m->keys[i].key == KEY_MOUSE_L) l = i;
        if (m->keys[i].key == KEY_MOUSE_R) r = i;
    }
    if (l < 0 || m->keys[l].action == B_A) return;
    if (r < 0 && m->nkeys < INPUT_BINDING_MAX) m->keys[r = m->nkeys++].key = KEY_MOUSE_R;
    if (r >= 0) m->keys[r].action = m->keys[l].action;
    m->keys[l].action = B_A;
}

// The same for the keys held: returns the buttons to add. Under `glock`.
static uint64_t pointer_buttons(uint8_t down[KEY_COUNT]) {
    if (!pointer_active()) return 0;
    uint64_t b = down[KEY_MOUSE_L] ? 1ull << B_A : 0;
    int l = -1;
    for (int i = 0; i < input_map.nkeys; i++)
        if (input_map.keys[i].key == KEY_MOUSE_L) l = input_map.keys[i].action;
    if (l < 0 || l == B_A) return b;
    down[KEY_MOUSE_L] = down[KEY_MOUSE_R];
    down[KEY_MOUSE_R] = 0;
    return b;
}

int input_pointer_motion(float *dx, float *dy) {
    int32_t x = 0, y = 0;
    float s = mouse_sens_get();
    __atomic_store_n(&pointer_ns, plat_now_ns(), __ATOMIC_RELAXED);
    if (ikb_captured()) ikb_mouse_take(&x, &y);
    int moved = script_mouse_take(dx, dy);
    *dx += (float)x * s, *dy += (float)y * s;
    return x || y || moved;
}

// The mouse camera as a right-stick sample, held for the whole presented frame. Under `lock`.
static void mouse_camera(int32_t out[2]) {
    if (pointer_active()) {
        out[0] = out[1] = 0;
        return;
    }
    static uint64_t frame = ~0ull, t0;
    static int32_t held[2];
    uint64_t now = plat_now_ns();
    int32_t dx, dy;
    if (!ikb_captured()) {
        ikb_mouse_take(&dx, &dy);
        held[0] = held[1] = 0;
        frame = ~0ull;
    } else {
        uint64_t fr = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED);
        double age = frame == ~0ull ? 0 : (double)(now - t0) / 1e9;
        if (fr != frame) {
            double dt = age < 0.004 ? 0.004 : age > 0.1 ? 0.1 : age;
            ikb_mouse_take(&dx, &dy);
            input_mouse_stick(dx, dy, dt, mouse_sens_get(), held);
            frame = fr;
            t0 = now;
        } else if (age > 0.1) {
            held[0] = held[1] = 0;   // frames stopped: do not hold a deflection
        }
    }
    out[0] = held[0];
    out[1] = held[1];
}

static float dead_zone = -1;               // MKW_STICK_DEADZONE as a fraction of full tilt; live (cfg_version)
static unsigned dead_zone_seen;

static float dead_zone_get(void) {
    unsigned ver = cfg_version();
    if (dead_zone >= 0 && ver == dead_zone_seen) return dead_zone;
    dead_zone_seen = ver;
    double v = cfg_double("MKW_STICK_DEADZONE");
    dead_zone = (float)(v < 0 ? 0 : v > 40 ? 0.4 : v / 100);
    return dead_zone;
}

// How far an analog trigger is pulled before it counts as ZL or ZR (SDL's axis, 0..32767): MKW_TRIGGER_THRESHOLD in % of
// its travel, live. Nintendo's own triggers are buttons; 50 is where the port always had it.
static int trigger_on(void) {
    static volatile int32_t at;          // 0: not read yet
    static volatile uint32_t seen;
    unsigned ver = cfg_version();
    int32_t v = __atomic_load_n(&at, __ATOMIC_RELAXED);
    if (v && ver == __atomic_load_n(&seen, __ATOMIC_RELAXED)) return v;
    double pc = cfg_double("MKW_TRIGGER_THRESHOLD");
    v = (int32_t)((pc < 1 ? 1 : pc > 95 ? 95 : pc) * 327.68);
    __atomic_store_n(&at, v, __ATOMIC_RELAXED);
    __atomic_store_n(&seen, ver, __ATOMIC_RELAXED);
    return v;
}

// The dead zone of a gamepad's stick (right: the right one). MKW_STICK_DEADZONE when the player set it; else, for an
// Xbox controller, Microsoft's own values for its sticks (XINPUT_GAMEPAD_LEFT_THUMB_DEADZONE 7849 and _RIGHT_ 8689 of
// 32767: 24 % and 26.5 %), which do not come back to the centre as a Nintendo stick does. An Xbox Elite Series 2 on
// Linux (xone, 17/11/2026) came to rest at 11-21 % of full tilt after a release and stayed there, the same value for up
// to 7.6 s (an input recording): past the 8 % default the course select's cursor kept going on its own, in whichever
// direction the stick settled; at 25 it stopped. Steam's virtual gamepad (Steam Input, Big Picture) is left at the
// default: Steam has applied its own dead zone already.
static float dead_zone_for(SDL_Gamepad *g, int right) {
    const char *set = cfg_get("MKW_STICK_DEADZONE");
    if (set && *set) return dead_zone_get();
    SDL_GamepadType t = SDL_GetGamepadType(g);
    if ((t == SDL_GAMEPAD_TYPE_XBOX360 || t == SDL_GAMEPAD_TYPE_XBOXONE) && SDL_GetGamepadVendor(g) != 0x28de)
        return (right ? 8689 : 7849) / (float)STICK_MAX;
    return dead_zone_get();
}

// A stick's two axes (SDL's, y down) as the game's (y up): a round dead zone d around the centre, and the tilt past it
// rescaled to the whole range, so a worn stick that rests off centre stays still without losing the small moves just
// outside it (the old one was per axis, 2500 of 32767, and jumped from 0 to 2500).
static void stick(int16_t x, int16_t y, float d, int32_t out[2]) {
    float fx = (x < -STICK_MAX ? -STICK_MAX : x) / (float)STICK_MAX;
    float fy = (y < -STICK_MAX ? -STICK_MAX : y) / (float)STICK_MAX;
    float m = sqrtf(fx * fx + fy * fy);
    if (m <= d) {
        out[0] = out[1] = 0;
        return;
    }
    float s = ((m > 1 ? 1 : m) - d) / (1 - d) / m;
    out[0] = (int32_t)lrintf(fx * s * STICK_MAX);
    out[1] = -(int32_t)lrintf(fy * s * STICK_MAX);
}

// Players 2-8 (input_poll_player): one gamepad each, given in connection order to the first player without one; player
// 1's is `pad`. A player keeps the slot while the gamepad stays connected. Under lock.
static SDL_Gamepad *extra[INPUT_MAX_PLAYERS];   // [0] unused
static int extra_rumble[INPUT_MAX_PLAYERS], extra_east_a[INPUT_MAX_PLAYERS];

static int pad_is_open(SDL_JoystickID id) {
    if (pad && SDL_GetGamepadID(pad) == id) return 1;
    for (int p = 1; p < INPUT_MAX_PLAYERS; p++)
        if (extra[p] && SDL_GetGamepadID(extra[p]) == id) return 1;
    return 0;
}

// Steam Input (#882; from totk-pc-recomp 2dbdcf9, MIT): a game Steam starts gets SDL_GAMECONTROLLER_IGNORE_DEVICES, the
// vendor/product pairs of the controllers Steam reads itself, and sees Steam's virtual gamepads in their place. Those
// have no motion sensors (on Windows they are plain "XInput Controller" pads), so a Steam Deck, a Steam Controller or a
// DualSense under Steam Input gave no gyro. steam_reveal keeps the list and clears the hint so SDL lists those
// controllers too; scan_pads never makes one a player (Steam's virtual pad already is, with Steam's remapping, and the
// controller would play twice), and motion_source reads player 1's gyro and accelerometer from the first of them that
// has both. Only player 1: nothing tells which hidden controller is behind which virtual pad.
enum { STEAM_HIDDEN_MAX = 64 };
static uint16_t steam_hidden[STEAM_HIDDEN_MAX][2];   // vendor, product
static int steam_hidden_n;
static SDL_Gamepad *motion_extra;    // the hidden controller opened for player 1's sensors only, NULL none
static uint64_t next_motion_scan;

// Before SDL_Init. The list is "0xVVVV/0xPPPP,..." (SDL's own format); the environment outranks a hint of normal
// priority, so the empty one goes in with SDL_HINT_OVERRIDE.
static void steam_reveal(void) {
    const char *e = getenv("SDL_GAMECONTROLLER_IGNORE_DEVICES");
    if (!e || !*e) return;
    for (const char *s = e; *s && steam_hidden_n < STEAM_HIDDEN_MAX;) {
        unsigned v, p;
        int used = 0;
        if (sscanf(s, " %x/%x%n", &v, &p, &used) == 2 && used > 0) {
            steam_hidden[steam_hidden_n][0] = (uint16_t)v;
            steam_hidden[steam_hidden_n][1] = (uint16_t)p;
            steam_hidden_n++;
            s += used;
        }
        const char *c = strchr(s, ',');
        if (!c) break;
        s = c + 1;
    }
    if (!steam_hidden_n) return;
    SDL_SetHintWithPriority(SDL_HINT_GAMECONTROLLER_IGNORE_DEVICES, "", SDL_HINT_OVERRIDE);
    rt_log("input: Steam Input hides %d controller type(s); players stay on Steam's virtual gamepads, player 1's "
           "motion is read from the controller itself", steam_hidden_n);
}

// The ids the device itself reports: SDL_GetGamepadVendorForID gives a Steam virtual pad the ids of the controller
// behind it, which would make it look like one Steam hid; the GUID keeps the device's own.
static void raw_ids(SDL_JoystickID id, uint16_t *v, uint16_t *p) {
    SDL_GetJoystickGUIDInfo(SDL_GetGamepadGUIDForID(id), v, p, NULL, NULL);
}

static int steam_hidden_id(SDL_JoystickID id) {
    uint16_t v, p;
    raw_ids(id, &v, &p);
    for (int i = 0; i < steam_hidden_n; i++)
        if (steam_hidden[i][0] == v && steam_hidden[i][1] == p) return 1;
    return 0;
}

// Steam's virtual gamepad as SDL sees it on Linux: Valve's vendor id with product 0x11ff in the device's own ids
// (SDL_IsJoystickSteamVirtualGamepad is not public). On Windows it is an XInput pad with neither.
static int steam_virtual(SDL_Gamepad *g) {
    uint16_t v, p;
    raw_ids(SDL_GetGamepadID(g), &v, &p);
    return v == 0x28de && p == 0x11ff;
}

static int has_motion(SDL_Gamepad *g) {
    return SDL_GamepadHasSensor(g, SDL_SENSOR_GYRO) && SDL_GamepadHasSensor(g, SDL_SENSOR_ACCEL);
}

// Under lock: the gamepad player 1's sensors are read from. Its own when it has a gyro and an accelerometer and is not
// Steam's virtual pad (newer Steam clients give that one motion already corrected by Steam and gated by the layout), or
// when Steam hid nothing; otherwise the first controller Steam hid that has both, looked for once a RESCAN_MS (one
// without them is not opened again until it reconnects), and the pad's own while there is none.
static SDL_Gamepad *motion_source(SDL_Gamepad *g) {
    static SDL_JoystickID rejected[8];
    if (motion_extra && !SDL_GamepadConnected(motion_extra)) {
        rt_log("input: \"%s\" (motion only) disconnected", SDL_GetGamepadName(motion_extra));
        SDL_CloseGamepad(motion_extra);
        motion_extra = NULL;
    }
    if (!steam_hidden_n || (has_motion(g) && !steam_virtual(g))) {
        if (motion_extra) { SDL_CloseGamepad(motion_extra); motion_extra = NULL; }
        return g;
    }
    if (!motion_extra && plat_now_ns() / 1000000u >= next_motion_scan) {
        next_motion_scan = plat_now_ns() / 1000000u + RESCAN_MS;
        int n = 0;
        SDL_JoystickID *ids = SDL_GetGamepads(&n);
        for (int i = 0; ids && i < n && !motion_extra; i++) {
            int seen = 0;
            for (int r = 0; r < 8; r++) seen |= rejected[r] == ids[i];
            if (seen || pad_is_open(ids[i]) || !steam_hidden_id(ids[i])) continue;
            SDL_Gamepad *h = SDL_OpenGamepad(ids[i]);
            if (h && has_motion(h)) {
                motion_extra = h;
                uint16_t v, p;
                raw_ids(ids[i], &v, &p);
                rt_log("input: player 1 motion from \"%s\" (%04x:%04x), the controller behind Steam Input's gamepad",
                       SDL_GetGamepadName(h), v, p);
            } else {
                if (h) SDL_CloseGamepad(h);
                memmove(rejected + 1, rejected, sizeof rejected - sizeof rejected[0]);
                rejected[0] = ids[i];
            }
        }
        SDL_free(ids);
    }
    return motion_extra ? motion_extra : g;
}

static void pad_adopt(void);
static void pad_p2_follow(void);
static void pads_trade(int a, int b);

// A joystick of vJoy: another program feeds it, or nothing does, and SDL lists it in any order among the real ones. #1553: two
// of them took players 3 and 4, and the controllers turned on next were 5 and 6.
#define PAD_TAKEN "mkw.taken"   // property of an open gamepad: somebody pressed it or moved it in the menu, it keeps its player
static int pad_feeder(SDL_JoystickID id) {
    uint16_t v, p;
    raw_ids(id, &v, &p);
    return v == 0x1234 && p == 0xbead;
}

static int pad_idle_feeder(SDL_Gamepad *g) {
    return g && pad_feeder(SDL_GetGamepadID(g)) && !SDL_GetBooleanProperty(SDL_GetGamepadProperties(g), PAD_TAKEN, false);
}

static void pad_taken(SDL_Gamepad *g) {
    if (pad_idle_feeder(g)) SDL_SetBooleanProperty(SDL_GetGamepadProperties(g), PAD_TAKEN, true);
}

// The button labels of player p's gamepad g (NULL: they have none), for the button icons.
static void labels_set(int p, SDL_Gamepad *g) {
    for (int i = 0; i < 4; i++) {
        SDL_GamepadButtonLabel lb = g ? SDL_GetGamepadButtonLabel(g, pad_sdl[PAD_SOUTH + i]) : SDL_GAMEPAD_BUTTON_LABEL_UNKNOWN;
        plat_xchg32(&pad_labels[p][i], lb == SDL_GAMEPAD_BUTTON_LABEL_A          ? PAD_LABEL_A
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_B        ? PAD_LABEL_B
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_X        ? PAD_LABEL_X
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_Y        ? PAD_LABEL_Y
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_CROSS    ? PAD_LABEL_CROSS
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_CIRCLE   ? PAD_LABEL_CIRCLE
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_SQUARE   ? PAD_LABEL_SQUARE
                                       : lb == SDL_GAMEPAD_BUTTON_LABEL_TRIANGLE ? PAD_LABEL_TRIANGLE
                                                                                 : PAD_LABEL_NONE);
    }
}

// Player 1 has no gamepad any more: what the menu shows of it.
static void pad_lost(void) {
    plat_xchg32(&pad_ds5, 0);
    plat_xchg32(&pad_hd_kind, -1);
    plat_xchg32(&pad_hd_bt, 0);
    plat_mutex_lock(&pad_info_lock);
    pad_info_name[0] = 0;
    plat_mutex_unlock(&pad_info_lock);
    plat_xchg32(&pad_layout_shown, -1);
    plat_xchg32(&pad_dz_shown, -1);
    labels_set(0, NULL);
}

// Player p's (2-8) new gamepad: its rumble and layout.
static void extra_adopt(int p) {
    SDL_Gamepad *g = extra[p];
    extra_rumble[p] = SDL_GetBooleanProperty(SDL_GetGamepadProperties(g), SDL_PROP_GAMEPAD_CAP_RUMBLE_BOOLEAN, false);
    extra_east_a[p] = SDL_GetGamepadButtonLabel(g, SDL_GAMEPAD_BUTTON_EAST) == SDL_GAMEPAD_BUTTON_LABEL_A;
    labels_set(p, g);
}

// Close the gamepads that went away and open the new ones (player 1 first, then the first free player; vJoy's after the
// others, and a controller that comes later takes the player of one nobody used); logs each change.
static void scan_pads(void) {
    pad_p2_follow();
    if (pad && !SDL_GamepadConnected(pad)) {
        renhdrum_detach(pad);
        SDL_CloseGamepad(pad); pad = NULL; sensor_pad[0] = 0; sensor_ok[0] = 0;
        shake_pad_lost(0);
        pad_lost();
        rt_log("input: gamepad disconnected");
    }
    for (int p = 1; p < INPUT_MAX_PLAYERS; p++)
        if (extra[p] && !SDL_GamepadConnected(extra[p])) {
            SDL_CloseGamepad(extra[p]); extra[p] = NULL; sensor_pad[p] = 0; sensor_ok[p] = 0;
            shake_pad_lost(p);
            labels_set(p, NULL);
            rt_log("input: gamepad of player %d disconnected", p + 1);
        }
    input_wheel_map();
    int n = 0;
    SDL_JoystickID *ids = SDL_GetGamepads(&n);
    const char *p2_cfg = cfg_get("MKW_PAD_P2");
    int pad_p2 = p2_cfg && atoi(p2_cfg) > 0;
    for (int k = 0; ids && k < 2 * n; k++) {
        int i = k % n, fed = k >= n;
        if (pad_is_open(ids[i]) || steam_hidden_id(ids[i])) continue;   // Steam's virtual pad plays for it (#882)
        if (pad_feeder(ids[i]) != fed) continue;
        int p = pad_p2 ? 1 : 0;
        while (p < INPUT_MAX_PLAYERS && (p ? extra[p] != NULL : pad != NULL)) p++;
        if (p == INPUT_MAX_PLAYERS) break;
        SDL_Gamepad *g = SDL_OpenGamepad(ids[i]);
        if (!g) continue;
        if (!p) { pad = g; pad_adopt(); renhdrum_attach(pad); continue; }
        extra[p] = g;
        extra_adopt(p);
        rt_log("input: gamepad \"%s\" for player %d (%s)", SDL_GetGamepadName(g), p + 1,
               extra_rumble[p] ? "rumble" : "no rumble");
        for (int q = pad_p2 ? 1 : 0; !fed && q < p; q++)
            if (pad_idle_feeder(q ? extra[q] : pad)) { pads_trade(q, p); break; }
    }
    SDL_free(ids);
}

// The HDrumble page's kind of controller: which rows and which picture it shows.
static int classify_hd_pad(SDL_Gamepad *g) {
    SDL_GamepadType t = SDL_GetGamepadType(g);
    uint16_t vid = SDL_GetGamepadVendor(g);
    const char *nm = SDL_GetGamepadName(g);
    if (t == SDL_GAMEPAD_TYPE_PS5) return HDR_PAD_DUALSENSE;
    if (t == SDL_GAMEPAD_TYPE_PS4) return HDR_PAD_DS4;
    if (t == SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO || t == SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_PAIR ||
        t == SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_LEFT || t == SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_RIGHT)
        return HDR_PAD_SWITCH;
    if (t == SDL_GAMEPAD_TYPE_XBOX360) return HDR_PAD_XBOX360;
    if (vid == 0x28de) return HDR_PAD_STEAM;
    if (vid == 0x04b4 || (nm && strstr(nm, "Flydigi"))) return HDR_PAD_FLYDIGI;
    return HDR_PAD_XBOX;
}

// Player 1's new gamepad: its rumble, button labels and layout.
static void pad_adopt(void) {
    pad_rumble = SDL_GetBooleanProperty(SDL_GetGamepadProperties(pad), SDL_PROP_GAMEPAD_CAP_RUMBLE_BOOLEAN, false);
    pad_east_a = SDL_GetGamepadButtonLabel(pad, SDL_GAMEPAD_BUTTON_EAST) == SDL_GAMEPAD_BUTTON_LABEL_A;
    labels_set(0, pad);
    plat_xchg32(&pad_ds5, SDL_GetGamepadType(pad) == SDL_GAMEPAD_TYPE_PS5);
    plat_xchg32(&pad_hd_kind, classify_hd_pad(pad));
    plat_xchg32(&pad_hd_bt, SDL_GetGamepadConnectionState(pad) == SDL_JOYSTICK_CONNECTION_WIRELESS ? 1 : 0);
    const char *gname = SDL_GetGamepadName(pad);
    plat_mutex_lock(&pad_info_lock);
    snprintf(pad_info_name, sizeof pad_info_name, "%s", gname ? gname : "");
    plat_mutex_unlock(&pad_info_lock);
    plat_xchg32(&pad_layout_reset, 1);   // the layout is the game side's (glock): its next poll picks again
    uint16_t rv, rp;
    raw_ids(SDL_GetGamepadID(pad), &rv, &rp);
    rt_log("input: gamepad \"%s\" %04x:%04x%s (%s, %s, east button %s)", SDL_GetGamepadName(pad), rv, rp,
           steam_virtual(pad) ? " Steam Input" : "", pad_rumble ? "rumble" : "no rumble",
           has_motion(pad) ? "gyro and accelerometer" : "no motion sensors", pad_east_a ? "labelled A" : "not labelled A");
    const char *set = cfg_get("MKW_STICK_DEADZONE");
    plat_xchg32(&pad_dz_shown, (int32_t)lroundf(dead_zone_for(pad, 0) * 1000));
    rt_log("input: stick dead zones %.1f %% left, %.1f %% right (%s)", dead_zone_for(pad, 0) * 100,
           dead_zone_for(pad, 1) * 100, set && *set ? "MKW_STICK_DEADZONE" : "this controller's default; MKW_STICK_DEADZONE sets one");
}

static SDL_Gamepad **pad_slot(int p) { return p ? &extra[p] : &pad; }

// The player whose script lines each one gets: they follow the controller they press for (input_pads_trade)
static volatile int32_t script_seat[INPUT_MAX_PLAYERS] = {0, 1, 2, 3, 4, 5, 6, 7};

static int pad_p2_on(void) {
    const char *e = cfg_get("MKW_PAD_P2");
    return e && atoi(e) > 0;
}

// The first player with a gamepad of its own: player 2 with MKW_PAD_P2.
static int pad_first(void) { return pad_p2_on() ? 1 : 0; }

int input_pad_can_move_up(int p) {
    plat_mutex_lock(&lock);
    int ok = state == 1 && p > pad_first() && p < INPUT_MAX_PLAYERS && *pad_slot(p) && SDL_GamepadConnected(*pad_slot(p));
    plat_mutex_unlock(&lock);
    return ok;
}

// Under lock: players a and b trade gamepads (either may have none).
static void pads_trade(int a, int b) {
    int at[2] = {a, b};
    if ((!a || !b) && pad) renhdrum_detach(pad);   // RenHDrum plays player 1's gamepad: it follows the trade
    for (int i = 0; i < 2; i++)   // the game stops a rumble on the player that has the gamepad: the one left behind would go on
        if (*pad_slot(at[i])) SDL_RumbleGamepad(*pad_slot(at[i]), 0, 0, 0), SDL_RumbleGamepadTriggers(*pad_slot(at[i]), 0, 0, 0);
    SDL_Gamepad *g = *pad_slot(a);
    *pad_slot(a) = *pad_slot(b), *pad_slot(b) = g;
    for (int i = 0; i < 2; i++) {
        int p = at[i];
        shake_pad_lost(p);
        sensor_pad[p] = 0, sensor_ok[p] = 0;   // the motion thread sets its sensors up again
        g = *pad_slot(p);
        if (!p) {
            if (g) pad_adopt(), renhdrum_attach(g);
            else pad_lost();
        } else if (g) extra_adopt(p);
        else labels_set(p, NULL);
        rt_log("input: player %d now has %s%s%s", p + 1, g ? "gamepad \"" : "no gamepad", g ? SDL_GetGamepadName(g) : "", g ? "\"" : "");
    }
}

int input_pad_swap(int a, int b) {
    if (a == b || a < 0 || b < 0 || a >= INPUT_MAX_PLAYERS || b >= INPUT_MAX_PLAYERS) return 0;
    plat_mutex_lock(&lock);
    int ok = state == 1 && a >= pad_first() && b >= pad_first() && (*pad_slot(a) || *pad_slot(b));
    if (ok) {
        pad_taken(*pad_slot(a)), pad_taken(*pad_slot(b));   // as they were put by hand
        pads_trade(a, b);
        if (pads_thread) snap_publish_locked(0);   // the next poll reads the players as they are now, not a sample from before
    }
    plat_mutex_unlock(&lock);
    return ok;
}

// The game had two of its players trade controllers (nn::hid SwapNpadAssignment: at its title screen the controller that
// starts the game becomes player 1's). The gamepads trade here, so that all the host does for player 1 stays with the
// controller in their hands: the keyboard beside it, motion, the host's own buttons (22/12/2026: a Flydigi
// Apex 5 listed after another XInput device played as player 1 without any of them). 0 and nothing done when either has
// no gamepad, for player 1 with MKW_PAD_P2, and, with several people playing, while player 1 is on the keyboard: it is
// they who change seats then, not the gamepad beside them. The caller changes who reads what itself in those cases.
int input_pads_trade(int a, int b, int several) {
    if (a == b || a < 0 || b < 0 || a >= INPUT_MAX_PLAYERS || b >= INPUT_MAX_PLAYERS) return 0;
    int keys = several && (!a || !b) && plat_cas32(&last_device, 0, 0) == INPUT_DEVICE_KEYBOARD;
    plat_mutex_lock(&lock);
    int ok = state == 1 && !keys && a >= pad_first() && b >= pad_first() && *pad_slot(a) && *pad_slot(b);
    if (ok) {
        pads_trade(a, b);
        int32_t seat = script_seat[a];
        plat_xchg32(&script_seat[a], script_seat[b]), plat_xchg32(&script_seat[b], seat);
        if (pads_thread) snap_publish_locked(0);   // as input_pad_swap
    }
    plat_mutex_unlock(&lock);
    return ok;
}

// Under lock: MKW_PAD_P2 turned on or off while the game runs (the Controls row) moves the open gamepad at once instead
// of at its next reconnection: on, player 1's goes to the first player without one (the keyboard stays player 1's);
// off, player 2's comes back to player 1 if player 1 has none. Help forum on Discord, 02/12/2026: keyboard + one
// controller for two players was only in mkw.ini.
static void pad_p2_follow(void) {
    static int was = -1;
    int on = pad_p2_on();
    if (on == was) return;
    int first = was < 0;
    was = on;
    if (first) return;   // at the start scan_pads already places the gamepads by the setting
    if (on && pad) {
        for (int p = 1; p < INPUT_MAX_PLAYERS; p++)
            if (!extra[p]) { pads_trade(0, p); return; }
    } else if (!on && !pad && extra[1]) {
        pads_trade(0, 1);
    }
}

// glock held: the layout of player 1's gamepad (east_a: its east button is labelled A), picked again when a setting
// or the gamepad changed; logs each change. east_a is compared too: the sample a poll holds can still be the gamepad
// before when it finds the reset.
static int pad_layout_get(int east_a) {
    static int east_seen = -1;
    unsigned ver = cfg_version();
    if (plat_xchg32(&pad_layout_reset, 0)) pad_layout = -1;
    if (pad_layout >= 0 && ver == pad_layout_seen && east_a == east_seen) return pad_layout;
    pad_layout_seen = ver, east_seen = east_a;
    int was = pad_layout;
    const char *set = cfg_value("MKW_PAD_LAYOUT");
    pad_layout = input_pad_layout_pick(set, east_a);
    if (pad_layout != was)
        rt_log("input: gamepad layout %s (pad_layout = %s)", pad_layout == PAD_LAYOUT_XBOX ? "xbox" : "nintendo", set);
    plat_xchg32(&pad_layout_shown, pad_layout);
    return pad_layout;
}

// The MKW_BIND_* values last applied, one per line; the tables are built again when one changes (the menu's remapping rows write
// them while the game runs). Under lock.
static unsigned binds_seen = ~0u;
static char binds_applied[4096];

static void binds_refresh(void) {
    unsigned v = cfg_version();
    if (v == binds_seen) return;
    binds_seen = v;
    char now[sizeof binds_applied];
    size_t len = 0;
    for (int a = 0; a < ACTION_COUNT; a++) {
        char var[32];
        snprintf(var, sizeof var, "MKW_BIND_%s", input_action_name(a));
        const char *s = cfg_get(var);
        len += (size_t)snprintf(now + len, len < sizeof now ? sizeof now - len : 0, "%s\n", s ? s : "");
    }
    if (!strcmp(now, binds_applied)) return;
    memcpy(binds_applied, now, sizeof now);
    input_map_configure();
}

// MKW_VIRTUAL_PADS=N (1-8): N virtual SDL gamepads, opened like real ones after them, to try local multiplayer without
// controllers. They have no input of their own: the script's "p<N>" lines press for their players.
static void attach_virtual_pads(void) {
    const char *e = cfg_get("MKW_VIRTUAL_PADS");
    int n = e ? atoi(e) : 0;
    if (n <= 0) return;
    if (n > INPUT_MAX_PLAYERS) n = INPUT_MAX_PLAYERS;
    for (int i = 0; i < n; i++) {
        SDL_VirtualJoystickDesc d;
        SDL_INIT_INTERFACE(&d);
        d.type = SDL_JOYSTICK_TYPE_GAMEPAD;
        d.naxes = SDL_GAMEPAD_AXIS_COUNT;
        d.nbuttons = SDL_GAMEPAD_BUTTON_COUNT;
        d.name = "MKW virtual gamepad";
        if (!SDL_AttachVirtualJoystick(&d)) rt_fatal("input: MKW_VIRTUAL_PADS: cannot attach gamepad %d (%s)", i + 1, SDL_GetError());
    }
    rt_log("input: %d virtual gamepads (MKW_VIRTUAL_PADS)", n);
}

int input_gamepads_init(void) {
    renhdrum_sdl_hints();
    return SDL_InitSubSystem(SDL_INIT_GAMEPAD);
}

static void start(void) {
    plat_mutex_lock(&glock);
    binds_refresh();
    plat_mutex_unlock(&glock);
    const char *e = cfg_get("MKW_INPUT");
    if (e && !strcmp(e, "none")) { state = -1; rt_log("input: disabled (MKW_INPUT=none)"); return; }
    input_wheel_hint();
    steam_reveal();
    // Before the gamepads: SDL adds a DirectInput wheel's force feedback to its haptic list only while the joystick
    // scan runs with the haptic subsystem already up (SDL_dinputhaptic.c skips game controllers when it starts after
    // the joysticks), so a haptic subsystem started later finds no wheel to drive (wheel_ffb.c, a T248, 28/11/2026)
    if (cfg_bool("MKW_WHEEL") && cfg_bool("MKW_WHEEL_FFB_ON") && !SDL_InitSubSystem(SDL_INIT_HAPTIC))
        rt_log("input: SDL haptic init failed (%s): no wheel force feedback", SDL_GetError());
    if (!input_gamepads_init()) { state = -1; rt_log("input: SDL gamepad init failed (%s), keyboard only", SDL_GetError()); }
    else state = 1;
    if (state == 1) {
        attach_virtual_pads();
        switch2_start();   // Switch 2 controllers over Bluetooth, as virtual gamepads (MKW_SWITCH2)
        renhdrum_start();  // HD Rumble and DualSense haptics for player 1's gamepad (MKW_RENHDRUM), before it is opened
        scan_pads();
        if (thread_mode()) {   // MKW_INPUT_THREAD: the first sample here, before any poll asks for one
            pads_spawn();
            snap_publish_locked(0);
        }
        input_power_start();   // its own thread: the low battery notice
        wheel_ffb_start();     // its own thread: a racing wheel's force feedback, idle without one
        if (!pad) rt_log("input: no gamepad (keyboard only until one is connected)");
    }
    if (state == -1) state = 2;   // keyboard only
}

static void stick_bits(uint64_t *b, int32_t x, int32_t y, int first) {
    if (x < -STICK_DIR) *b |= 1ull << (first + 0);
    if (y > STICK_DIR) *b |= 1ull << (first + 1);
    if (x > STICK_DIR) *b |= 1ull << (first + 2);
    if (y < -STICK_DIR) *b |= 1ull << (first + 3);
}

static void pick(int32_t *x, int32_t *y, int32_t kx, int32_t ky) {
    int64_t a = (int64_t)*x * *x + (int64_t)*y * *y, b = (int64_t)kx * kx + (int64_t)ky * ky;
    if (b > a) { *x = kx; *y = ky; }
}

// MKW_INPUT_STALL_LOG=1 (diagnosis): a line for every step of reading the gamepads that took over 3 ms, up to 400 of
// them: a poll's wait for one of this file's locks, the once-a-second scan (SDL_GetGamepads, opens and closes) and
// SDL_UpdateGamepads, on whichever thread runs them (the pads' thread, or the poll's own with MKW_INPUT_THREAD=0 and
// for a racing wheel). It found what MKW_INPUT_THREAD is for; with the thread on, the lines that are left say how
// long SDL kept the pads' thread, not the game.
static int stall_log(void) {
    static int on = -1;
    if (on < 0) on = rt_knob("INPUT_STALL_LOG", "0") > 0;
    return on;
}

static void stall_note(const char *what, uint64_t t0) {
    static volatile int32_t n;
    uint64_t ns = plat_now_ns() - t0;
    if (ns < 3000000ull || n >= 400) return;
    plat_inc32(&n);
    rt_log("input: stall: %s took %.1f ms (at %llu ms)", what, ns / 1e6, (unsigned long long)(t0 / 1000000u));
}

// Under lock, state 1: look for new or lost gamepads once a second, then read every open one.
static void pads_update(void) {
    int diag = stall_log();
    uint64_t t0 = plat_now_ns(), now_ms = t0 / 1000000u;
    if (now_ms >= next_scan) {
        next_scan = now_ms + RESCAN_MS;
        scan_pads();
        if (diag) stall_note("the gamepad scan (SDL_GetGamepads, opens, closes)", t0);
    }
    uint64_t t1 = diag ? plat_now_ns() : 0;
    SDL_UpdateGamepads();
    if (diag) stall_note("SDL_UpdateGamepads (SDL's joystick lock, its drivers' Detect)", t1);
}

// A poll takes one of this file's locks: with the diagnosis on, how long it waited for it.
static void lock_timed(PlatMutex *m, const char *what) {
    uint64_t t0 = stall_log() ? plat_now_ns() : 0;
    plat_mutex_lock(m);
    if (t0) stall_note(what, t0);
}

// The gamepads start at the first call that needs them. Without `lock` once they have: a poll does not wait for it.
static void ensure_started(void) {
    if (__atomic_load_n(&started, __ATOMIC_ACQUIRE)) return;
    plat_mutex_lock(&lock);
    if (!state) start();
    __atomic_store_n(&started, 1, __ATOMIC_RELEASE);
    plat_mutex_unlock(&lock);
}

// A gamepad arrived or left: open the new ones, close the gone, as the periodic rescan does. The start screen calls
// this from its SDL event loop (it reads its own gamepads for its main page and never polls here); a no-op unless
// the gamepads are running, so hotplug alone never starts the input, its power thread and the Switch 2 handling.
void input_hotplug(void) {
    plat_mutex_lock(&lock);
    if (state == 1) {
        scan_pads();
        if (pads_thread) snap_publish_locked(0);
    }
    plat_mutex_unlock(&lock);
}

// A gamepad's inputs by position (pd[PAD_*] != 0 held).
static void gamepad_physical(SDL_Gamepad *g, uint8_t pd[PAD_COUNT]) {
    for (int p = PAD_SOUTH; p < PAD_ZL; p++) pd[p] = SDL_GetGamepadButton(g, pad_sdl[p]);
    pd[PAD_ZL] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFT_TRIGGER) > trigger_on();
    pd[PAD_ZR] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHT_TRIGGER) > trigger_on();
}

// A gamepad's buttons (Switch bits after the layout and the MKW_BIND_* lines) and sticks. A racing wheel (wheel.h) then
// steers with its angle and adds its pedals, clutch and paddles; player is the one it plays for (-1: the host UI's read,
// which leaves the wheel's state alone).
static void gamepad_read(SDL_Gamepad *g, int player, int layout, uint64_t *b, int32_t sl[2], int32_t sr[2]) {
    uint8_t pd[PAD_COUNT] = {0};
    gamepad_physical(g, pd);
    int wheel = wheel_is(g);
    if (!wheel) wheel_seen_off(g, player);
    if (wheel)   // a paddle the calibration took does only its own action, not what the by-position mapping made it
        for (int p = PAD_SOUTH; p < PAD_ZL; p++)
            if (pd[p] && wheel_claims_button(g, pad_sdl[p])) pd[p] = 0;
    *b |= input_map_pad_buttons(pd, layout);
    stick(SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTX), SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTY), dead_zone_for(g, 0), sl);
    stick(SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTX), SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTY), dead_zone_for(g, 1), sr);
    if (wheel) wheel_read(g, player, b, sl);
}

int input_wheel_locked(void (*fn)(SDL_Gamepad *g, int player, void *ctx), void *ctx) {
    int done = 0;
    plat_mutex_lock(&lock);
    for (int p = 0; state == 1 && p < INPUT_MAX_PLAYERS && !done; p++) {
        SDL_Gamepad *g = p ? extra[p] : pad;
        if (g && SDL_GamepadConnected(g) && wheel_is(g)) fn(g, p, ctx), done = 1;
    }
    plat_mutex_unlock(&lock);
    return done;
}

// ---- the pads' thread (MKW_INPUT_THREAD, above)
// It does what a poll did on the game's thread: the scan once a second, SDL_UpdateGamepads and the read of every open
// gamepad, under `lock`, and publishes the result. A poll asks for a sample and waits for it, so it still gets the
// state as of its own call; polls within SNAP_REUSE_NS of a sample share it (the game reads its players one after the
// other). When the thread does not answer in SNAP_WAIT_MS, SDL is listing devices: the poll takes the last sample, and
// nobody waits again until the thread publishes, so the game runs on with the buttons as they were held for as long as
// SDL takes. Rumble goes the other way: the newest request per player, sent by the thread (SDL_RumbleGamepad is an
// XInputSetState on the caller's thread).
enum { SNAP_WAIT_MS = 4 };
#define SNAP_REUSE_NS 500000ull
typedef struct { uint16_t low, high; uint32_t ms; uint8_t pending; } RumbleReq;   // pending: 1, or 2 with the triggers
static PlatMutex snap_lock = PLAT_MUTEX_INIT;   // a leaf: nothing is called under it but the clock
static PlatCond snap_req = PLAT_COND_INIT, snap_done = PLAT_COND_INIT;
static PadSnap snap[INPUT_MAX_PLAYERS];
static RumbleReq rumble_q[INPUT_MAX_PLAYERS];
static int rumble_waiting;
static uint64_t snap_want, snap_have;   // samples asked for and published
static uint64_t snap_at;                // when the last one was published (ns)
static uint64_t snap_late_at;           // since when the thread has not answered in time (ns); 0: it answers
static int snap_sending;                // the thread is handing rumble or trigger effects to SDL (rumble_nowait)

// MKW_RUMBLE_NOWAIT (default 1; 0 as before; "ab"): a poll does not wait for a new sample while the thread sends rumble,
// but takes the one published just before it. On Linux the upload of an effect to a virtual gamepad (InputPlumber, Steam
// Input) ends when that program answers, and SDL holds its joystick lock meanwhile: in a 24-kart Grand Prix 31 uploads a
// second, 4.0 ms each at the median and 8.2 at most, and the game's main thread, asking for its sample in one of them,
// stood still until the answer or SNAP_WAIT_MS, with no other thread at work (30/12/2026). The sample is as old as the
// one it went on with after SNAP_WAIT_MS; the thread reads a new one as soon as the upload ends.
static int rumble_nowait(void) {
    static int on = -1;
    if (on < 0) on = rt_knob("RUMBLE_NOWAIT", "1");
    return RT_KNOB_ON(on);
}

// Under lock, state 1: every open gamepad as a poll reads it.
static void snap_collect(PadSnap out[INPUT_MAX_PLAYERS]) {
    memset(out, 0, sizeof(PadSnap) * INPUT_MAX_PLAYERS);
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) {
        SDL_Gamepad *g = p ? extra[p] : pad;
        out[p].generation = shake_generation(p);
        if (!g || !SDL_GamepadConnected(g)) continue;
        PadSnap *s = &out[p];
        s->on = 1;
        s->wheel = (uint8_t)(wheel_is(g) != 0);
        s->rumble = (uint8_t)((p ? extra_rumble[p] : pad_rumble) != 0);
        s->east_a = (uint8_t)((p ? extra_east_a[p] : pad_east_a) != 0);
        gamepad_physical(g, s->pd);
        if (memchr(s->pd, 1, sizeof s->pd)) pad_taken(g);
        s->guide = SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_GUIDE);
        s->touch = SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_TOUCHPAD);
        s->ax[0] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTX), s->ax[1] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_LEFTY);
        s->ax[2] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTX), s->ax[3] = SDL_GetGamepadAxis(g, SDL_GAMEPAD_AXIS_RIGHTY);
        s->dz[0] = dead_zone_for(g, 0), s->dz[1] = dead_zone_for(g, 1);
    }
}

// Under lock, state 1: the sample published (it answers the polls that asked up to `want`), then the rumble they queued.
static void snap_publish_locked(uint64_t want) {
    static PadSnap out[INPUT_MAX_PLAYERS];   // `lock`
    static volatile int32_t n_late;
    RumbleReq rq[INPUT_MAX_PLAYERS];
    uint8_t force[DS5_EFFECTS];
    snap_collect(out);
    plat_mutex_lock(&snap_lock);
    int force_send = force_new;
    force_new = 0;
    memcpy(force, force_out, sizeof force);
    memcpy(rq, rumble_q, sizeof rq);
    memset(rumble_q, 0, sizeof rumble_q);
    rumble_waiting = 0;
    int sending = force_send;
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) sending |= rq[p].pending;
    snap_sending = sending != 0;
    memcpy(snap, out, sizeof snap);
    if (want > snap_have) snap_have = want;
    uint64_t now = plat_now_ns(), late = snap_late_at;
    snap_at = now, snap_late_at = 0;
    plat_cond_broadcast(&snap_done);
    plat_mutex_unlock(&snap_lock);
    if (late && plat_inc32(&n_late) <= 64)
        rt_log("input: the gamepads were not read for %.0f ms (SDL was listing devices, or the pads' thread did not run): "
               "the game went on with the sample it had", (now - late) / 1e6);
    if (force_send && pad && out[0].on && pad_ds5) SDL_SendGamepadEffect(pad, force, sizeof force);
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) {
        SDL_Gamepad *g = p ? extra[p] : pad;
        if (!rq[p].pending || !g || !out[p].on || !out[p].rumble) continue;
        SDL_RumbleGamepad(g, rq[p].low, rq[p].high, rq[p].ms);
        if (rq[p].pending == 2) SDL_RumbleGamepadTriggers(g, rq[p].high, rq[p].high, rq[p].ms);   // unsupported pads return false: ignored
    }
    if (!sending) return;
    plat_mutex_lock(&snap_lock);
    snap_sending = 0;
    plat_mutex_unlock(&snap_lock);
}

static void pads_main(void *arg) {
    (void)arg;
    plat_thread_priority(PLAT_PRIO_HIGHEST);   // microseconds of work per frame, and the game's thread waits for them
    for (;;) {
        plat_mutex_lock(&snap_lock);
        while (snap_have >= snap_want && !rumble_waiting && !pads_stop) plat_cond_wait_ms(&snap_req, &snap_lock, 1000);
        uint64_t want = snap_want;
        int stop = pads_stop;
        plat_mutex_unlock(&snap_lock);
        if (stop) return;
        plat_mutex_lock(&lock);
        pads_update();   // where a gamepad arriving or leaving is paid for
        snap_publish_locked(want);
        plat_mutex_unlock(&lock);
    }
}

// In start or under lock: the pads' thread, joinable so input_pads_stop can wait for it.
static void pads_spawn(void) {
    pads_stop = 0;
    pads_handle = plat_thread_new(pads_main, NULL, "pads");
    if (!pads_handle) rt_fatal("input: cannot start the pads' thread");
    plat_xchg32(&pads_thread, 1);
}

// The start screen's SDL_Quit frees the gamepads this thread reads (launcher.cpp; wheel_ffb_shutdown stops its thread
// there for the same reason, #1004): the thread is stopped and joined first, and the game's next poll starts it again.
void input_pads_stop(void) {
    if (!__atomic_load_n(&pads_thread, __ATOMIC_ACQUIRE)) return;
    plat_mutex_lock(&lock);            // no poll or swap publishes meanwhile
    plat_xchg32(&pads_thread, 0);      // polls read SDL themselves until it runs again (slot_begin)
    plat_mutex_lock(&snap_lock);
    pads_stop = 1;
    plat_cond_signal(&snap_req);
    plat_cond_broadcast(&snap_done);   // a poll waiting for a sample goes on with the one it has
    plat_mutex_unlock(&snap_lock);
    plat_mutex_unlock(&lock);          // the thread takes lock after its wait: released before the join
    if (!plat_thread_join_ns(pads_handle, 3000000000ull)) {   // SDL listing devices took up to ~0.9 s (w4p, 01/12/2026)
        rt_log("input: the pads' thread did not stop in 3 s; left running");
        plat_thread_detach(pads_handle);
    }
    pads_handle = NULL;
    plat_xchg32(&pads_again, 1);
}

// snap_lock held: the sample is the thread's last when that is under SNAP_REUSE_NS old, else a new one, waited for
// SNAP_WAIT_MS at most and not at all while the thread is known to be held.
static void snap_fresh_locked(void) {
    uint64_t t0 = plat_now_ns();
    if (t0 - snap_at < SNAP_REUSE_NS) return;
    uint64_t want = ++snap_want;
    plat_cond_signal(&snap_req);
    while (!snap_late_at && snap_have < want && !(snap_sending && rumble_nowait())) {
        plat_cond_wait_ms(&snap_done, &snap_lock, SNAP_WAIT_MS);
        if (snap_have < want && !snap_late_at && plat_now_ns() - t0 >= SNAP_WAIT_MS * 1000000ull) {
            snap_late_at = t0;
            plat_cond_broadcast(&snap_done);   // the other polls waiting go on too
        }
    }
    // A stuck upload may never reach the next publish to report the missed reads. Warn once per sample at 100 ms,
    // well past the 8.2 ms uploads above. A poll that woke for a newer sample can have t0 before snap_at.
    static uint64_t warned_at;
    static int warnings;
    if (snap_sending && !snap_late_at && t0 >= snap_at + 100000000ull && warned_at != snap_at && warnings < 64) {
        uint64_t age = t0 - snap_at;
        warned_at = snap_at;
        warnings++;
        plat_mutex_unlock(&snap_lock);
        rt_log("input: the gamepads were not read for %.0f ms (still sending rumble or trigger effects to SDL): "
               "the game is using the last sample", age / 1e6);
        plat_mutex_lock(&snap_lock);
    }
}

// The start of a poll of player p's gamepad (state 1). 0: *s is its sample, no lock held. 1: the caller reads the
// gamepad from SDL itself, as before, and holds `lock` until it is done: MKW_INPUT_THREAD=0, or a racing wheel's slot
// (wheel.c keeps the memory of the game's own polls: the pulsed accelerator counts them).
static int slot_begin(int p, PadSnap *s) {
    memset(s, 0, sizeof *s);
    if (__atomic_load_n(&pads_again, __ATOMIC_ACQUIRE) && thread_mode()) {   // stopped for the start screen's SDL_Quit
        plat_mutex_lock(&lock);
        if (plat_xchg32(&pads_again, 0) && state == 1) {
            pads_spawn();
            snap_publish_locked(0);
        }
        plat_mutex_unlock(&lock);
    }
    if (thread_on()) {
        plat_mutex_lock(&snap_lock);
        snap_fresh_locked();
        *s = snap[p];
        plat_mutex_unlock(&snap_lock);
        if (!s->on || !s->wheel) return 0;
    }
    lock_timed(&lock, "a poll's wait for input.c's lock");
    return 1;
}

// glock held: a sampled gamepad's buttons (Switch bits after the layout and the MKW_BIND_* lines) and sticks.
static void snap_read(const PadSnap *s, int layout, uint64_t *b, int32_t sl[2], int32_t sr[2]) {
    *b |= input_map_pad_buttons(s->pd, layout);
    stick(s->ax[0], s->ax[1], s->dz[0], sl);
    stick(s->ax[2], s->ax[3], s->dz[1], sr);
}

// Under lock, state 1: player 1's gamepad inputs by position; 0 without a connected gamepad.
static int pad_physical(uint8_t pd[PAD_COUNT]) {
    pads_update();
    if (!pad || !SDL_GamepadConnected(pad)) return 0;
    gamepad_physical(pad, pd);
    return 1;
}

// Under lock and glock, state 1: player 1's gamepad buttons and sticks; 0 without a connected gamepad.
static int pad_read(uint64_t *b, int32_t sl[2], int32_t sr[2]) {
    pads_update();
    if (!pad || !SDL_GamepadConnected(pad)) return 0;
    gamepad_read(pad, 0, pad_layout_get(pad_east_a), b, sl, sr);
    return 1;
}

// glock held, state 1, after slot_begin(0, s) gave `direct`: player 1's gamepad buttons and sticks and its Guide and
// touchpad buttons (NULL: not asked); 0 without a connected gamepad.
static int pad0_read(int direct, const PadSnap *s, uint64_t *b, int32_t sl[2], int32_t sr[2], int *guide, int *touch) {
    if (guide) *guide = 0;
    if (touch) *touch = 0;
    if (direct) {
        if (!pad_read(b, sl, sr)) return 0;
        if (guide) *guide = SDL_GetGamepadButton(pad, SDL_GAMEPAD_BUTTON_GUIDE);
        if (touch) *touch = SDL_GetGamepadButton(pad, SDL_GAMEPAD_BUTTON_TOUCHPAD);
        return 1;
    }
    if (!s->on) return 0;
    snap_read(s, pad_layout_get(s->east_a), b, sl, sr);
    if (guide) *guide = s->guide;
    if (touch) *touch = s->touch;
    return 1;
}

// The hacks' pairs on player 1's controller (input_hack_gate), under lock: the latches, the keys down at the last
// poll and when that was.
static int hack_latch[HACK_PAIRS];
static volatile int32_t hack_keys;
static uint64_t hack_seen_ns;

static void hack_listening(int on[HACK_PAIRS]) {
    if (hacks_locked()) return;   // a plugin's lock (core/hacks/lock.c): turbo and freeze are inert, their pairs the game's
    const char *t = cfg_value("MKW_TURBO");
    on[HACK_KEY_TURBO] = !strcmp(t, "hold") || !strcmp(t, "toggle");
    on[HACK_KEY_FREEZE] = on[HACK_KEY_STEP] = cfg_bool("MKW_FREEZE_KEYS");
    on[HACK_KEY_FINISH] = cfg_bool("MKW_FINISH_KEY") && race_scene_on();   // in the menus Minus + X is the game's
    on[HACK_KEY_HUD] = cfg_bool("MKW_HUD_KEY");
}

// `b` is the controller's own buttons, never the merged input: a keyboard key, a script or a recording mapped to Minus+ZR
// does not fire a hack. With the menu open nothing listens: the latches clear and the menu keeps every button.
static void hack_gate(uint64_t *b) {
    int on[HACK_PAIRS] = {0};
    if (!menu_is_open()) hack_listening(on);
    plat_xchg32(&hack_keys, (int32_t)input_hack_gate(hack_latch, b, on));
    hack_seen_ns = plat_now_ns();
}

// A frozen game (core/hacks/freeze.c) waits in its present and polls no more: after 100 ms without a poll the pad is
// read here, so its pair can start the game again. The pad alone then: the keyboard has its F keys.
int input_pad_hack(int which) {
    if ((unsigned)which >= HACK_PAIRS) return 0;
    int run = __atomic_load_n(&started, __ATOMIC_ACQUIRE) && state == 1;
    plat_mutex_lock(&glock);
    int stale = run && plat_now_ns() - hack_seen_ns > 100000000ull;
    plat_mutex_unlock(&glock);
    if (stale) {   // the sample (or `lock`) first, then glock: a poll's order
        PadSnap s;
        int direct = slot_begin(0, &s);
        plat_mutex_lock(&glock);
        if (plat_now_ns() - hack_seen_ns > 100000000ull) {
            uint64_t b = 0;
            int32_t sl[2], sr[2];
            if (pad0_read(direct, &s, &b, sl, sr, NULL, NULL)) hack_gate(&b);
            else plat_xchg32(&hack_keys, 0), hack_seen_ns = plat_now_ns();
        }
        plat_mutex_unlock(&glock);
        if (direct) plat_mutex_unlock(&lock);
    }
    return (hack_keys >> which) & 1;
}

// Each player has a flag of their own, [0] player 1's, as each lets go of their own buttons: a player the game does not read
// never does, and in a race it reads only the controllers that play.
static volatile int32_t g_plugin[INPUT_MAX_PLAYERS];   // a plugin's overlay has the input (input_plugin below): 0, 1 on, 2 waiting for the release
// Text entry (swkbd_*.c): while it is open the game reads no input, as behind the keyboard applet; after it closes
// the game reads none until every button and stick direction is released, so the press that closed it stays there.
// g_block: 0 off, 1 text entry open, 2 closed, waiting for the release. The cursor is released while it is open.
static volatile int32_t g_block[INPUT_MAX_PLAYERS];
static volatile int32_t g_menu[INPUT_MAX_PLAYERS];   // the in-game menu, the same way (input_menu)

static void block_set(volatile int32_t f[INPUT_MAX_PLAYERS], int on) {
    for (int p = 0; p < INPUT_MAX_PLAYERS; p++) plat_xchg32(&f[p], on ? 1 : 2);
}

static int blocked(int p) { return g_block[p] == 1 || g_menu[p] == 1 || g_plugin[p] == 1; }

// The shake action (B_SHAKE, discussion #1203): by player, plat_now_ns when its key or button went down, 0 while up.
// shake_take takes the bit from the buttons before anything else sees them, as the host's actions are.
static void shake_take(int player, uint64_t *b, int blocked, int pad, int key, uint64_t generation) {
    *b &= ~INPUT_SHAKE_BIT;
    plat_mutex_lock(&shake_lock);
    ShakeState *s = &shake_state[player];
    if (generation == s->generation) s->pad = pad && !blocked;
    s->key = key && !blocked;
    if (!s->pad && !s->key) s->from = 0;
    else if (!s->from) s->from = plat_now_ns() | 1;
    plat_mutex_unlock(&shake_lock);
}

int64_t input_shake_ns(int player) {
    if (player < 0 || player >= INPUT_MAX_PLAYERS) return -1;
    plat_mutex_lock(&shake_lock);
    uint64_t from = shake_state[player].from, now = plat_now_ns();
    plat_mutex_unlock(&shake_lock);
    return from ? (int64_t)(now > from ? now - from : 0) : -1;
}

// One controller can be two players: as itself and as the virtual one of the program that reads it (Steam Input,
// DS4Windows). Its press comes from both, and the second one would close the menu the first one opened: a shortcut that
// comes from another player this soon after is the same press.
#define SHORT_TWIN_NS 150000000ull
static int shortcut_once(int player, int does, uint64_t now) {   // glock held
    static uint64_t at[2];
    static int by[2];
    for (int i = 0; i < 2; i++) {
        if (!(does >> i & 1)) continue;
        if (at[i] && by[i] != player && now - at[i] < SHORT_TWIN_NS) does &= ~(1 << i);
        else at[i] = now, by[i] = player;
    }
    return does;
}

// The controller's shortcuts, any player's: Minus and Plus or the Guide button open and close the menu, L3 and R3 step the
// performance overlay (F10). They never reach the game. What to do once the locks are let go; glock held.
enum { SHORT_MENU = 1, SHORT_OVERLAY = 2 };
static int shortcuts(int player, uint64_t *b, int32_t st[4], int guide, int touch) {
    static int combo_held[INPUT_MAX_PLAYERS], touch_held[INPUT_MAX_PLAYERS], overlay_held[INPUT_MAX_PLAYERS];
    int does = input_menu_gate(&combo_held[player], menu_is_open(), b, st, guide) ? SHORT_MENU : 0;
    // A press of the touchpad (DualShock 4, DualSense) opens or closes the menu too, whatever MKW_MENU_SHORTCUT says:
    // the game has no touchpad (MKW-THWOMP caa4e748, MIT). MKW_MENU_TOUCHPAD=0 turns it off (discussion #1039)
    if (!cfg_bool("MKW_MENU_TOUCHPAD")) touch = 0;
    if (touch && !touch_held[player]) does |= SHORT_MENU;
    touch_held[player] = touch;
    if (input_overlay_gate(&overlay_held[player], b)) does |= SHORT_OVERLAY;
    // A plugin's overlay has the input: the pad's shortcuts are its buttons (the chords stay held, so letting go
    // after it closes toggles nothing); F1 on the keyboard still opens the menu
    return g_plugin[0] == 1 ? 0 : shortcut_once(player, does, plat_now_ns());
}

static void shortcuts_do(int does) {
    if (does & SHORT_MENU) menu_toggle();
    if (does & SHORT_OVERLAY) menu_perf_cycle();
}

static void poll_merged(uint64_t *buttons, int32_t *lx, int32_t *ly, int32_t *rx, int32_t *ry) {
    uint64_t b = 0;
    int32_t sl[2] = {0, 0}, sr[2] = {0, 0};
    ensure_started();
    PadSnap s0 = {0};
    int direct = state == 1 ? slot_begin(0, &s0) : 0, guide = 0, touch = 0;
    uint64_t pad_shake = 0, key_shake = 0;
    uint64_t host_press = 0;   // the host's actions a gamepad button began to press (INPUT_HOST_BITS)
    lock_timed(&glock, "a poll's wait for the game-side lock");
    if (state > 0) {
        binds_refresh();
        uint64_t pb = 0;
        int32_t pl[2] = {0, 0}, pr[2] = {0, 0};
        if (state == 1) {
            pad0_read(direct, &s0, &pb, pl, pr, &guide, &touch);
            static uint64_t host_held;   // under glock
            host_press = pb & INPUT_HOST_BITS & ~host_held;
            host_held = pb & INPUT_HOST_BITS;
            pb &= ~INPUT_HOST_BITS;
            uint64_t pg = pb;   // the pad's buttons less a hack pair (input_hack_gate); pb stays whole for the icons below
            hack_gate(&pg);
            pad_shake = pg & INPUT_SHAKE_BIT;
            if (direct) s0.generation = shake_generation(0);
            b = pg,sl[0] = pl[0], sl[1] = pl[1], sr[0] = pr[0], sr[1] = pr[1];
        }
        uint64_t kb = 0;
        if (ikb_foreground() && kbm_get()) {
            uint8_t down[KEY_COUNT] = {0};
            // Mouse buttons count only while the cursor is captured, and a button already held when the capture began
            // (the click that refocused the window) is ignored until it is released.
            static int was_captured;
            static uint8_t mouse_ignore[KEY_COUNT];
            int cap = ikb_captured();
            for (int k = 1; k < KEY_COUNT; k++) {
                down[k] = ikb_down(k);
                if (k < KEY_MOUSE_L || k > KEY_MOUSE_X2) continue;
                if (cap && !was_captured) mouse_ignore[k] = down[k];
                if (!down[k]) mouse_ignore[k] = 0;
                if (!cap || mouse_ignore[k]) down[k] = 0;
            }
            was_captured = cap;
            uint64_t pointer = pointer_buttons(down);   // before the map: it changes what is held
            kb = input_map_buttons(down) | pointer;
            b |= kb;
            key_shake = kb & INPUT_SHAKE_BIT;
            int32_t k[2];
            input_map_stick(down, 0, k);
            if (k[0] || k[1]) kb |= 1;
            pick(&sl[0], &sl[1], k[0], k[1]);
            input_map_stick(down, 1, k);
            static InputKeyEcho echo;   // the camera keys that only follow the pad's left stick (#52)
            input_key_echo(&echo, pl, k);
            pick(&sr[0], &sr[1], k[0], k[1]);
            mouse_camera(k);
            pick(&sr[0], &sr[1], k[0], k[1]);
        }
        // the device last used, for the button icons (ui/glyphs/glyphs.c): a press, or a stick past a third of its travel
        int pad_moved = pb || abs(pl[0]) > 11000 || abs(pl[1]) > 11000 || abs(pr[0]) > 11000 || abs(pr[1]) > 11000;
        if (kb && !pad_moved) plat_xchg32(&last_device, INPUT_DEVICE_KEYBOARD);
        else if (pad_moved && !kb) plat_xchg32(&last_device, INPUT_DEVICE_PAD);
    }
    shake_take(0, &b, blocked(0), pad_shake != 0, key_shake != 0, s0.generation);
    if (bench_on()) b = 0, sl[0] = sl[1] = sr[0] = sr[1] = 0;   // the benchmark drives alone
    script_apply(&b, sl, sr, script_seat[0]);
    skip_input(&b);
    rec_apply(b, sl, sr);
    int32_t st[4] = {sl[0], sl[1], sr[0], sr[1]};
    // A plugin's filter first (MkwPluginApi.input_filter): what it takes reaches neither the shortcut below nor the game
    plugins_input_filter(0, &b, st, &guide);
    int does = shortcuts(0, &b, st, guide, touch);
    sl[0] = st[0], sl[1] = st[1], sr[0] = st[2], sr[1] = st[3];
    plat_mutex_unlock(&glock);
    if (direct) plat_mutex_unlock(&lock);
    shortcuts_do(does);
    if (host_press && !menu_is_open()) menu_host_press(host_press);   // as their keys do with the menu shut
    stick_bits(&b, sl[0], sl[1], B_SL_LEFT);
    stick_bits(&b, sr[0], sr[1], B_SR_LEFT);
    *buttons = b; *lx = sl[0]; *ly = sl[1]; *rx = sr[0]; *ry = sr[1];
}

int input_cursor_allowed(void) {
    const char *in = cfg_get("MKW_INPUT");
    return !blocked(0) && mouse_sens_get() > 0 && kbm_get() &&
           !(in && !strcmp(in, "none")) && input_touch_mode() != 2;
}

int input_touch_mode(void) {
    touch_cfg();
    const char *in = cfg_get("MKW_INPUT");
    if (!touch_on || blocked(0) || (in && !strcmp(in, "none"))) return 0;
    return mouse_touch_on && kbm_get() ? 2 : 1;
}

void input_block(int on) {
    block_set(g_block, on);
    ikb_cursor_update();
}

// The in-game menu (ui/menu/menu.cpp) blocks the game's input the same way: g_menu 0 closed, 1 open, 2 closed, waiting for
// the release. The cursor is released while it is open, for the menu's mouse.
void input_menu(int open) {
    block_set(g_menu, open);
    if (!open) ikb_menu_closed();   // the capture before Esc comes back
    ikb_cursor_update();
}

// A plugin's overlay with the input (MkwPluginApi.overlay_capture, plugin/plugin_overlay.cpp) blocks the game's input
// as the menu does, and gives it back the same way (gate below).
void input_plugin(int on) {
    block_set(g_plugin, on);
    if (!on) ikb_menu_closed();
    ikb_cursor_update();
}

// MKW_TRIGGER_FORCE in 0..1, and only while player 1 holds a DualSense that RenHDrum does not play: 0 otherwise. Cheap:
// asked for every draw (kart_feel.c wheel_feel_wanted), which then reads the game's camera.
static float trigger_force(void) {
    static volatile uint32_t seen;
    static volatile int32_t pc = -1;
    if (!pad_ds5) return 0;
    unsigned ver = cfg_version();
    if (pc < 0 || ver != seen) {
        double v = cfg_double("MKW_TRIGGER_FORCE");
        plat_xchg32(&pc, (int32_t)(v < 0 ? 0 : v > 100 ? 100 : v));
        __atomic_store_n(&seen, ver, __ATOMIC_RELAXED);
    }
    return pc > 0 && !renhdrum_claims() ? (float)pc / 100 : 0;
}

int input_triggers_wanted(void) { return trigger_force() > 0; }

// The triggers bound to the game's buttons in `mask` (Switch bits), as DRIVE_LEFT | DRIVE_RIGHT. glock held.
static int triggers_bound(uint64_t mask) {
    int layout = pad_layout < 0 ? PAD_LAYOUT_NINTENDO : pad_layout, on = 0;
    for (int i = 0; i < input_map.npads[layout]; i++) {
        PadBinding b = input_map.pads[layout][i];
        if (mask >> b.action & 1) on |= b.pad == PAD_ZL ? DRIVE_LEFT : b.pad == PAD_ZR ? DRIVE_RIGHT : 0;
    }
    return on;
}

// Player 1's force triggers (drive_triggers.h) from what the game was just given: `b` its buttons, lx the left stick's x,
// blocked while a menu, a text entry or a plugin has the input. A pause has no kart camera (kart_feel_poll), whose one
// reader a wheel's force feedback is when there is one. Sent only when it changed, by whoever holds the gamepads.
static void drive_triggers(uint64_t b, int32_t lx, int blocked) {
    static volatile int32_t busy;
    static uint64_t fed_at;
    static DriveState s;
    static uint8_t sent[DS5_EFFECTS];
    static int playing;   // a trigger was left with an effect
    float force = trigger_force();
    if ((force <= 0 && !playing) || plat_cas32(&busy, 1, 0)) return;
    uint64_t now = plat_now_ns();
    if (now - fed_at >= 8000000ull) {   // 125 times a second at most: the game may poll more than once a frame
        fed_at = now;
        WheelFeel f = {0};
        DriveIn in = {.accel = b >> B_A & 1, .brake = b >> B_B & 1, .drift = (b >> B_R | b >> B_ZR) & 1,
                      .steer = (float)lx / STICK_MAX};
        in.driving = force > 0 && !blocked && !wheel_owns_rumble(0) && kart_feel_poll(0, &f);
        in.speed = f.speed, in.air = f.air;
        plat_mutex_lock(&glock);
        in.accel_on = triggers_bound(1ull << B_A), in.brake_on = triggers_bound(1ull << B_B);
        in.drift_on = triggers_bound(1ull << B_R | 1ull << B_ZR);
        plat_mutex_unlock(&glock);
        drive_triggers_step(&s, &in);
        uint8_t fx[DS5_EFFECTS];
        drive_triggers_ds5(&s, force, fx);
        playing = s.side[0].what || s.side[1].what;
        if (memcmp(fx, sent, sizeof fx)) {
            memcpy(sent, fx, sizeof sent);
            if (thread_on()) {
                plat_mutex_lock(&snap_lock);
                memcpy(force_out, fx, sizeof force_out), force_new = 1;
                rumble_waiting = 1;
                plat_cond_signal(&snap_req);
                plat_mutex_unlock(&snap_lock);
            } else {
                plat_mutex_lock(&lock);
                if (state == 1 && pad && pad_ds5) SDL_SendGamepadEffect(pad, fx, sizeof fx);
                plat_mutex_unlock(&lock);
            }
        }
    }
    plat_xchg32(&busy, 0);
}

// What one flag (g_block, g_menu, g_plugin) does to the game's input. State 1 (open): everything is zeroed, 1 returned. State 2
// (closed, waiting for the release): only the buttons held at the first poll after the close stay ignored, each until it
// is let go (and a stick whose direction is among them stays at rest), so the press that closed it does not reach the
// game while a button or stick stuck down (a drifting stick, a virtual pad) cannot keep the other controls dead for
// good (#582); the state ends when none is left. Returns 1 only while the whole input is blocked.
typedef struct { uint64_t held; int armed; } wait_t;

static int gate(volatile int32_t *flag, wait_t *w, uint64_t *buttons, int32_t axes[4]) {
    int32_t k = *flag;
    if (k != 2) {
        w->armed = 0;
        return k == 1;
    }
    if (!w->armed) w->held = *buttons, w->armed = 1;
    else w->held &= *buttons;
    if (!w->held) {
        plat_cas32(flag, 0, 2);
        w->armed = 0;
        return 0;
    }
    *buttons &= ~w->held;
    if (w->held & 0xfull << B_SL_LEFT) axes[0] = axes[1] = 0;
    if (w->held & 0xfull << B_SR_LEFT) axes[2] = axes[3] = 0;
    return 0;
}

// The three of them for one player; 1 while the player's whole input is blocked.
static int gates(int p, uint64_t *buttons, int32_t axes[4]) {
    static wait_t text_wait[INPUT_MAX_PLAYERS], menu_wait[INPUT_MAX_PLAYERS], plugin_wait[INPUT_MAX_PLAYERS];
    int text = gate(&g_block[p], &text_wait[p], buttons, axes);
    int menu = gate(&g_menu[p], &menu_wait[p], buttons, axes);
    int plugin = gate(&g_plugin[p], &plugin_wait[p], buttons, axes);
    if (!text && !menu && !plugin) return 0;
    *buttons = 0;
    axes[0] = axes[1] = axes[2] = axes[3] = 0;
    return 1;
}

void input_poll(uint64_t *buttons, int32_t *lx, int32_t *ly, int32_t *rx, int32_t *ry) {
    lat_input_read();   // MKW_LATENCY: the first read of each frame
    poll_merged(buttons, lx, ly, rx, ry);
    int32_t axes[4] = {*lx, *ly, *rx, *ry};
    int blocked = gates(0, buttons, axes);
    *lx = axes[0]; *ly = axes[1]; *rx = axes[2]; *ry = axes[3];
    drive_triggers(*buttons, *lx, blocked);
}

// The gamepad of a player from 2 on, 0 without one. who: the player a wheel plays for, -1 for the host UI's read.
typedef struct { uint64_t b, generation; int32_t sl[2], sr[2]; int guide, touch; } PadIn;

static int extra_read(int p, int who, PadIn *in) {
    *in = (PadIn){0};
    if (state != 1) return 0;
    PadSnap s;
    int ok = 0, direct = slot_begin(p, &s);
    lock_timed(&glock, "a poll's wait for the game-side lock");
    binds_refresh();
    if (direct) {
        pads_update();
        SDL_Gamepad *g = extra[p];
        if (g && SDL_GamepadConnected(g)) {
            gamepad_read(g, who, input_pad_layout_pick(cfg_value("MKW_PAD_LAYOUT"), extra_east_a[p]), &in->b, in->sl, in->sr);
            in->guide = SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_GUIDE);
            in->touch = SDL_GetGamepadButton(g, SDL_GAMEPAD_BUTTON_TOUCHPAD);
            ok = 1;
        }
    } else if (s.on) {
        snap_read(&s, input_pad_layout_pick(cfg_value("MKW_PAD_LAYOUT"), s.east_a), &in->b, in->sl, in->sr);
        in->guide = s.guide, in->touch = s.touch;
        ok = 1;
    }
    in->generation = direct ? shake_generation(p) : s.generation;
    plat_mutex_unlock(&glock);
    if (direct) plat_mutex_unlock(&lock);
    return ok;
}

// What the host's own menus and text entry read besides player 1's: every other gamepad. Which one is player 1's is the
// order Windows lists them in, and a virtual or forgotten one can come before the one in the player's hands. The host's
// buttons are player 1's; shaking is the pad's own.
static int others_add(uint64_t *b, int32_t sl[2], int32_t sr[2]) {
    int any = 0;
    for (int p = 1; p < INPUT_MAX_PLAYERS; p++) {
        PadIn in;
        if (!extra_read(p, -1, &in)) continue;
        any = 1, *b |= in.b & ~(INPUT_HOST_BITS | INPUT_SHAKE_BIT);
        pick(&sl[0], &sl[1], in.sl[0], in.sl[1]);
        pick(&sr[0], &sr[1], in.sr[0], in.sr[1]);
    }
    return any;
}

void input_poll_ui(uint64_t *buttons, int32_t *lx, int32_t *ly, int32_t *rx, int32_t *ry) {
    poll_merged(buttons, lx, ly, rx, ry);
    int32_t sl[2] = {*lx, *ly}, sr[2] = {*rx, *ry};
    others_add(buttons, sl, sr);
    *lx = sl[0], *ly = sl[1], *rx = sr[0], *ry = sr[1];
}

uint32_t input_player_mask(void) {
    uint32_t m = 1;
    ensure_started();
    if (state != 1) return m;
    if (thread_on()) {
        plat_mutex_lock(&snap_lock);
        snap_fresh_locked();
        for (int p = 1; p < INPUT_MAX_PLAYERS; p++)
            if (snap[p].on) m |= 1u << p;
        plat_mutex_unlock(&snap_lock);
        return m;
    }
    plat_mutex_lock(&lock);
    for (int p = 1; p < INPUT_MAX_PLAYERS; p++)
        if (extra[p] && SDL_GamepadConnected(extra[p])) m |= 1u << p;
    plat_mutex_unlock(&lock);
    return m;
}

// Players 2-8: their gamepad and the script's lines for them. The text entry and the menu block them as they block
// player 1, each until they let go of their own buttons.
void input_poll_player(int player, uint64_t *buttons, int32_t *lx, int32_t *ly, int32_t *rx, int32_t *ry) {
    if (player <= 0) { input_poll(buttons, lx, ly, rx, ry); return; }
    *buttons = 0, *lx = *ly = *rx = *ry = 0;
    if (player >= INPUT_MAX_PLAYERS) return;
    ensure_started();
    PadIn in;
    extra_read(player, player, &in);
    uint64_t b = in.b & ~INPUT_HOST_BITS;   // the host's buttons are player 1's
    shake_take(player, &b, blocked(player), (b & INPUT_SHAKE_BIT) != 0, 0, in.generation);
    if (bench_on()) b = 0;
    script_apply(&b, in.sl, in.sr, script_seat[player]);
    int32_t st[4] = {in.sl[0], in.sl[1], in.sr[0], in.sr[1]};
    plugins_input_filter(player, &b, st, NULL);
    plat_mutex_lock(&glock);
    int does = shortcuts(player, &b, st, in.guide, in.touch);
    plat_mutex_unlock(&glock);
    shortcuts_do(does);
    stick_bits(&b, st[0], st[1], B_SL_LEFT);
    stick_bits(&b, st[2], st[3], B_SR_LEFT);
    gates(player, &b, st);
    *buttons = b; *lx = st[0]; *ly = st[1]; *rx = st[2]; *ry = st[3];
}

int input_pad_read(uint64_t *buttons, int32_t *lx, int32_t *ly) {
    uint64_t b = 0;
    int32_t sl[2] = {0, 0}, sr[2] = {0, 0};
    ensure_started();
    PadSnap s;
    int direct = state == 1 ? slot_begin(0, &s) : 0;
    plat_mutex_lock(&glock);
    if (state > 0) binds_refresh();
    int ok = state == 1 && pad0_read(direct, &s, &b, sl, sr, NULL, NULL);
    plat_mutex_unlock(&glock);
    if (direct) plat_mutex_unlock(&lock);
    ok |= others_add(&b, sl, sr);
    *buttons = b;
    *lx = sl[0];
    *ly = sl[1];
    return ok;
}

// The gamepad alone with both sticks and the Guide button, for a plugin's overlay that has the input
// (MkwOverlay.pad): what input_pad_read gives the menu, and the rest of an MkwPad.
int input_pad_state(uint64_t *buttons, int32_t sticks[4], int *guide) {
    uint64_t b = 0;
    int32_t sl[2] = {0, 0}, sr[2] = {0, 0};
    ensure_started();
    PadSnap s;
    int direct = state == 1 ? slot_begin(0, &s) : 0;
    plat_mutex_lock(&glock);
    if (state > 0) binds_refresh();
    *guide = 0;
    int ok = state == 1 && pad0_read(direct, &s, &b, sl, sr, guide, NULL);
    plat_mutex_unlock(&glock);
    if (direct) plat_mutex_unlock(&lock);
    *buttons = b;
    sticks[0] = sl[0], sticks[1] = sl[1], sticks[2] = sr[0], sticks[3] = sr[1];
    return ok;
}

uint16_t rumble_motor(float a, float curve, float strength) {
    if (!(a > 0) || !(strength > 0)) return 0;
    float v = powf(a > 1 ? 1 : a, curve) * strength * 65535.0f + 0.5f;
    return v >= 65535.0f ? 65535 : (uint16_t)v;
}

int input_last_device(void) {
    int d = (int)plat_cas32(&last_device, 0, 0);
    if (d) return d;
    return (int32_t)plat_cas32(&pad_layout_shown, -1, -1) >= 0 ? INPUT_DEVICE_PAD : INPUT_DEVICE_KEYBOARD;
}

double input_stick_deadzone_default(void) {
    int32_t v = (int32_t)plat_cas32(&pad_dz_shown, -1, -1);
    return v < 0 ? -1 : v / 10.0;
}

int input_pad_layout(void) {
    return (int)plat_cas32(&pad_layout_shown, 0, 0);
}

int input_player_label(int player, int pad_id) {
    if (player < 0 || player >= INPUT_MAX_PLAYERS || pad_id < PAD_SOUTH || pad_id > PAD_NORTH) return PAD_LABEL_NONE;
    return (int)plat_cas32(&pad_labels[player][pad_id - PAD_SOUTH], 0, 0);
}

int input_pad_label(int pad_id) { return input_player_label(0, pad_id); }

void input_map_snapshot(InputMap *m) {
    ensure_started();
    plat_mutex_lock(&glock);
    if (state > 0) binds_refresh();
    *m = input_map;
    plat_mutex_unlock(&glock);
}

int input_capture(int reset, int *id) {
    static uint8_t prev_k[KEY_COUNT], prev_p[PAD_COUNT];
    static int prev_esc;
    uint8_t k[KEY_COUNT] = {0}, p[PAD_COUNT] = {0};
    int fg = ikb_foreground();
    for (int i = 1; i < KEY_COUNT; i++) k[i] = fg && ikb_down(i);
    int esc = fg && ikb_escape();
    ensure_started();
    for (int q = 0; state == 1 && q < INPUT_MAX_PLAYERS; q++) {   // any player's: the bindings are everyone's
        uint8_t pd[PAD_COUNT] = {0};
        PadSnap s;
        if (slot_begin(q, &s)) {
            if (!q) pad_physical(pd);
            else if (extra[q] && SDL_GamepadConnected(extra[q])) gamepad_physical(extra[q], pd);
            plat_mutex_unlock(&lock);
        } else if (s.on) {
            memcpy(pd, s.pd, sizeof pd);
        }
        for (int i = 0; i < PAD_COUNT; i++) p[i] |= pd[i];
    }
    int got = INPUT_CAPTURE_NONE;
    if (!reset) {
        if (esc && !prev_esc) got = INPUT_CAPTURE_CANCEL;
        for (int i = 1; i < KEY_COUNT && !got; i++)
            if (k[i] && !prev_k[i]) got = INPUT_CAPTURE_KEY, *id = i;
        for (int i = 1; i < PAD_COUNT && !got; i++)
            if (p[i] && !prev_p[i]) got = INPUT_CAPTURE_PAD, *id = i;
    }
    memcpy(prev_k, k, sizeof k);
    memcpy(prev_p, p, sizeof p);
    prev_esc = esc;
    return got;
}

int input_gamepads_running(void) {
    if (__atomic_load_n(&started, __ATOMIC_ACQUIRE)) return state == 1;   // the menu's page asks every frame it is open
    plat_mutex_lock(&lock);
    int on = state == 1;
    plat_mutex_unlock(&lock);
    return on;
}

int input_pad_power_sdl(int player, char *name, size_t name_size, uint32_t *id, int *percent) {
    int st = -2;   // no gamepad
    plat_mutex_lock(&lock);
    SDL_Gamepad *g = player <= 0 ? pad : player < INPUT_MAX_PLAYERS ? extra[player] : NULL;
    if (state == 1 && g && SDL_GamepadConnected(g)) {
        const char *n = SDL_GetGamepadName(g);
        snprintf(name, name_size, "%s", n ? n : "");
        *id = SDL_GetGamepadID(g);
        st = SDL_GetGamepadPowerInfo(g, percent);
    }
    plat_mutex_unlock(&lock);
    return st;
}

#ifdef __linux__
// The player's order among Xbox-named gamepads (linux_power.c reads the Nth Xbox sysfs supply for it, so pads of
// other makes in earlier slots must not shift the index). Under `lock`, like every SDL gamepad call.
int input_pad_xbox_index(int player) {
    int n = 0;
    plat_mutex_lock(&lock);
    if (state == 1)
        for (int q = 0; q < player && q < INPUT_MAX_PLAYERS; q++) {
            SDL_Gamepad *g = q ? extra[q] : pad;
            if (g && SDL_GamepadConnected(g) && linux_power_is_xbox(SDL_GetGamepadName(g))) n++;
        }
    plat_mutex_unlock(&lock);
    return n;
}
#endif

int input_rumble_triggers_enabled(void) {
    return cfg_bool("MKW_RUMBLE_TRIGGERS");
}

int input_hd_pad_info(int *kind, int *is_bt, char *name, size_t cap) {
    int k = (int)plat_cas32(&pad_hd_kind, 0, 0);
    if (kind) *kind = k;
    if (is_bt) *is_bt = (int)plat_cas32(&pad_hd_bt, 0, 0);
    if (name && cap > 0) {
        plat_mutex_lock(&pad_info_lock);
        snprintf(name, cap, "%s", pad_info_name);
        plat_mutex_unlock(&pad_info_lock);
    }
    return k >= 0;
}

void input_hd_test_rumble(void) {
    if (renhdrum_claims()) renhdrum_test_rumble();
    else input_rumble(0, 39000, 26000, 250);
}

void input_hd_start_now(void) {
    plat_mutex_lock(&lock);
    if (renhdrum_present()) {   // not downloaded yet: a failed load is not tried again in this run, so it waits for the game's start
        renhdrum_start();
        if (pad) renhdrum_attach(pad);
    }
    plat_mutex_unlock(&lock);
}

int input_rumble(int player, uint16_t low, uint16_t high, uint32_t ms) {
    int ok = 0;
    static int triggers = -1;
    static unsigned seen;
    if (triggers < 0 || seen != cfg_version()) seen = cfg_version(), triggers = input_rumble_triggers_enabled();
    if (thread_on()) {   // the pads' thread sends it: SDL is not called here (the game's thread asks, every 50 ms a player)
        int p = player <= 0 ? 0 : player;
        if (p >= INPUT_MAX_PLAYERS || wheel_owns_rumble(p)) return 0;   // the wheel's force feedback plays it (wheel_vibration)
        plat_mutex_lock(&snap_lock);
        ok = snap[p].on && snap[p].rumble;
        if (ok) {
            rumble_q[p] = (RumbleReq){low, high, ms, (uint8_t)(triggers ? 2 : 1)};
            rumble_waiting = 1;
            plat_cond_signal(&snap_req);
        }
        plat_mutex_unlock(&snap_lock);
        return ok;
    }
    plat_mutex_lock(&lock);
    SDL_Gamepad *g = player <= 0 ? pad : player < INPUT_MAX_PLAYERS ? extra[player] : NULL;
    int rumble = player <= 0 ? pad_rumble : player < INPUT_MAX_PLAYERS && extra_rumble[player];
    if (rumble && wheel_owns_rumble(player < 0 ? 0 : player)) rumble = 0;   // the wheel's force feedback plays it (wheel_vibration)
    if (state == 1 && g && rumble) {
        ok = SDL_RumbleGamepad(g, low, high, ms);
        if (triggers) SDL_RumbleGamepadTriggers(g, high, high, ms);   // unsupported pads return false: ignored
    }
    plat_mutex_unlock(&lock);
    return ok;
}

// SDL gamepad sensor axes (SDL_sensor.h, a gamepad held in front of you): x to the right, y up out of the face (lying
// flat face up, +y points at the ceiling), z toward the player (out of the bottom edge). The accelerometer reads the
// push against gravity in m/s^2 (lying flat: y = +9.81); the gyro reads rad/s, counter-clockwise positive (right hand).
// Switch six-axis axes (nn::hid, as MacNativeGames' GCMotion feed and its Pro Controller HID path use them): x to the
// right, y toward the top edge (away from the player), z out of the face; acceleration as gravity reads (lying flat:
// z = -1 G). So Switch x = SDL x, Switch y = -SDL z, Switch z = SDL y: a rotation (right-handed to right-handed), so the
// gyro keeps its sense, while the acceleration is also negated (push -> gravity) and scaled to G.
void input_motion_axes(const float a[3], const float g[3], double acc[3], double gyro[3]) {
    acc[0] = -a[0] / SDL_STANDARD_GRAVITY;
    acc[1] = a[2] / SDL_STANDARD_GRAVITY;
    acc[2] = -a[1] / SDL_STANDARD_GRAVITY;
    gyro[0] = g[0];
    gyro[1] = -g[2];
    gyro[2] = g[1];
}

// Under lock: (re)enable the sensors of player p's gamepad g when it changed; 1 if it has both and they are on.
static int sensors_ready(int p, SDL_Gamepad *g) {
    SDL_JoystickID id = SDL_GetGamepadID(g);
    if (id == sensor_pad[p]) return sensor_ok[p];
    sensor_pad[p] = id;
    // Nothing drains the SDL event queue: no event per sample (the data still updates, SDL_SendJoystickSensor)
    SDL_SetEventEnabled(SDL_EVENT_GAMEPAD_SENSOR_UPDATE, false);
    sensor_ok[p] = SDL_GamepadHasSensor(g, SDL_SENSOR_GYRO) && SDL_GamepadHasSensor(g, SDL_SENSOR_ACCEL) &&
                   SDL_SetGamepadSensorEnabled(g, SDL_SENSOR_GYRO, true) &&
                   SDL_SetGamepadSensorEnabled(g, SDL_SENSOR_ACCEL, true);
    if (sensor_ok[p]) rt_log("input: player %d motion sensors on (gyro %.0f Hz, accelerometer %.0f Hz)", p + 1,
                             (double)SDL_GetGamepadSensorDataRate(g, SDL_SENSOR_GYRO),
                             (double)SDL_GetGamepadSensorDataRate(g, SDL_SENSOR_ACCEL));
    else rt_log("input: \"%s\" (player %d) has no gyro and accelerometer: its six-axis sensor reads a controller at rest",
                SDL_GetGamepadName(g), p + 1);
    return sensor_ok[p];
}

int input_motion_enabled(void) {
    static int on = -1;
    static unsigned seen;
    unsigned v = cfg_version();
    if (on < 0 || v != seen) {
        seen = v;
        on = cfg_bool("MKW_MOTION");
    }
    return on;
}

// 250 Hz: the gamepads update (reports read, rumble expiry) and each player's newest gyro and accelerometer sample goes
// into that player's fusion. Players 2-8 have their own (#302: player 2's gyro did nothing). A player whose gamepad has
// no sensors (an XInput pad) or who has none takes a DSU server's instead when MKW_DSU=1 (dsu.c, #435): player N the
// server's slot MKW_DSU_SLOT + N - 1. Without either, or with motion off (MKW_MOTION=0, live), nothing is fed and the
// six-axis sensor reads at rest.
static void motion_main(void *arg) {
    (void)arg;
    int source[INPUT_MAX_PLAYERS] = {0};   // what fed each player last: 0 nothing, 1 its gamepad, 2 DSU (for the log)
    int first_slot = 0;                    // MKW_DSU_SLOT, live
    unsigned slot_seen = ~0u;
    _Static_assert(sizeof sensor_pad / sizeof sensor_pad[0] == INPUT_MAX_PLAYERS, "one sensor slot per player");
    for (;;) {
        plat_wait_ns(4000000);
        float a[INPUT_MAX_PLAYERS][3], g[INPUT_MAX_PLAYERS][3];
        int have[INPUT_MAX_PLAYERS] = {0}, updated = 0;
        plat_mutex_lock(&lock);
        for (int p = 0; p < INPUT_MAX_PLAYERS; p++) {
            SDL_Gamepad *gp = p ? extra[p] : pad;
            if (!gp || !SDL_GamepadConnected(gp)) continue;
            if (!p && input_motion_enabled()) gp = motion_source(gp);   // Steam Input: the controller behind it (#882)
            if (!updated) SDL_UpdateGamepads(), updated = 1;
            have[p] = sensors_ready(p, gp) && SDL_GetGamepadSensorData(gp, SDL_SENSOR_ACCEL, a[p], 3) &&
                      SDL_GetGamepadSensorData(gp, SDL_SENSOR_GYRO, g[p], 3);
        }
        plat_mutex_unlock(&lock);
        if (!input_motion_enabled()) continue;
        uint64_t now = kern_now_ns();
        if (slot_seen != cfg_version()) slot_seen = cfg_version(), first_slot = cfg_int("MKW_DSU_SLOT");
        for (int p = 0; p < INPUT_MAX_PLAYERS; p++) {
            double acc[3], gyro[3];
            int from = 0;   // 1 the gamepad's own sensors, 2 the DSU server (dsu.c), 0 none
            if (have[p]) input_motion_axes(a[p], g[p], acc, gyro), from = 1;
            else if (dsu_motion(first_slot + p, acc, gyro)) from = 2;
            if (from != source[p]) {
                if (from == 2) rt_log("input: player %d motion from DSU slot %d", p + 1, first_slot + p);
                else if (source[p] == 2) rt_log("input: player %d: DSU slot %d stopped sending", p + 1, first_slot + p);
                source[p] = from;
            }
            if (from) motion_feed(motion_player(p), acc, gyro, now);
        }
    }
}

void input_motion_start(void) {
    plat_mutex_lock(&lock);
    if (!state) start();
    if (!motion_thread) {
        if (!input_motion_enabled()) rt_log("input: motion off (MKW_MOTION=0); it can be turned on while the game runs");
        if (state != 1) motion_thread = -1;
        else {
            if (!plat_thread_spawn(motion_main, NULL, "motion", 0)) rt_fatal("input: cannot start the motion thread");
            motion_thread = 1;
            dsu_start();   // its own thread, idle until MKW_DSU=1 (live)
        }
    }
    plat_mutex_unlock(&lock);
}
