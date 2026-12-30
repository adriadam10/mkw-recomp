// Switch 2 controllers over Bluetooth LE (switch2.h): the protocol on top of a transport, and each pad (a Pro
// Controller 2, or one or two Joy-Con 2) shown as a virtual SDL gamepad. The flow follows mkw-neo's CoreBluetooth
// session (seedds/mkw-neo dm/host/pad_switch2_apple.m, MIT): identity, pairing when the controller is in Sync,
// stick calibration, gyro offset, features, then reports; the player lights are written once a second, since the link
// drops after about ten seconds without a write from the host. Everything here runs on the transport's thread, but
// for the gamepad's Rumble callback, which only stores the motors' values.
// We own no such controller: what is checked without one is the protocol (tests/runtime/input/test_switch2_proto.py).
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <SDL3/SDL.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "switch2.h"
#include "switch2_proto.h"

enum { S2_REPLY_MAX = 0x50 + S2_REPLY_DATA, S2_TIMEOUT_MS = 2000, S2_LED_NS = 1000000000, S2_HD_STALE_NS = 200000000 };

typedef struct S2Pad {
    s2_pad_state st;              // its controllers' last reports and calibration (switch2_proto.h)
    S2Session *pro, *left, *right;
    SDL_JoystickID id;
    SDL_Joystick *js;
    _Atomic uint32_t rumble;      // low << 16 | high, as the game last set them (Rumble callback, any thread)
    s2_rumble_log hd_log;         // raw HD vibration values from ov_input.c (guarded by pads_lock)
    s2_haptic hd_last[2];         // last HD value per side (left, right), guarded by pads_lock
    _Atomic uint64_t hd_at;       // timestamp of last HD sample (ns), 0 none yet
    int index;                    // for the player lights
    int band;                     // battery band last logged (S2_BATTERY_*)
    struct S2Pad *next;
} S2Pad;

// The pads' batteries for other threads (switch2_battery): SDL id << 32 | band << 16 | mV, by pad index; 0 empty
enum { S2_BATTERY_SLOTS = 8 };
static _Atomic uint64_t battery[S2_BATTERY_SLOTS];
// Active pads indexed by slot for switch2_vibration (guarded by pads_lock, leaf lock)
static PlatMutex pads_lock = PLAT_MUTEX_INIT;
static S2Pad *pad_slots[S2_BATTERY_SLOTS];

struct S2Session {
    S2Link *link;
    const S2LinkOps *ops;
    uint16_t pid;
    int use;
    uint8_t host[6];
    S2Pad *pad;
    s2_cal cal[2];
    s2_rest rest;                 // the gyro offset learned while it lies still
    float factory[3];             // its factory gyro offset in counts, when usable (s2_gyro_cal_usable)
    int have_factory;
    s2_clock clk;
    uint8_t want;                 // the command a reply is awaited for, 0 none
    uint8_t reply[S2_REPLY_MAX];
    size_t reply_n;
    int got;
    uint8_t vseq;
    s2_rumble_cursor cur;         // this controller's slot cursor into pad->hd_log
    int quiet;                    // silent rumble packets still to send after the motors stopped
    uint64_t rate_t0;             // the first report's arrival, for the reports-a-second line 5 s later (#113's lag)
    uint32_t rate_c0, rate_n;     // its controller clock, and the reports since
    int rate_done;
    uint64_t next_led;
};

static S2Pad *pads;

uint64_t switch2_now_ns(void) { return SDL_GetTicksNS(); }

static const char *kind(uint16_t pid) {
    return pid == S2_PID_PRO ? "Pro Controller 2" : pid == S2_PID_JOYCON_L ? "Joy-Con 2 (L)" : "Joy-Con 2 (R)";
}

// ---- commands: one in flight (the controller has one reply channel); the transport pumps until the reply

static int command(S2Session *s, uint8_t cmd, uint8_t sub, const uint8_t *payload, size_t n) {
    uint8_t f[8 + 0xFF];
    size_t len = s2_command(f, sizeof f, cmd, sub, payload, n);
    s->want = cmd, s->got = 0;
    if (!len || !s->ops->write_cmd(s->link, f, len)) return s->want = 0, 0;
    for (uint64_t end = switch2_now_ns() + S2_TIMEOUT_MS * 1000000ull; !s->got && switch2_now_ns() < end;)
        s->ops->pump(10);
    if (!s->got) rt_log("input: %s: command 0x%02x timed out", kind(s->pid), cmd);
    s->want = 0;
    return s->got;
}

void switch2_reply(S2Session *s, const uint8_t *d, size_t n) {
    if (!s->want || !s2_reply_is(d, n, s->want)) return;
    s->reply_n = n < sizeof s->reply ? n : sizeof s->reply;
    memcpy(s->reply, d, s->reply_n);
    s->got = 1;
}

// len bytes of the controller's memory at addr into out; 0 when it did not answer them
static int read_memory(S2Session *s, uint8_t len, uint32_t addr, uint8_t *out) {
    uint8_t p[8];
    s2_memory_payload(p, len, addr);
    if (!command(s, S2_CMD_MEMORY, S2_SUB_MEMORY_READ, p, 8)) return 0;
    if (s->reply_n < (size_t)S2_REPLY_DATA + len || s->reply[8] != len) return 0;
    memcpy(out, s->reply + S2_REPLY_DATA, len);
    return 1;
}

static void read_cal(S2Session *s, int slot) {   // the player's own calibration when set, else the factory's
    uint8_t d[0x0B];
    if (read_memory(s, sizeof d, slot ? S2_ADDR_USER_STICK2 : S2_ADDR_USER_STICK1, d) && s2_cal_parse(d, sizeof d, &s->cal[slot]))
        return;
    if (read_memory(s, sizeof d, slot ? S2_ADDR_FACTORY_STICK2 : S2_ADDR_FACTORY_STICK1, d)) s2_cal_parse(d, sizeof d, &s->cal[slot]);
}

// The console's pairing: this host's address and two keys of the host's choosing (switch2_proto.h, Bonding). From then
// on a button press wakes the controller toward this host. A failed step leaves it playing, but needing Sync again.
static void bond(S2Session *s) {
    uint8_t host[S2_PAIR_HOST_LEN], k[16], key[S2_PAIR_KEY_LEN], zero = 0;
    s2_pair_host_payload(host, s->host);
    int ok = command(s, S2_CMD_PAIR, S2_SUB_PAIR_HOST, host, sizeof host);
    for (int i = 0; ok && i < 2; i++) {
        for (int j = 0; j < 16; j++) k[j] = (uint8_t)SDL_rand_bits();
        s2_pair_key_payload(key, k);
        ok = command(s, S2_CMD_PAIR, i ? S2_SUB_PAIR_KEY2 : S2_SUB_PAIR_KEY1, key, sizeof key);
    }
    ok = ok && command(s, S2_CMD_PAIR, S2_SUB_PAIR_DONE, &zero, 1);
    rt_log("input: %s %s", kind(s->pid), ok ? "paired with this PC: from now on a press of any of its buttons connects it"
                                            : "not paired (no answer): it plays now, but needs Sync again next time");
}

// ---- the gamepad

static bool SDLCALL pad_rumble(void *userdata, Uint16 low, Uint16 high) {
    atomic_store(&((S2Pad *)userdata)->rumble, (uint32_t)low << 16 | high);
    return true;
}

static int attach(S2Pad *p, uint16_t pid) {
    static const SDL_VirtualJoystickSensorDesc sensors[2] = {{SDL_SENSOR_ACCEL, 33.3f}, {SDL_SENSOR_GYRO, 33.3f}};
    SDL_VirtualJoystickDesc d;
    SDL_INIT_INTERFACE(&d);
    d.type = SDL_JOYSTICK_TYPE_GAMEPAD;
    // Nintendo's ids: SDL then labels it as a Switch Pro Controller (A on the east button), as the input's layout expects
    d.vendor_id = S2_VENDOR_ID;
    d.naxes = SDL_GAMEPAD_AXIS_COUNT;
    d.nbuttons = SDL_GAMEPAD_BUTTON_COUNT;
    d.nsensors = 2;
    d.sensors = sensors;
    int has_l = p->left != NULL || pid == S2_PID_JOYCON_L;
    int has_r = p->right != NULL || pid == S2_PID_JOYCON_R;
    // Use the controller's own PID so SDL3 does not reuse the first virtual pad's name across players,
    // and so RenHDrum does not mistake a Joy-Con 2 for a Pro Controller 2 (0x2069).
    d.product_id = (p->pro || pid == S2_PID_PRO) ? S2_PID_PRO
                 : (has_l && has_r)              ? 0x2068
                 : has_l                         ? S2_PID_JOYCON_L
                                                 : S2_PID_JOYCON_R;
    d.name = (p->pro || pid == S2_PID_PRO) ? "Pro Controller 2 (Bluetooth)"
           : (has_l && has_r)              ? "Joy-Con 2 (L/R) (Bluetooth)"
           : has_l                         ? "Joy-Con 2 (L) (Bluetooth)"
                                           : "Joy-Con 2 (R) (Bluetooth)";
    d.userdata = p;
    d.Rumble = pad_rumble;
    p->id = SDL_AttachVirtualJoystick(&d);
    p->js = p->id ? SDL_OpenJoystick(p->id) : NULL;
    if (!p->js) rt_log("input: Switch 2 controller: no virtual gamepad (%s)", SDL_GetError());
    else if (p->index < S2_BATTERY_SLOTS) {
        plat_mutex_lock(&pads_lock);
        pad_slots[p->index] = p;
        plat_mutex_unlock(&pads_lock);
    }
    return p->js != NULL;
}

static void detach(S2Pad *p) {
    if (p->index < S2_BATTERY_SLOTS) {
        atomic_store(&battery[p->index], 0);
        plat_mutex_lock(&pads_lock);
        pad_slots[p->index] = NULL;
        plat_mutex_unlock(&pads_lock);
    }
    if (p->js) SDL_CloseJoystick(p->js);
    if (p->id) SDL_DetachVirtualJoystick(p->id);
    p->js = NULL, p->id = 0;
}

// Its buttons (HidNpadButton bits, s2_pad_input) as an SDL gamepad's: A east, as on a Switch Pro Controller.
// A single Joy-Con 2 (not combined) is presented as a standard Pro-like virtual gamepad, so rotate its buttons and
// stick 90 degrees into sideways orientation (rail/SL/SR on top) here to match SDL's wired Joy-Con handling.
static void push_buttons(S2Pad *p, uint64_t b, const int32_t st[4]) {
    static const struct { int bit; SDL_GamepadButton sdl; } map[] = {
        {B_A, SDL_GAMEPAD_BUTTON_EAST}, {B_B, SDL_GAMEPAD_BUTTON_SOUTH}, {B_X, SDL_GAMEPAD_BUTTON_NORTH},
        {B_Y, SDL_GAMEPAD_BUTTON_WEST}, {B_STICK_L, SDL_GAMEPAD_BUTTON_LEFT_STICK},
        {B_STICK_R, SDL_GAMEPAD_BUTTON_RIGHT_STICK}, {B_L, SDL_GAMEPAD_BUTTON_LEFT_SHOULDER},
        {B_R, SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER}, {B_PLUS, SDL_GAMEPAD_BUTTON_START}, {B_MINUS, SDL_GAMEPAD_BUTTON_BACK},
        {B_LEFT, SDL_GAMEPAD_BUTTON_DPAD_LEFT}, {B_UP, SDL_GAMEPAD_BUTTON_DPAD_UP},
        {B_RIGHT, SDL_GAMEPAD_BUTTON_DPAD_RIGHT}, {B_DOWN, SDL_GAMEPAD_BUTTON_DPAD_DOWN},
    };
    int32_t lx = st[0], ly = st[1], rx = st[2], ry = st[3];
    if (!p->pro && p->left && !p->right) {
        uint32_t raw = p->st.left.r.buttons;
        uint64_t r = 0;
        if (raw & S2_DOWN)   r |= 1ull << B_A;       // east
        if (raw & S2_LEFT)   r |= 1ull << B_B;       // south
        if (raw & S2_RIGHT)  r |= 1ull << B_X;       // north
        if (raw & S2_UP)     r |= 1ull << B_Y;       // west
        if (raw & S2_SL_L)   r |= 1ull << B_L;
        if (raw & S2_SR_L)   r |= 1ull << B_R;
        if (raw & S2_L)      r |= 1ull << B_ZL;
        if (raw & S2_ZL)     r |= 1ull << B_ZR;
        if (raw & S2_LSTICK) r |= 1ull << B_STICK_L;
        if (raw & S2_MINUS)  r |= 1ull << B_PLUS;   // sideways single Left Joy-Con: - pauses/acts as +
        b = r;
        lx = -st[1], ly = st[0], rx = 0, ry = 0;     // 90 deg CCW (rail on top)
    } else if (!p->pro && p->right && !p->left) {
        uint32_t raw = p->st.right.r.buttons;
        uint64_t r = 0;
        if (raw & S2_X)      r |= 1ull << B_A;       // east
        if (raw & S2_A)      r |= 1ull << B_B;       // south
        if (raw & S2_Y)      r |= 1ull << B_X;       // north
        if (raw & S2_B)      r |= 1ull << B_Y;       // west
        if (raw & S2_SL_R)   r |= 1ull << B_L;
        if (raw & S2_SR_R)   r |= 1ull << B_R;
        if (raw & S2_R)      r |= 1ull << B_ZL;
        if (raw & S2_ZR)     r |= 1ull << B_ZR;
        if (raw & S2_RSTICK) r |= 1ull << B_STICK_L;
        if (raw & S2_PLUS)   r |= 1ull << B_PLUS;
        b = r;
        lx = st[1], ly = -st[0], rx = 0, ry = 0;     // 90 deg CW (rail on top)
    }
    for (size_t i = 0; i < sizeof map / sizeof *map; i++) SDL_SetJoystickVirtualButton(p->js, map[i].sdl, (b >> map[i].bit) & 1);
    uint32_t raw_btns = (p->st.pro.have ? p->st.pro.r.buttons : 0) |
                        (p->st.left.have ? p->st.left.r.buttons : 0) |
                        (p->st.right.have ? p->st.right.r.buttons : 0);
    SDL_SetJoystickVirtualButton(p->js, SDL_GAMEPAD_BUTTON_LEFT_PADDLE1, (raw_btns & S2_GL) != 0);
    SDL_SetJoystickVirtualButton(p->js, SDL_GAMEPAD_BUTTON_RIGHT_PADDLE1, (raw_btns & S2_GR) != 0);
    SDL_SetJoystickVirtualButton(p->js, SDL_GAMEPAD_BUTTON_GUIDE, s2_pad_home(&p->st));
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_LEFT_TRIGGER, (b >> B_ZL) & 1 ? SDL_JOYSTICK_AXIS_MAX : 0);
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_RIGHT_TRIGGER, (b >> B_ZR) & 1 ? SDL_JOYSTICK_AXIS_MAX : 0);
    // y up here, down in SDL
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_LEFTX, (Sint16)lx);
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_LEFTY, (Sint16)-ly);
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_RIGHTX, (Sint16)rx);
    SDL_SetJoystickVirtualAxis(p->js, SDL_GAMEPAD_AXIS_RIGHTY, (Sint16)-ry);
}

// One controller's motion in the Switch frame (s2_motion: G, rad/s), handed to SDL in its own axes, the inverse of
// input.c's input_motion_axes: SDL x = Switch x, SDL y = Switch z, SDL z = -Switch y; acceleration as a push, in m/s^2
static void push_motion(S2Session *s, const s2_dev *dev, uint64_t at) {
    float acc[3], rot[3];
    const float *bias = s->rest.have ? s->rest.bias : s->have_factory ? s->factory : NULL;
    s2_motion(dev->r.raw, s2_pad_map(&s->pad->st, dev), bias, S2_GYRO_RAD, acc, rot);
    float a[3] = {-acc[0] * SDL_STANDARD_GRAVITY, -acc[2] * SDL_STANDARD_GRAVITY, acc[1] * SDL_STANDARD_GRAVITY};
    float g[3] = {rot[0], rot[2], -rot[1]};
    SDL_SendJoystickVirtualSensorData(s->pad->js, SDL_SENSOR_ACCEL, at, a, 3);
    SDL_SendJoystickVirtualSensorData(s->pad->js, SDL_SENSOR_GYRO, at, g, 3);
}

// After a report: the pad's battery for switch2_battery, and a log line with the voltage when its band changes (the
// bands are unmeasured: players' logs tell the voltages a controller really goes through)
static void battery_update(S2Pad *p) {
    uint16_t mv = s2_pad_battery_mv(&p->st);
    int band = s2_battery_band_next(p->band, mv);
    if (band != p->band && band != S2_BATTERY_UNKNOWN) {
        static const char *const names[] = {"unknown", "low", "medium", "high"};
        rt_log("input: %s battery %u mV (%s)", p->pro ? "Pro Controller 2" : "Joy-Con 2", mv, names[band]);
    }
    p->band = band;
    if (p->index < S2_BATTERY_SLOTS)
        atomic_store(&battery[p->index], (uint64_t)p->id << 32 | (uint64_t)band << 16 | mv);
}

int switch2_battery(uint32_t sdl_id, int *mv) {
    for (int i = 0; sdl_id && i < S2_BATTERY_SLOTS; i++) {
        uint64_t v = atomic_load(&battery[i]);
        if ((uint32_t)(v >> 32) != sdl_id) continue;
        if (mv) *mv = (int)(v & 0xFFFF);
        return (int)(v >> 16 & 0xFFFF);
    }
    return S2_BATTERY_UNKNOWN;
}

int switch2_vibration(uint32_t sdl_id, int side, const float v[4]) {
    if (!sdl_id || !v) return 0;
    float al = v[0], fl = v[1], ah = v[2], fh = v[3];
    s2_rumble_cap(&al, &ah);
    s2_haptic h = s2_haptic_from(al, fl, ah, fh);
    uint64_t now = switch2_now_ns();
    int hit = 0;
    plat_mutex_lock(&pads_lock);
    for (int i = 0; i < S2_BATTERY_SLOTS; i++) {
        S2Pad *p = pad_slots[i];
        if (!p || p->id != sdl_id) continue;
        p->hd_last[side & 1] = h;
        s2_rumble_log_add(&p->hd_log, now, p->hd_last);
        atomic_store(&p->hd_at, now);
        hit = 1;
        break;
    }
    plat_mutex_unlock(&pads_lock);
    return hit;
}

static s2_dev *dev_of(S2Pad *p, uint16_t pid) {
    return pid == S2_PID_PRO ? &p->st.pro : pid == S2_PID_JOYCON_L ? &p->st.left : &p->st.right;
}

// A Joy-Con joins a pad that holds the other one alone when MKW_JOYCON_COMBINE is not "0"; otherwise each stays a
// separate sideways gamepad (matching SDL's HIDAPI hint in gfx_window_sdl.c).
static S2Pad *pad_for(uint16_t pid, int *fresh) {
    *fresh = 0;
    const char *joycon = cfg_get("MKW_JOYCON_COMBINE");
    int combine = !(joycon && !strcmp(joycon, "0"));
    if (pid != S2_PID_PRO && combine)
        for (S2Pad *p = pads; p; p = p->next)
            if (!p->pro && ((pid == S2_PID_JOYCON_L && p->right && !p->left) || (pid == S2_PID_JOYCON_R && p->left && !p->right)))
                return p;
    S2Pad *p = calloc(1, sizeof *p);
    if (!p) return NULL;
    int used = 0;
    for (S2Pad *q = pads; q; q = q->next) used |= 1 << q->index;
    while (used & 1 << p->index) p->index++;
    p->next = pads, pads = p, *fresh = 1;
    return p;
}

static void unlink_pad(S2Pad *p) {
    S2Pad **l = &pads;
    while (*l && *l != p) l = &(*l)->next;
    if (*l) *l = p->next;
}

static void set_leds(S2Session *s) {
    uint8_t pl[4] = {s2_led_pattern[s->pad->index & 7], 0, 0, 0}, f[12];
    size_t n = s2_command(f, sizeof f, S2_CMD_LEDS, S2_SUB_LEDS_SET, pl, 4);
    if (n) s->ops->write_cmd(s->link, f, n);
}

// ---- a session

S2Session *switch2_new(S2Link *l, const S2LinkOps *ops, uint16_t pid, int use, const uint8_t host[6]) {
    S2Session *s = calloc(1, sizeof *s);
    if (!s) return NULL;
    s->link = l, s->ops = ops, s->pid = pid, s->use = use;
    if (host) memcpy(s->host, host, 6);
    s2_cal_default(&s->cal[0]);
    s2_cal_default(&s->cal[1]);
    return s;
}

int switch2_handshake(S2Session *s) {
    const uint16_t pid = s->pid;
    uint8_t info[0x40], gyro[16];
    uint16_t vid, real;
    char serial[15];
    if (!read_memory(s, sizeof info, S2_ADDR_INFO, info) || !s2_info_parse(info, sizeof info, &vid, &real, serial) ||
        vid != S2_VENDOR_ID) {
        rt_log("input: %s: it did not answer the identity read", kind(pid));
        return 0;
    }
    s->pid = real;
    if (s->use == S2_ADV_PAIR) bond(s);
    if (read_memory(s, sizeof gyro, S2_ADDR_GYRO_CAL, gyro) && s2_gyro_cal_usable(s->pid))
        s->have_factory = s2_gyro_cal_parse(gyro, sizeof gyro, s->factory);
    read_cal(s, 0);
    if (s->pid == S2_PID_PRO) read_cal(s, 1);
    uint8_t feat[4] = {S2_FEATURES, 0, 0, 0};
    command(s, S2_CMD_FEATURE, S2_SUB_FEATURE_SET, feat, 4);
    if (!command(s, S2_CMD_FEATURE, S2_SUB_FEATURE_ENABLE, feat, 4)) {
        rt_log("input: %s: enabling its reports was refused", kind(s->pid));
        return 0;
    }
    // Enable Charging Grip back buttons (GL/GR) on Joy-Con 2; optional so standalone Joy-Con 2 still connect
    if (s->pid == S2_PID_JOYCON_L || s->pid == S2_PID_JOYCON_R) {
        static const uint8_t grip[4] = {0x01, 0x00, 0x00, 0x00};
        command(s, S2_CMD_GRIP, S2_SUB_GRIP_ENABLE, grip, sizeof grip);
    }
    int fresh;
    S2Pad *p = pad_for(s->pid, &fresh);
    if (!p || (fresh && !attach(p, s->pid))) {
        if (p && fresh) unlink_pad(p), free(p);
        return 0;
    }
    *(s->pid == S2_PID_PRO ? &p->pro : s->pid == S2_PID_JOYCON_L ? &p->left : &p->right) = s;
    if (!fresh) {
        detach(p);
        attach(p, s->pid);
    }
    s2_dev *d = dev_of(p, s->pid);
    memset(d, 0, sizeof *d);
    d->have = 1, d->pid = s->pid, d->cal[0] = s->cal[0], d->cal[1] = s->cal[1];
    s->pad = p;
    set_leds(s);
    s->next_led = switch2_now_ns() + S2_LED_NS;
    if (!s->ops->start_input(s->link)) rt_log("input: %s: its reports could not be subscribed", kind(s->pid));
    rt_log("input: %s %.14s connected over Bluetooth%s", kind(s->pid), serial, fresh ? "" : ", with the Joy-Con already there");
    return 1;
}

void switch2_report(S2Session *s, const uint8_t *d, size_t n, uint64_t at) {
    S2Pad *p = s->pad;
    s2_dev *dev = p ? dev_of(p, s->pid) : NULL;
    if (!dev || !s2_report_parse(d, n, &dev->r)) return;
    if (!s->rate_t0) s->rate_t0 = at, s->rate_c0 = dev->r.clock_ms;
    else if (!s->rate_done && at - s->rate_t0 >= 5000000000ull) {
        s->rate_done = 1;
        rt_log("input: %s: %.1f reports a second over its first 5 s, %.1f ms apart on its own clock", kind(s->pid),
               s->rate_n / ((at - s->rate_t0) / 1e9), s->rate_n ? (double)(dev->r.clock_ms - s->rate_c0) / s->rate_n : 0.0);
        if (s->ops->log_link) s->ops->log_link(s->link);
    }
    s->rate_n++;
    uint64_t t = s2_clock_sample(&s->clk, dev->r.clock_ms, at, NULL);
    s2_rest_update(&s->rest, dev->r.raw);
    uint64_t b;
    int32_t st[4];
    if (!p->js || !s2_pad_input(&p->st, &b, st)) return;
    push_buttons(p, b, st);
    battery_update(p);
    // a pair's motion is its right Joy-Con's, as SDL gives one gyro per gamepad
    if (s2_pad_motion_dev(&p->st, 1) == dev) push_motion(s, dev, t);
}

// What this controller plays of its pad's vibration: when the game streamed raw HD values recently (switch2_vibration),
// pack three time-ordered 5 ms HD samples per block; otherwise fall back to SDL's coarse two-motor rumble at 160 / 320 Hz.
// Three silent packets follow after vibration stops (one write without response can be lost).
static void rumble(S2Session *s) {
    if (!s->ops->write_vib || !s->pad) return;
    S2Pad *p = s->pad;
    s2_dev *dev = dev_of(p, s->pid);
    uint64_t now = switch2_now_ns();
    uint64_t hd_at = atomic_load(&p->hd_at);
    uint8_t out[33];
    if (hd_at && now - hd_at < S2_HD_STALE_NS) {
        s2_haptic first[3], second[3];
        int any = 0;
        unsigned motors = s2_rumble_motors(&p->st, dev);
        plat_mutex_lock(&pads_lock);
        s2_rumble_resync(&s->cur, now, S2_RUMBLE_SLOT_NS);
        for (int i = 0; i < 3; i++) {
            s2_rumble_slot(&p->hd_log, &s->cur, motors);
            s2_rumble_pick(&p->st, dev, s->cur.now, &first[i], &second[i]);
            if (s2_haptic_on(&first[i]) || s2_haptic_on(&second[i])) any = 1;
        }
        plat_mutex_unlock(&pads_lock);
        if (!any) {
            if (!s->quiet) return;
            s->quiet--;
        } else s->quiet = 3;
        size_t n = s2_rumble_packet3(out, first, second, s->vseq++);
        s->ops->write_vib(s->link, out, n);
        return;
    }
    uint32_t v = atomic_load(&p->rumble);
    float low = (float)(v >> 16) / 65535.f, high = (float)(v & 0xFFFF) / 65535.f;
    if (low <= 0 && high <= 0) {
        if (!s->quiet) return;
        s->quiet--;
    } else s->quiet = 3;
    s2_rumble_cap(&low, &high);
    s2_haptic h = s2_haptic_from(low, 160.f, high, 320.f), m[3] = {h, h, h};
    size_t n = s2_rumble_packet3(out, m, m, s->vseq++);
    s->ops->write_vib(s->link, out, n);
}

// Split combined Joy-Con 2 pairs into separate sideways gamepads, or merge standalone L+R pairs into one,
// when MKW_JOYCON_COMBINE changes at run time. Runs only on the transport thread (switch2_tick).
static void recombine_pads(int combine) {
    if (!combine) {
        S2Pad *list[S2_BATTERY_SLOTS];
        int n = 0;
        for (S2Pad *p = pads; p && n < S2_BATTERY_SLOTS; p = p->next)
            if (!p->pro && p->left && p->right) list[n++] = p;
        for (int i = 0; i < n; i++) {
            S2Pad *p = list[i];
            if (!p->left || !p->right) continue;
            S2Pad *np = calloc(1, sizeof *np);
            if (!np) continue;
            int used = 0;
            for (S2Pad *q = pads; q; q = q->next) used |= 1 << q->index;
            while (used & 1 << np->index) np->index++;
            np->next = pads, pads = np;
            if (!attach(np, S2_PID_JOYCON_R)) {
                unlink_pad(np), free(np);
                continue;
            }
            np->st.right = p->st.right;
            memset(&p->st.right, 0, sizeof p->st.right);
            np->right = p->right;
            np->right->pad = np;
            p->right = NULL;
            memset(&p->left->cur, 0, sizeof p->left->cur);
            memset(&np->right->cur, 0, sizeof np->right->cur);
            detach(p);
            attach(p, S2_PID_JOYCON_L);
            set_leds(p->left);
            set_leds(np->right);
            rt_log("input: Joy-Con 2 pair split into two separate gamepads");
        }
        return;
    }
    for (;;) {
        S2Pad *lp = NULL, *rp = NULL;
        for (S2Pad *p = pads; p; p = p->next) {
            if (p->pro) continue;
            if (!lp && p->left && !p->right) lp = p;
            if (!rp && p->right && !p->left) rp = p;
        }
        if (!lp || !rp) break;
        lp->st.right = rp->st.right;
        lp->right = rp->right;
        lp->right->pad = lp;
        int keep = rp->index < lp->index ? rp->index : lp->index;
        rp->right = NULL;
        detach(rp);
        unlink_pad(rp);
        free(rp);
        memset(&lp->left->cur, 0, sizeof lp->left->cur);
        memset(&lp->right->cur, 0, sizeof lp->right->cur);
        detach(lp);
        lp->index = keep;
        attach(lp, S2_PID_JOYCON_L);
        set_leds(lp->left);
        set_leds(lp->right);
        rt_log("input: Joy-Con 2 (L) and (R) combined into one gamepad");
    }
}

void switch2_tick(void) {
    static int combine_seen = -1;
    const char *joycon = cfg_get("MKW_JOYCON_COMBINE");
    int combine = !(joycon && !strcmp(joycon, "0"));
    if (combine_seen < 0) combine_seen = combine;
    else if (combine != combine_seen) {
        combine_seen = combine;
        recombine_pads(combine);
    }
    uint64_t now = switch2_now_ns();
    for (S2Pad *p = pads; p; p = p->next)
        for (int i = 0; i < 3; i++) {
            S2Session *s = i == 0 ? p->pro : i == 1 ? p->left : p->right;
            if (!s) continue;
            rumble(s);
            if (now >= s->next_led) set_leds(s), s->next_led = now + S2_LED_NS;
        }
}

void switch2_close(S2Session *s) {
    S2Pad *p = s->pad;
    if (p) rt_log("input: %s disconnected", kind(s->pid));
    if (p) {
        memset(dev_of(p, s->pid), 0, sizeof(s2_dev));
        *(s->pid == S2_PID_PRO ? &p->pro : s->pid == S2_PID_JOYCON_L ? &p->left : &p->right) = NULL;
        if (!p->pro && !p->left && !p->right) {
            detach(p);
            unlink_pad(p);
            free(p);
        }
    }
    free(s);
}
