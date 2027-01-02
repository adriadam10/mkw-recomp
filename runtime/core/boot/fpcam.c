// First-person race camera (MKW_FPCAM, issue #1133): the chase camera's view from the driver's seat, for playing with
// a wheel. Not a camera of the console's game: off by default.
//
// The chase camera's update (1.0.0 main+0x2dfb04, 1.8.0 2eedf0, 1.9.0 31ed70) ends with two calls to the camera
// manager's view setter (version.c fpcam_set_view: x0 manager, w1 player, x2 &mode, x3 {eye, at, up} as floats 0-8):
// mode 0 with its smoothed eye, mode 1 with the view. Both calls go through host_fpcam_view (set fpcam,
// recomp/patches-mkw*.txt), which with the setting on rewrites the packet from the kart's frame and calls the setter.
// Only the chase camera's calls: replays, intros, demos and photo mode keep their cameras.
//
// The kart: [owner + 0x88], the owner being [camera + 0x10] with the player at +0x18. The camera is in x19, which the
// lifted caller keeps in a C local (recomp/README.md: x19-x28 are not in Cpu at a call); the owner is in x8 at the
// first call in the three versions (the load of w1 from [x8, #0x18] just before), and at the second only in 1.0.0, so
// it is kept per player from the first. The kart's rotation, 3x3 column-major at +8 (columns: right, up, forward; the
// camera parameters, romfs VehicleCameraUnitGParam, place the chase eye at (0, 0.8, -4.15) and the look-back eye at
// Z +4.1), its position at fpcam_kart_pos.
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "fpcam.h"
#include "gfx/nvn/host/gfx.h"
#include "host.h"
#include "platform/platform.h"
#include "version.h"
#include "vr/vr.h"

#define FPCAM_HOST 0xcf0         // patch page offset of host_fpcam_view (set fpcam)
#define FPCAM_SHAKE_HOST 0xce0   // patch page offset of host_fpcam_shake (set fpcam)
#define FPCAM_FADE_HOST 0xb80    // patch page offset of host_fpcam_fade (set fpcam)

// How far ahead of the eye the look-at point goes
#define LOOK_AHEAD 8.0f
// The driver's head and hat around the eye; the kart's front and the hands are further
#define NEAR_CM 45.0f

void fpcam_packet(const float rot[9], const float pos[3], const FpcamSeat *seat, float pk[9]) {
    const float *up = rot + 3, *fwd = rot + 6;
    // The game's look-back view puts its eye ahead of the kart: look backwards from the same seat
    float d = (pk[0] - pos[0]) * fwd[0] + (pk[1] - pos[1]) * fwd[1] + (pk[2] - pos[2]) * fwd[2];
    float back = d > 0 ? -1.0f : 1.0f, p = seat->pitch * 3.14159265f / 180.0f, cp = cosf(p), sp = sinf(p);
    for (int i = 0; i < 3; i++) {
        pk[i] = pos[i] + up[i] * seat->up + fwd[i] * seat->ahead;
        float look = back * fwd[i] * cp + up[i] * sp;
        pk[3 + i] = pk[i] + look * LOOK_AHEAD;
        pk[6 + i] = up[i] * cp - back * fwd[i] * sp;   // the view's up, tilted with it (the setter normalises it)
    }
}

static unsigned seen_version = ~0u;
static int on;
static float near_cut;       // MKW_FPCAM_NEAR, metres
static uint64_t seated_ns;   // the last view from the seat
static FpcamSeat seat = {1.25f, -0.05f, -18.0f};   // cfg.c's defaults; settings() reads the live values

// MKW_FPCAM and the seat (MKW_FPCAM_HEIGHT and MKW_FPCAM_AHEAD in cm, MKW_FPCAM_PITCH in degrees), read again when a
// setting changes (live sliders in the Screen tab)
static void settings(void) {
    unsigned v = cfg_version();
    if (v == __atomic_load_n(&seen_version, __ATOMIC_RELAXED)) return;
    seat = (FpcamSeat){(float)atof(cfg_value("MKW_FPCAM_HEIGHT")) / 100, (float)atof(cfg_value("MKW_FPCAM_AHEAD")) / 100,
                       (float)atof(cfg_value("MKW_FPCAM_PITCH"))};
    const char *cut = cfg_get("MKW_FPCAM_NEAR");
    near_cut = (cut ? (float)atof(cut) : NEAR_CM) / 100;
    __atomic_store_n(&on, cfg_int("MKW_FPCAM") != 0, __ATOMIC_RELAXED);
    __atomic_store_n(&seen_version, v, __ATOMIC_RELAXED);
}

int fpcam_on(void) {
    settings();
    return __atomic_load_n(&on, __ATOMIC_RELAXED);
}

// The picture is seen from the seat now, not by a camera of the game's own (an intro, a replay, the photo mode)
static int seated(void) {
    uint64_t at = __atomic_load_n(&seated_ns, __ATOMIC_RELAXED);
    return fpcam_on() && at && plat_now_ns() - at < 200000000;
}

float fpcam_near(void) { return seated() ? near_cut : 0; }

#define PLAYERS 8
static uint64_t owners[PLAYERS];   // each player's chase camera owner, from its mode 0 call

// The owner of the call's player: x8 when it holds it, else the one its earlier call had; 0 when none is known
static uint64_t owner_of(Cpu *c, uint32_t player) {
    uint64_t o = c->x[8];
    if (mem_guest_readable(o + 0x18, 4) && *(const uint32_t *)(uintptr_t)(o + 0x18) == player) {
        if (player < PLAYERS) __atomic_store_n(&owners[player], o, __ATOMIC_RELAXED);
        return o;
    }
    return player < PLAYERS ? __atomic_load_n(&owners[player], __ATOMIC_RELAXED) : 0;
}

// The VR headset's immersive view (MKW_VR, runtime/vr): the head turns the view of the only player, from the chase camera's
// eye or the seat's. In split screen the game stays on the headset's screen.
static void vr_view(uint32_t player, int again, uint64_t pk) {
    static uint64_t split_ns;
    if (!vr_immersive()) return;
    uint64_t now = kern_now_ns();
    if (player) split_ns = now;
    if (player || (split_ns && now - split_ns < 1000000000ull)) return;
    float p[9];   // (the packet is on the caller's stack, which mem_guest_readable never answers for)
    memcpy(p, (const void *)(uintptr_t)pk, sizeof p);
    if (!vr_head_view(again, p)) return;
    static int said;
    if (!said++) rt_log("fpcam: the headset turns the race's camera");
    memcpy((void *)(uintptr_t)pk, p, sizeof p);
}

static void host_fpcam_view(Cpu *c) {
    const RtVersion *ver = rt_version();
    uint64_t pk = c->x[3], owner = owner_of(c, (uint32_t)c->x[1]), kart = 0;
    int ok = owner && mem_guest_readable(owner + 0x88, 8) && (kart = *(uint64_t *)(uintptr_t)(owner + 0x88)) &&
             mem_guest_readable(kart, ver->fpcam_kart_pos + 12);
    static int said;
    if (fpcam_on() && !ok && !said++)
        rt_log("fpcam: no kart for player %u (owner %#llx, kart %#llx): the game's camera stays", (unsigned)c->x[1],
               (unsigned long long)owner, (unsigned long long)kart);
    if (fpcam_on() && ok) {
        float rot[9], pos[3], p[9];
        memcpy(rot, (const void *)(uintptr_t)(kart + 8), sizeof rot);
        memcpy(pos, (const void *)(uintptr_t)(kart + ver->fpcam_kart_pos), sizeof pos);
        memcpy(p, (const void *)(uintptr_t)pk, sizeof p);
        float game_eye[3] = {p[0], p[1], p[2]};
        FpcamSeat s = seat;
        fpcam_packet(rot, pos, &s, p);
        __atomic_store_n(&seated_ns, plat_now_ns(), __ATOMIC_RELAXED);
        // What it evaluated: the first calls and one in 1200 (about every 10 s at 60 fps with the two calls)
        static uint32_t calls;
        uint32_t n = __atomic_fetch_add(&calls, 1, __ATOMIC_RELAXED);
        if (n < 4 || n % 1200 == 0)
            rt_log("fpcam: player %u mode %d vehicle %#llx kart (%.2f %.2f %.2f) fwd (%.2f %.2f %.2f) "
                   "game eye (%.2f %.2f %.2f) eye (%.2f %.2f %.2f) at (%.2f %.2f %.2f)",
                   (unsigned)c->x[1], *(const int *)(uintptr_t)c->x[2], (unsigned long long)owner, pos[0], pos[1],
                   pos[2], rot[6], rot[7], rot[8], game_eye[0], game_eye[1], game_eye[2], p[0], p[1], p[2], p[3], p[4],
                   p[5]);
        memcpy((void *)(uintptr_t)pk, p, sizeof p);
    }
    vr_view((uint32_t)c->x[1], *(const int *)(uintptr_t)c->x[2] == 1, pk);   // (on the caller's stack too)
    rt_call(c, rt_main_addr(ver->fpcam_set_view), 4, c->x[0], c->x[1], c->x[2], pk);
}

// The camera shakes (bumps, landings, explosions), which the blender adds to the final view after the chase camera's:
// in first person they are cleared, as the game does in its own states without them, unless MKW_FPCAM_SHAKE is on
static void host_fpcam_shake(Cpu *c) {
    const RtVersion *ver = rt_version();
    int clear = (fpcam_on() || vr_immersive()) && !cfg_int("MKW_FPCAM_SHAKE");
    rt_call(c, rt_main_addr(clear ? ver->fpcam_shake_clear : ver->fpcam_shake_fn), 2, c->x[0], c->x[1]);
}

// The racer the camera goes into fades out (1.0.0 main+0x527248, 1.8.0 124860, 1.9.0 a1c00): each of the 24 has a sphere,
// and with a view's eye in it, the vehicle's and the driver's opacity in that view go down to 0; the eye has to be half a
// metre further for them to come back. The seat is inside the player's own: in free roam, no handlebar, hands nor shadow
// (in a race the game does it only to one that it marks for it). From the seat the function sees no eye. The manager (x0)
// keeps them at fpcam_fade_eyes: their number, and at +8 the array, 0x18 bytes each: three floats and whether there is one.
#define FADE_VIEWS 8
static void host_fpcam_fade(Cpu *c) {
    const RtVersion *ver = rt_version();
    uint64_t eyes = c->x[0] + ver->fpcam_fade_eyes, at = *(const uint64_t *)(uintptr_t)(eyes + 8);
    int n = at && seated() ? *(const int *)(uintptr_t)eyes : 0;
    uint8_t had[FADE_VIEWS];
    if (n > FADE_VIEWS) n = FADE_VIEWS;
    for (int v = 0; v < n; v++) {
        uint8_t *on_at = (uint8_t *)(uintptr_t)(at + 0x18 * (uint64_t)v + 12);
        had[v] = *on_at, *on_at = 0;
    }
    rt_call(c, rt_main_addr(ver->fpcam_fade_fn), 1, c->x[0]);
    for (int v = 0; v < n; v++) *(uint8_t *)(uintptr_t)(at + 0x18 * (uint64_t)v + 12) = had[v];
}

void fpcam_host(uint64_t patch_page) {
    if (!rt_version()->fpcam_set_view) return;
    rt_register_host(patch_page + FPCAM_HOST, host_fpcam_view);
    rt_register_host(patch_page + FPCAM_SHAKE_HOST, host_fpcam_shake);
    rt_register_host(patch_page + FPCAM_FADE_HOST, host_fpcam_fade);
}
