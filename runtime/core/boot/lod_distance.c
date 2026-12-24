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
#include "cfg.h"
#include "host.h"
#include "version.h"

#define LOD_DISTANCE_HOST 0xc70   // patch page offset of host_lod_prepare
enum { LOD_FACTOR = 0x80 };       // the field, a float

static uint64_t orig;

static void host_lod_prepare(Cpu *c) {
    static float base, last;   // what the game had there, and what it was given
    float *f = (float *)(uintptr_t)(c->x[0] + LOD_FACTOR);
    if (*f != last) base = *f;
    float k = (float)cfg_double("MKW_DETAIL_DISTANCE") / 2;
    if (!(k >= .25f && k <= 8)) k = 1;
    static float told = 1;
    if (k != told) rt_log("detail distance: %gx the console's", (double)(told = k));
    *f = last = base * k;
    rt_call(c, orig, 8, c->x[0], c->x[1], c->x[2], c->x[3], c->x[4], c->x[5], c->x[6], c->x[7]);
}

void lod_distance_host(uint64_t patch_page) { rt_register_host(patch_page + LOD_DISTANCE_HOST, host_lod_prepare); }

// With main relocated, before the game runs
void lod_distance_init(uint64_t patch_page) {
    const RtVersion *v = rt_version();
    uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->lod_prepare_slot);
    if (!slot || *slot != rt_main_addr(v->lod_prepare_fn)) {
        rt_log("detail distance: game version %s takes it at start only (MKW_DETAIL_DISTANCE)", v->display);
        return;
    }
    orig = *slot;
    *slot = patch_page + LOD_DISTANCE_HOST;
}
