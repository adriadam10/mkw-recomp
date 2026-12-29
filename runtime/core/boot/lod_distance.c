// MKW_DETAIL_DISTANCE (Graphics tab), live: how far away objects appear, change to their simpler models and lose their
// shadows.
//
// 1.9.0 reads the console's LODDistanceRatio (2 in System/GymlArchive's general_format, what sdk/fs/romfs_res.c writes the
// setting to) and never uses it: nothing reads it again (a hardware watch on it from the start into a race, 23/12/2026).
// 1.8.0 has the same method in the same slot; whether it uses the ratio is not known, so with this hook it stays 2.
// The factor that counts is a field of the object that prepares the models' levels of detail, 1 from its constructor on.
// Once a frame its method copies it to a global, which multiplies every distance of the models' tables (visible, mesh,
// far model, shadow), but those of the few models marked to ignore it. The hook is on that method's vtable slot, as in
// race_scene.c. The console's 2 is the factor 1.
//
// What stays: the game loads an object at its own distance (500 m the small ones) and shows none before.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "version.h"
#include "vk_exec.h"

#define LOD_DISTANCE_HOST 0xc70   // patch page offset of host_lod_prepare
enum { LOD_FACTOR = 0x80 };       // the field, a float

static uint64_t orig;

// MKW_DETAIL_DISTANCE=dynamic (1.8.0 and 1.9.0): each of the 20 places that multiply a distance by the factor loads its address
// from the patch page (set lodread), so they need not share one. Only two kinds cost a frame anything (A/B blocks in one
// race, RTX 3060 Laptop at 90 fps, bound by the CPU, 26/12/2026): how far a model is drawn at all (VISIBLE), and where
// it changes to simpler ones (SIMPLER). The others stay the console's: 0.0 to 0.1 ms of 11. SIMPLER at 1/8 cannot be told
// apart in still pictures. VISIBLE at 0.35 loses the item boxes down the road, 0.5 keeps them, so it goes no lower.
enum { READERS = 20, READER_PTR = 0xb00, VISIBLE = 0xc400, SIMPLER = 0x13800 };
#define VISIBLE_MIN .5f
#define SIMPLER_AT .125f
static float cell[3];   // the factor of each kind: the others, VISIBLE, SIMPLER

// VISIBLE follows the time an image takes, a little every half second in a race so that nothing pops in a row: shorter
// while images come later than MKW_FPS asks (with auto the console's rate: 60, and 30 with three or four players, whose
// race would else count as late for its whole length), back toward the console's while they come on time.
static float visible_now(void) {
    static float k = 1;
    static uint64_t last;
    static double sum;
    static int n, views;   // the most views of a frame in this half second: a frame the replay has not begun has none
    uint64_t now = plat_now_ns();
    double ms = last ? (double)(now - last) / 1e6 : 0;
    last = now;
    if (!race_scene_on() || ms > 100) return sum = 0, n = 0, views = 0, k;
    sum += ms, n++;
    int v = vk_exec_frame_views();
    if (v > views) views = v;
    if (sum < 500) return k;
    int fps = atoi(cfg_value("MKW_FPS"));   // 0: auto, game
    // At a free frame rate (over 60) it still holds 60: a cap the PC never reaches would keep it at its shortest
    double avg = sum / n, want = 1000.0 / (fps > 60 ? 60 : fps > 0 ? fps : views > 2 ? 30 : 60);
    sum = 0, n = 0, views = 0;
    if (avg > want * 1.02) k *= .85f;   // at 17.5 ms the race already runs at 95 % of its speed
    else if (avg < want * 1.005) k *= 1.03f;
    if (k < VISIBLE_MIN) k = VISIBLE_MIN;
    if (k > 1) k = 1;
    return k;
}

static void factors(float base, float k) {
    static int mode = -1;   // MKW_LOD_DYNAMIC=ab: only in the B blocks, to measure
    if (mode < 0) mode = rt_knob("LOD_DYNAMIC", "1");
    cell[0] = cell[1] = cell[2] = base * k;
    if (strcmp(cfg_value("MKW_DETAIL_DISTANCE"), "dynamic")) return;
    float v = visible_now();
    if (!RT_KNOB_ON(mode)) return;
    cell[1] = base * v;
    cell[2] = base * SIMPLER_AT;
}

static void host_lod_prepare(Cpu *c) {
    static float base, last;   // what the game had there, and what it was given
    float *f = (float *)(uintptr_t)(c->x[0] + LOD_FACTOR);
    if (*f != last) base = *f;
    float k = (float)cfg_double("MKW_DETAIL_DISTANCE") / 2;
    if (!(k >= .25f && k <= 8)) k = 1;
    static float told = 1;
    if (k != told) rt_log("detail distance: %gx the console's", (double)(told = k));
    *f = last = base * k;
    factors(base, k);
    rt_call(c, orig, 8, c->x[0], c->x[1], c->x[2], c->x[3], c->x[4], c->x[5], c->x[6], c->x[7]);
}

void lod_distance_host(uint64_t patch_page) { rt_register_host(patch_page + LOD_DISTANCE_HOST, host_lod_prepare); }

// With main relocated, before the game runs
void lod_distance_init(uint64_t patch_page) {
    const RtVersion *v = rt_version();
    if ((v->number == 180 || v->number == 190) && cfg_int("MKW_LOD_READ")) {
        uint64_t *ptrs = (uint64_t *)(uintptr_t)(patch_page + READER_PTR);
        cell[0] = cell[1] = cell[2] = 1;
        for (int i = 0; i < READERS; i++)
            ptrs[i] = (uint64_t)(uintptr_t)&cell[VISIBLE >> i & 1 ? 1 : SIMPLER >> i & 1 ? 2 : 0];
    }
    uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->lod_prepare_slot);
    if (!slot || *slot != rt_main_addr(v->lod_prepare_fn)) {
        rt_log("detail distance: game version %s takes it at start only (MKW_DETAIL_DISTANCE)", v->display);
        return;
    }
    orig = *slot;
    *slot = patch_page + LOD_DISTANCE_HOST;
}
