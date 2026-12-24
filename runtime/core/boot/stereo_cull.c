// Stereoscopic 3D: what only one eye sees is drawn too. The game leaves out what lies beyond the sides of its own camera's
// view, before it records a draw, and an eye beside that camera sees a little further to one side: near things there were
// missing in a strip at the outer edge of one eye's picture, wider with more depth (at 300 % about 5 % of the width,
// 22/12/2026).
//
// So the sides are moved out to where either eye sees. The game makes a view's volume from its camera early in the frame
// (1.9.0 main+0x315440), copies it into the blocks the shaders read, tells the view's modules (a virtual call per view,
// main+0x17c440) and then tests the scene's objects against it on several threads. The hook is on that call: the
// shaders' copies are made by then and stay as they are. Its vtable slot points at a host function, as race_scene.c's do.
//
// The volume is made again from the projection beside it, not from what it held: doing it twice changes nothing.
#include <math.h>
#include <string.h>

#include "host.h"
#include "platform/platform.h"
#include "version.h"
#include "vk_stereo.h"

#define STEREO_CULL_HOST 0xc80   // patch page offset of host_cull_view
#define CONV_MARGIN 1.25f        // the convergence is the last drawn frame's: this frame's may be a little further
#define ENTRIES_MAX 64           // 28 on 1.9.0

// The view manager (x3 of the call) holds the cameras: the scene's, once per level of detail, then the sun's and unused ones,
// which are not perspective
enum { VIEW_COUNT = 0x10, VIEW_ENTRIES = 0x18, ENTRY = 0x490 };
// An entry, in floats. A plane is a unit normal pointing out and w: a point is outside where n.p - w > 0 in view space, but
// n.p + w > 0 in the world.
enum {
    E_EYE = 0x30 / 4,        // 3x4, view to world: the rotation and the camera's position
    E_CLASS = 0x60,          // (bytes) the volume object's vtable
    E_SIDE = 0x68 / 4,       // the planes in view space: left, right, top, bottom
    E_NEAR = 0xa8 / 4,       // its corners at the near distance: two on the left, two on the right
    E_FAR = 0xd8 / 4,
    E_PROJ = 0x1a8 / 4,      // 4x4 by rows
    E_ZNEAR = 0x228 / 4, E_ZFAR = 0x22c / 4,
    E_WORLD = 0x24c / 4,     // the planes in the world: left, right, then four the eyes share
    E_BOX = 0x2ac / 4,       // the box around it in the world: least, greatest
    E_BOX2 = 0x2f0 / 4,      // the same, 4 floats each
    E_WORLD2 = 0x310 / 4,    // the world's planes again, 8 floats each
};

// d: how far each eye is from the camera; s: what that is at a distance of 1 seen from the screen's plane (d / convergence)
int stereo_cull_widen(float *e, float d, float s) {
    const float *p = e + E_PROJ, *iv = e + E_EYE;
    float zn = e[E_ZNEAR], zf = e[E_ZFAR];
    if (!(p[0] > 1e-3f) || p[14] != -1 || p[15] != 0 || !(zn > 0) || !(zf > zn) || !(d >= 0) || !(s >= 0) || !isfinite(d + s))
        return 0;   // not a perspective one
    float lo[3] = {INFINITY, INFINITY, INFINITY}, hi[3] = {-INFINITY, -INFINITY, -INFINITY};
    for (int side = 0; side < 2; side++) {
        // x at the distance z: the two eyes' views together, at every distance
        float out = side ? 1.f : -1.f, t = (1 + out * p[2]) / p[0] + s, n = 1 / sqrtf(1 + t * t);
        float v[4] = {out * n, 0, t * n, d * n}, w[4];
        memcpy(e + E_SIDE + 4 * side, v, sizeof v);
        for (int i = 0; i < 3; i++) w[i] = iv[4 * i] * v[0] + iv[4 * i + 2] * v[2];
        w[3] = -(v[3] + w[0] * iv[3] + w[1] * iv[7] + w[2] * iv[11]);
        memcpy(e + E_WORLD + 4 * side, w, sizeof w);
        memcpy(e + E_WORLD2 + 8 * side, w, 3 * sizeof *w);
        e[E_WORLD2 + 8 * side + 4] = w[3];
        for (int c = 0; c < 4; c++) {
            float *q = e + (c & 2 ? E_FAR : E_NEAR) + 3 * (2 * side + (c & 1));
            q[0] = out * (d + (c & 2 ? zf : zn) * t);
            for (int i = 0; i < 3; i++) {
                float x = iv[4 * i] * q[0] + iv[4 * i + 1] * q[1] + iv[4 * i + 2] * q[2] + iv[4 * i + 3];
                lo[i] = fminf(lo[i], x), hi[i] = fmaxf(hi[i], x);
            }
        }
    }
    memcpy(e + E_BOX, lo, sizeof lo), memcpy(e + E_BOX + 3, hi, sizeof hi);
    memcpy(e + E_BOX2, lo, sizeof lo), memcpy(e + E_BOX2 + 4, hi, sizeof hi);
    return 1;
}

static uint64_t page, orig, volume_class;
static int mode;   // MKW_STEREO_CULL (rt_knob): 0 leaves the game's volume

static void host_cull_view(Cpu *c) {
    uint64_t view = c->x[3];
    uint32_t stage = (uint32_t)c->x[1];
    float conv, k = vk_st_apart(&conv);   // read before the call: it is free to change the registers
    rt_call(c, orig, 4, c->x[0], c->x[1], c->x[2], view);
    if (stage || !(k > 0) || !view || !RT_KNOB_ON(mode)) return;
    uint32_t n = LD32(view + VIEW_COUNT);
    uint64_t e = LD64(view + VIEW_ENTRIES);
    static int told;
    if (n > ENTRIES_MAX && !told++) rt_log("stereo cull: %u cameras, more than expected: left as they are", n);
    for (uint32_t i = 0; e && n <= ENTRIES_MAX && i < n; i++, e += ENTRY) {
        if (LD64(e + E_CLASS) != volume_class) return;
        float *f = (float *)(uintptr_t)e, s = k / f[E_PROJ];
        stereo_cull_widen(f, s * conv * CONV_MARGIN, s);
    }
}

void stereo_cull_host(uint64_t patch_page) { rt_register_host(patch_page + STEREO_CULL_HOST, host_cull_view); }

// The game has made its vtables read-only by then: the slot's page is opened for the one write. A call in progress goes on.
static int slot_set(uint64_t *slot, uint64_t to) {
    uint64_t at = (uint64_t)(uintptr_t)slot & ~0xfffull, end;
    int was = plat_mem_state(at, at + 0x1000, &end);
    if (was != PLAT_PROT_RW && !plat_mem_protect(at, 0x1000, PLAT_PROT_RW)) return 0;
    __atomic_store_n(slot, to, __ATOMIC_RELEASE);
    if (was != PLAT_PROT_RW) plat_mem_protect(at, 0x1000, was);
    return 1;
}

void stereo_cull_init(uint64_t patch_page) { page = patch_page; }   // with main relocated, before the game runs

// Once, with the first picture in 3D: a game that stays in 2D keeps its own function, and its log says nothing.
void stereo_cull_on(void) {
    static int done;
    if (done || !page) return;   // (a replayed capture has no game)
    done = 1;
    const RtVersion *v = rt_version();
    if (!(mode = rt_knob("STEREO_CULL", "1"))) return;
    uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->cull_view_slot);
    if (!slot || *slot != rt_main_addr(v->cull_view_fn)) {
        rt_log("stereo cull: not known for game version %s: in 3D near things may be missing at the picture's sides", v->display);
        return;
    }
    volume_class = rt_main_addr(v->view_volume_class);
    orig = *slot;
    if (!slot_set(slot, page + STEREO_CULL_HOST)) rt_log("stereo cull: the game's vtable could not be written");
}
