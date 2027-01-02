// Code patch sets (recomp/patches.py, gen.py --patches). The generator lifts both the original and the replacement
// instructions of every patched site, and rt_patch_on[set] picks one when the site runs, so a set is switched at start
// without touching code, and also while the game runs (rt_patch_switch: the frame-limit setting of the menu). The sets,
// their environment switches and defaults, and the patch page come from the game code's tables (gamelib.h, from the
// generated patches.h); without them (C generated without --patches) there are no sets and every site runs the
// original.
//
// The patch page is the first 4 KiB page after main's image, inside the module window memory.c reserved: replacement
// code reaches it with one adrp, as MacNativeGames' data page after main (games/totk/runtime/game_patches.c). Its
// layout belongs to the sets that use it.
// Probe modes never call rt_patches_init: every set stays off.
#include "cfg.h"
#include "platform/platform.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fpcam.h"
#include "fs.h"
#include "movie_rate.h"
#include "photo_pointer.h"
#include "gamelib.h"
#include "gfx.h"
#include "hacks.h"
#include "hud_layouts.h"
#include "host.h"
#include "version.h"
#include "vr/vr.h"
#include "vk.h"

#define OUTPUT_SIZE 0xfd0   // patch page offset of the output size (recomp/patches-mkw.txt, set output)
#define OUTPUT_SCENE_SCALE 0.65   // the docked scene renders at this share of For3D (sdk/fs/romfs_res.c SCENE_SCALE)
#define SHADOW_HOST 0xfc0   // patch page offset of host_shadow_rb (set shadow)
#define SEED_HOST 0xfb0     // patch page offset of host_seed_tick (set seed)
                            // 0xfa0: game.c host_frame_update (MKW_FPS)
#define SHADOW_POOL_HOST 0xf90   // patch page offset of host_shadow_pool (set shadow)
#define CAMERA_FOV_HOST 0xf30    // race camera FOV before its caches and projection/frustum updates
#define ASPECT_HOST 0xf80        // patch page offset of host_aspect (set aspect)
#define UI_PROJ_HOST 0xf70       // patch page offset of host_ui_proj (set aspect)
#define UI_ROWS_HOST 0xf60       // patch page offset of host_ui_rows (older game code)
#define CAMERA_EVENT_HOST 0xf50  // patch page offset of host_camera_event (set camera, 1.8.0)
#define ROT_CURVE_HOST 0xcc0     // patch page offsets of curve_thin.c's (set curves, 1.8.0 and 1.9.0): host_rot_curve,
#define VALUE_CURVE_HOST 0xcb0   // host_value_curve
#define POINT_CURVE_HOST 0xca0   // and host_point_curve
#define PATH_SCORE_HOST 0xcd0    // patch page offset of host_path_score (path_score.c, set paths, 1.8.0 and 1.9.0)
#define PARAM_LOAD_HOST 0xb90    // patch page offset of host_param_load (missing_params.c, set missparam)
#define UI_ROWS2_HOST 0xf40      // patch page offset of host_ui_rows2 (older game code)
#define FX_VIEW_HOST 0xf20       // patch page offset of host_fx_view (set aspect)
#define DISPLAY_SIZE_HOST 0xf10  // patch page offset of host_display_size (set display, 1.8.0)
#define DISPLAY_SET_HOST 0xf00   // patch page offset of host_display_set (set display, 1.8.0)
#define RENDER_SIZES_HOST 0xc60  // patch page offset of host_render_sizes (set rendersize, 1.0.0)
#define UI_SET_HOST 0xd00        // DrawInfo writer; 0xd10 is the motion-budget hook
#define LOGIC_HZ_HOST 0xde0      // patch page offset of host_logic_step (set logichz)
#define LOGIC_IV_HOST 0xdd0      // patch page offset of host_logic_copy (set logichz)
#define LOGIC_DATA 0x000         // patch page offset of the step's values at N Hz the logichz sites load (LogicData)
#define MOTION_BUDGET_HOST 0xd10 // below graphchk_edge.c's last host, at 0xd20 (1.8.0 motion bake)
#define UI_SCISSOR_HOST 0xc50    // patch page offset of host_ui_scissor (set uiproj)
#define UI_CAPTURE_HOST 0xc40    // patch page offset of host_ui_capture (set uiproj)
#define PANE_MATRIX_HOST 0xdf0   // patch page offset of host_pane_matrix (set aspect), below race_scene.c's
                                 // 0xe00-0xef0: race_scene.c, one per node (RT_RACE_HOST)
// The guest functions the sets call or recognise, per game version (version.h; 1.0.0: main+0x233358 RenderBuffer
// creation, main+0x8eb6b0 the render-buffer allocator setup that main+0x37b520 allocates from, main+0x67aa40 operator
// new(size, heap, alignment), main+0x8eb9dc one pool of that allocator, main+0x922088 and main+0x15585a8 two
// sead::Random constructors after their GetSystemTick call). A set whose sites are not in the version's patch table
// never runs these.
#define GUEST_RENDERBUFFER_CREATE rt_main_addr(rt_version()->rb_create)
#define GUEST_RB_ALLOCATOR_INIT rt_main_addr(rt_version()->rb_alloc_init)
#define GUEST_RB_POOL_NEW rt_main_addr(rt_version()->rb_pool_new)
#define GUEST_RB_POOL_INIT rt_main_addr(rt_version()->rb_pool_init)
#define GUEST_EXPHEAP_CREATE rt_main_addr(rt_version()->expheap_create)
#define GUEST_RANDOM_CTOR_LR rt_main_addr(rt_version()->random_ctor_lr)
#define GUEST_RANDOM_CTOR2_LR rt_main_addr(rt_version()->random_ctor2_lr)

// Each pose occupies one 3x4 float matrix per bone in workgroup memory. On a 32 KiB device the
// original 48 KiB batches let different lanes overwrite one another's matrices (including the
// collision poses). Round down to whole poses so ceil(total bytes / budget) allocates enough
// batch records for the floor(budget / pose bytes) poses the game puts in each dispatch.
static void host_motion_budget(Cpu *c) {
    uint32_t pose = LD16(c->x[19] + 0x18) * 48u;
    uint32_t limit = vk_compute_shared_limit();
    float budget = 49152.0f;
    if (limit < 49152 && pose)
        budget = (float)(pose > limit ? pose : limit / pose * pose);
    c->v[1] = 0;
    memcpy(&c->v[1], &budget, sizeof budget);
}

// The shadow set: MKW_SHADOW_SIZE (Graphics tab) in place of the cascaded shadow map size the game picks (3072 docked,
// 2048 handheld). Only a square buffer of 512 or more is resized: what the site's caller (main+0x22d45c) creates.
static uint32_t shadow_size;
// The second pool of the render-buffer allocator (shadow_second_pool): the bytes a map over 3072 grows, the bytes the
// scene's targets grow over 1440 lines (1.8.0's 2160 layer makes them 3840x2160 and the game's pool runs out with the
// console's map too: #255, s255c), and MKW_RB_EXTRA_MIB more.
static uint32_t rb_extra_mib, scene_lines;
static float scene_widen = 1;   // how much wider than 16:9 1.0.0 makes the scene's targets (set rendersize)
static uint64_t rb_obj;   // the render-buffer allocator (host_shadow_pool)
static int rb_pool_done, rb_pool_ok;
static int shadow_second_pool(Cpu *c);

static uint64_t map_bytes(uint32_t size) { return 3 * 2 * (uint64_t)size * size; }   // 3 cascades of D16

// 1.8.0's photo mode (with its stickers) makes targets of its own: at 1440 lines the game's pool has no room for them
// and main+0xa66e0 reads a null block as soon as Minus is pressed in free roam (#305; foto5 crashed, foto4 at 1080
// lines did not, 1.0.0 at 1440 did not: foto1). 128 MiB at 1440 lines, growing with the pixels, is a margin, not a
// measure (the runtime's region only takes memory as the pool uses it); foto6 checks it at 1440. Photo mode also makes
// a whole second shadow map while the race's stays (#440: "shadow map 4096x4096" and a 96 MiB image on entering it,
// then 3840x2160 targets, and a 0x1fe0000 block found no room in a 170 MiB pool): that map is counted whole on top.
#define PHOTO_MIB_1440 128u

// Hypothesis, measured in s255g: the game's 250 MiB pool holds the console's 1440-line targets with its 3072 map, so
// the targets take the rest and grow with the pixels.
static uint64_t second_pool_bytes(void) {
    uint64_t b = (uint64_t)rb_extra_mib << 20;
    if (shadow_size > 3072) b += map_bytes(shadow_size) - map_bytes(3072);
    uint64_t lines = scene_lines ? scene_lines : 1440;   // original: the window's lines, at most 1440
    if (rt_version()->number >= 180 || scene_lines > 1440)   // 1.0.0 over 1440 lines (render_sizes_lift): the same margin
        b += ((uint64_t)PHOTO_MIB_1440 << 20) * lines * lines / (1440ull * 1440) + map_bytes(shadow_size ? shadow_size : 3072);
    if (scene_lines > 1440)
        b += ((250ull << 20) - map_bytes(3072)) * ((uint64_t)scene_lines * scene_lines - 1440ull * 1440) / (1440ull * 1440);
    // 1.0.0 with wider targets (host_render_sizes): the same pool, their columns more (over 1440 lines the rows are above).
    if (scene_widen > 1) {
        double at = (double)(lines * lines) / (1440.0 * 1440.0), have = at > 1 ? at : 1;
        if (at * scene_widen > have) b += (uint64_t)((double)((250ull << 20) - map_bytes(3072)) * (at * scene_widen - have));
    }
    return (b + 0xffff) & ~0xffffull;
}

static void host_shadow_rb(Cpu *c) {
    uint32_t *w = (uint32_t *)(uintptr_t)(c->x[0] + 0x68), *h = (uint32_t *)(uintptr_t)(c->x[0] + 0x88);
    int map = *w == *h && *w >= 512;
    if (map && !rb_pool_done && second_pool_bytes()) rb_pool_ok = shadow_second_pool(c);
    if (shadow_size && map) {
        // Without the second pool a map over 3072 does not fit and main+0x37b520 reads a null block (issue #48, 4096
        // at 1440 lines: "no free second slot", then that crash after the character choice): the game's size then.
        if (shadow_size <= 3072 || rb_pool_ok) {
            static int logs;   // the game creates it again on every course change (#51: 43 000 lines in one log)
            if (*w != shadow_size && logs++ < 4)
                rt_log("patches: shadow map %ux%u instead of %ux%u (MKW_SHADOW_SIZE)", shadow_size, shadow_size, *w, *h);
            *w = *h = shadow_size;
        }
    }
    rt_call(c, GUEST_RENDERBUFFER_CREATE, 4, c->x[0], c->x[1], c->x[2], c->x[3]);
}

// The render-buffer allocator's pool is sized for the console's 3072 map (3 layers of D16) and 1440-line targets, and
// the shadow map shares it with the scene's targets: a larger map runs out when the map changes (issue #9; build/
// romfs-res, at 720 lines, hid it on Linux) and 1.8.0's 2160 layer runs out at the title (#255, #210). It cannot just
// get more memory at its init: the pool past ~256 MiB, or a second pool made then, takes bytes the game's later
// fixed-size heaps count on and it fails at boot (l9-d, l9-f, l9-k); the allocator adds a pool when full only with a
// heap in its config (+0x30; MKW's is 0) and a free slot in its pool table (it has one), from a heap that by then is
// full (l9-j); and the game's heaps keep ~146 MiB after boot, less than 2160 needs (s255d). So the table gets two
// slots (recomp/patches-mkw.txt) and, when the first map is made after boot, the second pool comes from memory of the
// runtime's own (mem_runtime_alloc) under a pead::ExpHeap of ours, taking nothing from the game.
static void host_shadow_pool(Cpu *c) {
    rb_obj = c->x[0];
    rt_call(c, GUEST_RB_ALLOCATOR_INIT, 2, rb_obj, c->x[1]);
}

// The second pool as the allocator makes one (main+0x37cdbc..0x37ce2c; its init's own, main+0x8eb85c..0x8eb890),
// from a heap of the game's own class over the runtime's region: pead::ExpHeap::create(start, size, name, lock, 0)
// places the heap at start, as the game's root heap is made (main+0xcf3050); name points at the characters' pointer.
static int shadow_second_pool(Cpu *c) {
    rb_pool_done = 1;
    uint64_t a[4] = {c->x[0], c->x[1], c->x[2], c->x[3]};   // host_shadow_rb passes them on
    uint64_t size = second_pool_bytes(), **table = (uint64_t **)(uintptr_t)(rb_obj + 0x2a90), heap = 0, pool = 0;
    if (!rb_obj || *(int32_t *)(uintptr_t)(rb_obj + 0x2a88) < 2 || (*table)[1]) {
        rt_log("patches: render-buffer allocator has no free second slot; no second pool (shadow map %u, %u lines)",
               shadow_size, scene_lines);
        return 0;
    }
    if (!GUEST_EXPHEAP_CREATE) {
        rt_log("patches: no ExpHeap::create for this version; no second pool (shadow map %u, %u lines)", shadow_size,
               scene_lines);
        return 0;
    }
    // the region holds the heap's header and the pool's alignment too
    uint64_t region_size = size + 0x200000, region = mem_runtime_alloc(region_size, "render-buffer pool");
    if (region) {
        static const char text[] = "mkw-recomp render-buffer pool";
        uint64_t *name = mem_kernel_alloc(8 + sizeof text, 8);
        memcpy(name + 1, text, sizeof text);
        name[0] = (uint64_t)(uintptr_t)(name + 1);
        heap = rt_call(c, GUEST_EXPHEAP_CREATE, 5, region, region_size, (uint64_t)(uintptr_t)name, 1, 0);
    }
    if (heap) pool = rt_call(c, GUEST_RB_POOL_NEW, 3, 0x58, heap, 8);
    if (pool) {
        uint32_t count = *(uint32_t *)(uintptr_t)(rb_obj + 0x11c0);
        uint32_t flags = (*(uint8_t *)(uintptr_t)(rb_obj + 0x2a68) & 0x80) ? 0x104 : 4;
        rt_call(c, GUEST_RB_POOL_INIT, 8, pool, 0, 1, 7, count, size, flags, heap);
        (*table)[1] = pool;
    }
    rt_log("patches: render-buffer allocator: %s second pool of %#llx bytes on the runtime's own heap %#llx (shadow map "
           "%u, scene %u lines, MKW_RB_EXTRA_MIB %u)", pool ? "a" : "no", (unsigned long long)size,
           (unsigned long long)heap, shadow_size, scene_lines, rb_extra_mib);
    for (int i = 0; i < 4; i++) c->x[i] = a[i];
    return pool != 0;
}

// The seed set: MKW_SEED (Hacks tab) in place of the clock the game seeds its random generator with (core/hacks/seed.c).
// Random::Random (main+0x922070 and 0x1558598) builds dozens of generators from several threads through one call site
// (hk-s4a/c: the same sites, another course): those two are told apart by their creator, whose return address their
// prologue saved at [sp+8] and [sp].
static void host_seed_tick(Cpu *c) {
    uint64_t lr = c->x[30];
    if (lr == GUEST_RANDOM_CTOR_LR) lr ^= *(const uint64_t *)(uintptr_t)(c->sp + 8) << 1;
    else if (lr == GUEST_RANDOM_CTOR2_LR) lr ^= *(const uint64_t *)(uintptr_t)c->sp << 1;
    c->x[0] = seed_tick(lr);
}

// The game at N Hz is the console's game with one step an image: NVN's present interval v counts vsyncs at N, and the
// image's step is its v/N s (1/N at N fps, 1/60 when a PC draws 60 of 120), the interval given as 1. An image longer
// than 1/60 s takes the console's steps, 1/60 s each and as many as 60 Hz frames it brings, with that count as the
// interval. Never several steps shorter than 1/60 (what v steps of 1/N were until 28/12/2026): each module repeats its
// own, in parallel with the others', all read one LogicData, and a counter added the image's 60 Hz frames again in each
// (time trial's clock at twice the game's time, lhz120-190d/e); the whole calc once per step draws and presents too
// (lhz120-190f). The interval is never 0: main+0x1ca400 (1.9.0 main+0x7e7b0) packs it into the high half of a counter
// and finishes when high - 1 == the substep (fps-libres: the 120 Hz hang of lhz120tt2-gc8, 13 runs of 13).
// What counts the steps as 60 Hz frames (a timer compared with 61) loads LogicData.frames60 instead, what adds the
// interval frames60v, and each constant of a fixed 1/60 s step (t += 1/60, 60 steps a second) loads its value for the
// image's step: the logichz sites of recomp/patches-mkw*.txt. Below, N is the steps a second of the image: 1 / step.
typedef struct {
    float step;          // 1/N s, for 1/60
    float rate;          // N, for 60.0
    float step2;         // 2/N, for 1/30
    float rate2;         // N/2, for 30.0
    float half_step;     // 1/(2N), for 1/120
    uint32_t frames60;   // 60 Hz frames of each step: 0 or 1, the remainder carried (120 fps: 0, 1, 0, 1)
    float frames60f;     // of the image, unrounded: for the sites that turn the interval into a float
    float rate_below;    // N * 59.999996 / 60, for phive's grid rate 59.999996 (0x426fffff) next to its 1/60 step
    float neg_step;      // -1/N, for -1/60
    uint32_t hold;       // 1 << 30 on an image without a 60 Hz frame, else 0: or'ed into a counter, no `== n` holds
    uint32_t frames60v;  // 60 Hz frames of the image, for the sites that add the interval once per image
    uint32_t steps;      // of the image, for what takes its count from the frame object (main+0x70f98c, 0x242cd9c)
    float clock60;       // what a clock kept in 60 Hz frames as a float adds to its whole part each step: the step's
                         // frames plus the part of the next one already run (120 fps: 0.5, 1, 0.5, 1)
    float item_bias;     // extra lead of a green shell's or fireball's target when all steps read the same clock60
} LogicData;
#define LOGIC_GRID 0x38   // after LogicData and below the slots: not 0 when a racer on the grid ran a step (main+0x643ad0)
_Static_assert(sizeof(LogicData) == LOGIC_GRID, "recomp/patches-mkw*.txt load LogicData's fields at these offsets");
static uint64_t logic_page;               // the patch page, from logic_hz_set
static uint32_t logic_acc[2];             // 60 Hz frames owed times MKW_LOGIC_HZ, below it, by the images up to 1/60 s and
static uint32_t logic_acc_hz;             // by the longer ones (logic_data): the game thread alone runs them
static const RtPatchSlot *logic_slots;    // the game code's slot lines (recomp/patches.py), from logic_hz_set
static int logic_nslots;

// What the game does once per 1/60 s step without a time in it (x += (target - x) * k, v *= f, v -= 1.0 each step)
// does the same per second at N when its constant is derived: k -> 1 - (1-k)^(60/N), f -> f^(60/N), 1.0 -> 60/N.
// An acceleration added each step to a velocity that is itself per step (v += a; x += v) goes as (60/N)^2: x after a
// second is a * N^2 / 2 (main+0x22f7200: its a is also the braking cap sqrt(2 d a), right per step with the same a).
static void logic_slots_fill(float r) {   // r: 60 / N
    static float filled;
    if (r == filled) return;
    filled = r;
    for (int i = 0; i < logic_nslots; i++) {
        const RtPatchSlot *s = &logic_slots[i];
        float v;
        memcpy(&v, &s->bits, sizeof v);
        float out = r == 1                      ? v   // the console's bits: 1 - (1 - v) rounds
                    : s->rule == RT_SLOT_LERP   ? 1.0f - powf(1.0f - v, r)
                    : s->rule == RT_SLOT_DECAY  ? powf(v, r)
                    : s->rule == RT_SLOT_SCALE2 ? v * r * r
                                                : v * r;
        memcpy((void *)(uintptr_t)(logic_page + s->off), &out, sizeof out);
    }
}

// The values of an image of `interval` vsyncs at hz into d.
static void logic_data(LogicData *d, uint32_t hz, uint32_t interval) {
    if (hz != logic_acc_hz) logic_acc_hz = hz, logic_acc[0] = logic_acc[1] = 0;   // entering or leaving time trial
    if (!interval) interval = 1;          // never seen (lhzcnt2: 1 or 2); a 0 hangs the modules
    int console = 60u * interval >= hz;   // 1/60 s or longer: the console's steps, frames of them (one at least)
    // A remainder for each kind: a short image's step has already taken the time it owes a frame for, and a long one
    // that got that frame too would take it again (images of 1 and 3 vsyncs in turn at 120 Hz ran at 1.25x)
    uint32_t *acc = &logic_acc[console];
    *acc += 60u * interval;
    uint32_t frames = *acc / hz;
    *acc %= hz;
    float n = console ? 60.0f : (float)hz / (float)interval;
    logic_slots_fill(60.0f / n);
    *d = (LogicData){1.0f / n, n, 2.0f / n, n / 2.0f, 0.5f / n, console ? 1 : frames,
                     console ? (float)frames : 60.0f / n, n * (59.999996f / 60.0f), -1.0f / n, frames ? 0 : 1u << 30, frames,
                     console ? frames : 1,
                     (float)(console ? 1 : frames) + (float)logic_acc[0] / (float)hz, 0};
}

// The logichz set where the frame's delegate copies NVN's present interval to the ModuleSystem (1.0.0 main+0x45e790
// and main+0x261bb80, 1.8.0 main+0x8d388 and main+0x2977b94; str w8, [x19, #0x50c]: x19 the system, w8 the
// interval). The copy runs once per image before the modules (one of the two: the second is the delegate's body, the
// first its inlined copy in main+0x45e6c8), so it sets the image's LogicData, and stores the steps it takes.
//
// MKW_FREE_FPS (game.c): the image's step is its own game time instead. What the game copied once at boot has to follow
// by itself: the physics world keeps its step (from the descriptor of main+0xe32d80) as dt, dt, 1/dt, dt, 1/dt, dt from
// +0x20 (main+0xe33e80), 1.9.0.
#define GUEST_PHIVE_190 0x37f5850   // the global holding the object with the world at +0xe8
static int free_ran;                // the last image had a free step

static void free_world_step(float dt) {
    static float had;
    static int told;
    if (rt_version()->number != 190) return;
    uint64_t o = *(const uint64_t *)(uintptr_t)rt_main_addr(GUEST_PHIVE_190);
    uint64_t w = o ? *(const uint64_t *)(uintptr_t)(o + 0xe8) : 0;
    if (!w) return;
    float *f = (float *)(uintptr_t)(w + 0x20);
    // the six of them as the constructor or the last image left them, or it is not the world
    float is = f[0];
    if (f[1] != is || f[3] != is || f[5] != is || f[2] != f[4] || !(is > 0.001f && is < 0.1f) || fabsf(f[2] * is - 1.0f) > 0.001f) {
        if (told != 2) told = 2, rt_log("game: the physics world's step is not where it was: %g %g %g %g %g %g", f[0], f[1], f[2], f[3], f[4], f[5]);
        return;
    }
    if (told != 1) told = 1, rt_log("game: the physics world's step %g follows the images (MKW_FREE_FPS, last %g)", is, had);
    f[0] = f[1] = f[3] = f[5] = had = dt;
    f[2] = f[4] = 1.0f / dt;
}

// The image's game time, its steps and the 1/60 s it completes, settled when the image begins (game.c
// host_frame_update): the game reads the pads before host_logic_copy. Every step brings the same 60 Hz frames, 0 or 1,
// as all of them read one LogicData.
#define PART_MAX (1 - 1.0 / 64)   // a float clock (clock60) of half an hour must not round it up to a whole frame
static struct { double dt, part; uint32_t whole, steps; int ready; } free_image;

// The wait before GO is a row of timers, and each hands over to the next an image later: with images shorter than
// 1/60 s GO came ~20 ms early for the racers, whose window for the start boost is 26 ms past their press (27/12/2026).
// Nothing drives yet, so there the game runs the console's own steps: 60 images a second of 1/60 s each.
static int countdown;   // 0 no, 1 a race began and its grid did not run yet, 2 on the grid
int race_countdown(void) { return countdown; }

static void countdown_update(void) {
    static int races;
    static uint64_t since;
    uint32_t *mark = (uint32_t *)(uintptr_t)(logic_page + LOGIC_GRID), grid = *mark;
    int was = countdown;
    *mark = 0;
    int begun = race_scene_races();
    if (!race_scene_on()) {   // a race of 60 Hz (time trial) or left before its grid: no GO to wait for in the menus
        races = begun, countdown = 0;
        return;
    }
    if (races != begun) races = begun, countdown = 1, since = plat_now_ns();
    if (race_scene_roam()) countdown = 0;
    else if (grid) countdown = 2;
    else if (countdown == 2 || (countdown && plat_now_ns() - since > 15000000000ull)) countdown = 0;
    if (!countdown != !was) rt_log("game: %s", countdown ? "the grid: 1/60 s steps until GO" : "GO: free frame rate");
}

int frame_free_begin(void) {
    static double acc;   // the part of a 60 Hz frame already run
    countdown_update();
    int console;
    double dt = frame_free_image(&console);
    uint32_t whole = (uint32_t)console;
    if (countdown) acc = 0;
    if (!console) acc += dt * 60.0, whole = (uint32_t)acc, acc -= whole;
    if (free_image.ready) dt += free_image.dt, whole += free_image.whole;   // an image that ran no step: its time stays owed
    const uint32_t most = (uint32_t)frame_free_steps_max();
    if (whole > most) whole = most;
    free_image.dt = dt < most / 60.0 ? dt : most / 60.0;
    free_image.whole = whole, free_image.steps = whole > 1 ? whole : 1, free_image.part = acc;
    free_image.ready = 1;
    return (int)free_image.steps;
}

// Whether the pads' state may change in this image. With MKW_FREE_FPS an image is often less than a 1/60 s step, and a
// button taken in one that completes no step starts its timers half a step early on average: after R the stick had
// ~249 ms to begin a drift instead of ~258 (27/12/2026). So the game sees a new state only in the images that complete
// a step, at most 60 times a second as on the console; the picture still moves in every image.
int frame_pad_tick(void) { return !frame_free() || free_image.whole != 0; }

// A green shell or fireball moves its own target one metre per tick at 60 m/s. Its body closes h = 60 * step of
// the gap each time, leaving q = 1 - h. The target lead computed from the image's final phase fits the last step.
// With k steps left after this one, its ideal lead is k*q more and its effect on the final position weighs q^k.
// All steps share one page, so give them the weighted mean. Two steps need q*q/(1+q) extra (without it a 58 Hz
// image averaged 53 m/s and the next 67). This fixes distance across the image. If the following image has no
// tick the body keeps the last step's velocity. Only long-running clocks need PART_MAX, so restore any clipped phase.
static float item_bias(uint32_t steps, double dt, double clipped) {
    if (steps == 1) return (float)clipped;
    double q = 1 - 60 * dt / steps, weight = 1, total = 1, extra = 0;
    for (uint32_t k = 1; k < steps; k++) {
        weight *= q;
        total += weight;
        extra += weight * k * q;
    }
    return (float)(clipped + extra / total);
}

static void logic_data_free(LogicData *d) {
    if (!free_image.ready) frame_free_begin();
    free_image.ready = 0;
    uint32_t steps = free_image.steps, whole = free_image.whole, frame = whole != 0;
    double part = free_image.part < PART_MAX ? free_image.part : PART_MAX;
    float step = (float)(free_image.dt / steps), n = 1.0f / step;
    logic_slots_fill(60.0f * step);
    *d = (LogicData){step, n, 2.0f * step, n / 2.0f, step / 2.0f, frame, (float)(free_image.dt * 60.0),
                     n * (59.999996f / 60.0f), -step, frame ? 0 : 1u << 30, whole, steps,
                     (float)(frame + part), item_bias(steps, free_image.dt, free_image.part - part)};
    free_ran = 1;
    free_world_step(step);
}

static void host_logic_copy(Cpu *c) {
    LogicData *d = (LogicData *)(uintptr_t)(logic_page + LOGIC_DATA);
    if (frame_free() && c->x[8]) logic_data_free(d);
    else {
        if (free_ran) free_ran = 0, free_world_step(1.0f / 60);   // as the boot made it (logic_hz_set)
        logic_data(d, (uint32_t)frame_logic_hz(), (uint32_t)c->x[8]);
    }
    *(uint32_t *)(uintptr_t)(c->x[19] + 0x50c) = d->steps;
}

// The logichz set at each writer of the ModuleSystem's step record (1.0.0 main+0x45e7ec and the event virtual
// main+0x159fe4; x8 the record, [system+0x500]): {1/N s, 60/N frames} for each substep instead of {1/60, 1.0}.
static void host_logic_step(Cpu *c) {
    float *rec = (float *)(uintptr_t)c->x[8];
    const LogicData *d = (const LogicData *)(uintptr_t)(logic_page + LOGIC_DATA);
    rec[0] = d->step;
    rec[1] = 60.0f / d->rate;
}

static void logic_hz_set(const RtGame *g) {
    frame_logic_hz_reread();   // the start screen may have changed MKW_FPS after its own pictures read it
    logic_page = g->patch_page;
    logic_slots = g->patch_slots, logic_nslots = g->npatch_slots;
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, "logichz")) {
            g->patch_on[i] = frame_logic_hz() != 60;
            // The values for the boot, before the first image: until it, the game read 1/N, N and every slot as 0. Its
            // steps are not images there, so each is the console's: 1/60 s and one frame
            if (g->patch_on[i]) {
                LogicData *d = (LogicData *)(uintptr_t)(logic_page + LOGIC_DATA);
                logic_data(d, 60, 1);
            }
            if (frame_logic_hz() != 60) rt_log("game: logic at %d Hz (MKW_LOGIC_HZ, set logichz on)", frame_logic_hz());
            return;
        }
    if (frame_logic_hz() != 60) rt_log("game: MKW_LOGIC_HZ=%d needs the logichz set, not in this game code: 60 Hz",
                                       frame_logic_hz());
    frame_logic_hz_60();
}

static void seed_set(const RtGame *g) {
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, "seed")) g->patch_on[i] = *cfg_value("MKW_SEED") != 0;
}

static void shadow_set(const RtGame *g) {
    shadow_size = (uint32_t)cfg_int_in("MKW_SHADOW_SIZE", 0, 4096);   // "console": 0
    const char *extra = cfg_get("MKW_RB_EXTRA_MIB");
    rb_extra_mib = extra ? (uint32_t)atoi(extra) : 0;
    scene_lines = (uint32_t)romfs_lines_asked();   // the targets' lines (romfs_res.c)
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, "shadow")) g->patch_on[i] = shadow_size != 0 || second_pool_bytes() != 0;
}

// The aspect set: MKW_ASPECT (Screen tab) wider than 16:9 shows more at the sides (Hor+): 21:9, 32:9, 48:9 or the window's
// own. Window also extends vertically below 16:9 (Vert+, set vertplus: the race FOV, version.c). Each camera's aspect
// follows the output (host_aspect/output_size); the 2D layouts fit without stretching (host_ui_proj).
static float aspect_out;     // the output's width / height; 0: 16:9, the set off
static float aspect_scale;   // aspect_out / (16 / 9)
static float aspect_of(void) {
    const char *a = cfg_value("MKW_ASPECT");
    int w = 16, h = 9;
    if (!strcmp(a, "window")) gfx_window_shape(&w, &h);
    else sscanf(a, "%d:%d", &w, &h);
    float r = w > 0 && h > 0 ? (float)w / (float)h : 0;
    if (!strcmp(a, "window") && r > 0 && r < 16.0f / 9) {
        if (rt_version()->aspect_first_lr) return r;
        rt_log("patches: tall Window has no FOV site on %s; keeping 16:9", rt_version()->display);
    }
    return r > 16.0f / 9 + 0.01f ? r : 0;
}

// A 16:9 view, or an 8:9 one doubled (half of a two-player split), within the mod's 0.008, is widened; other views
// (the menus' own) keep their aspect. The race's full view is 1280x720 at any output (uw-32x9b), two players' halves
// 640x720 (uw14-split); a 16:9 view narrower than the full one is a quarter of a three- or four-player split.
static volatile uint64_t split_at;   // 1 + the tick of the latest view of a split screen

static float aspect_widen(float w, float h) {
    float a = w / h, r = a < 1.2f ? 2 * a : a, d = r - 16.0f / 9;
    int on = d < 0.008f && d > -0.008f;
    if (on && (a < 1.2f || w < 1000)) split_at = frame_step_ticks() + 1;
    // The first distinct views, with the decision: a stretched picture (#122) is a view left out here
    static float seen[16][2];
    static volatile int32_t nseen;
    int n = __atomic_load_n(&nseen, __ATOMIC_ACQUIRE), k = 0;
    while (k < n && (seen[k][0] != w || seen[k][1] != h)) k++;
    if (k == n && n < 16 && __atomic_compare_exchange_n(&nseen, &n, n + 1, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        seen[n][0] = w, seen[n][1] = h;
        rt_log("patches: camera view %.0fx%.0f (%.3f): %s", w, h, a, on ? "fitted" : "kept");
    }
    return on ? aspect_scale : 1;
}

// The requested angle remains the source for all projection and frustum users. At 1.0.0 main+45fba4 (1.8.0 894a4),
// the race update has already stored aspect (460c10), but is about to replace the FOV and all three caches.
// Change the fresh request before those writes, not the caches that the game immediately overwrites.
static float aspect_fov_angle(float angle, float scale) {
    return 2.0f * atanf(tanf(angle * 0.5f) / scale);
}

// The entry's near distance, [entry+0x98], was stored just before in the three versions; nothing has read it yet.
static void host_camera_fov(Cpu *c) {
    float angle, half;
    memcpy(&angle, &c->v[0], sizeof angle);
    memcpy(&half, &c->v[rt_version()->fov_half_v], sizeof half);
    float a = *(float *)(uintptr_t)(c->x[rt_version()->fov_entry_x] + 0xb0);
    float *near_at = (float *)(uintptr_t)(c->x[rt_version()->fov_entry_x] + 0x98), seat = fpcam_near();
    if (seat > *near_at) *near_at = seat;
    if (aspect_scale > 0 && aspect_scale < 1 &&
        fabsf(a - (16.0f / 9) * aspect_scale) < 0.008f) {
        angle = aspect_fov_angle(angle, aspect_scale);
        c->v[0] = 0;
        memcpy(&c->v[0], &angle, sizeof angle);
    }
    float vr = vr_head_half_h();   // a VR headset's immersive view: as high as the eyes see
    if (vr > 0) {
        angle = 2.0f * atanf(vr);
        c->v[0] = 0;
        memcpy(&c->v[0], &angle, sizeof angle);
    }
    // Emulate the replaced fmul s8, s0, s13 (s14 on 1.8.0), including scalar upper-lane clearing.
    half *= angle;
    c->v[8] = 0;
    memcpy(&c->v[8], &half, sizeof half);
}

// The output the game made (output_size): 1.8.0's window textures, which the display size must fit (display_fit)
static uint32_t output_wh[2];

// A 16:9 display size fitted to the output's aspect (set display, 1.8.0): on a taller output the same width and the
// rows of its aspect, on a wider one the same rows and the columns of its aspect (both even), as aspect_tall_target
// adds rows instead of removing columns. Other sizes, and a 16:9 output, keep theirs. 1.8.0 crops its picture from
// the window textures, the output's size: a size that does not fit them is shrunk to fit, with its shape (at 32:9 a
// 5120x1440 size in 3840x2160 textures came out with its outer 640 columns black on each side).
static uint64_t display_fit(uint64_t wh) {
    uint32_t w = (uint32_t)wh, h = (uint32_t)(wh >> 32);
    if (!(aspect_scale > 0) || aspect_scale == 1 || !w || !h || fabsf((float)w / (float)h - 16.0f / 9) > 0.01f)
        return wh;
    float fw = (float)w, fh = (float)h;
    if (aspect_scale > 1) fw = fh * aspect_out;
    else fh = fw / aspect_out;
    float fit = 1;
    if (output_wh[0] && output_wh[1]) fit = fminf(1.0f, fminf((float)output_wh[0] / fw, (float)output_wh[1] / fh));
    uint32_t nw = ((uint32_t)(fw * fit + 0.5f) + 1) & ~1u, nh = ((uint32_t)(fh * fit + 0.5f) + 1) & ~1u;
    return nw | (uint64_t)nh << 32;
}

static void display_note(uint64_t wh, uint64_t fitted) {
    static int logged;
    if (fitted != wh && !logged++)
        rt_log("patches: display %ux%u made %ux%u (MKW_ASPECT, output %ux%u)", (unsigned)wh, (unsigned)(wh >> 32),
               (unsigned)fitted, (unsigned)(fitted >> 32), output_wh[0], output_wh[1]);
}

// In place of 1.8.0's store of the display's requested size in its per-mode update (version.c display_store): the
// same store, of the fitted size. The registers keep the original size, so the mode index the game derives from it
// right after is unchanged.
static void host_display_size(Cpu *c) {
    const RtVersion *v = rt_version();
    uint64_t wh = c->x[v->display_value_reg], fitted = display_fit(wh);
    *(uint64_t *)(uintptr_t)(c->x[v->display_base_reg] + 0x10) = fitted;
    display_note(wh, fitted);
}

// In place of the calls to 1.8.0's display size setter (display, const size *, slot): the setter itself, which also
// keeps the mode index of the original size, then its slot rewritten with the fitted size.
static void host_display_set(Cpu *c) {
    uint64_t display = c->x[0], size = c->x[1], slot = (uint64_t)(int64_t)(int32_t)c->x[2];
    rt_call(c, rt_main_addr(rt_version()->display_set_fn), 3, display, size, slot);
    uint64_t *at = (uint64_t *)(uintptr_t)(display + 0x10 + 8 * slot), wh = *at, fitted = display_fit(wh);
    *at = fitted;
    display_note(wh, fitted);
}

// 1.0.0's graphics settings (main+0xc0ff60) read the GParam's lines for the 3D scene and the screen, for one, two and
// four players at each of the two quality levels, and give each the columns of 16:9 in code (lines / 9 * 16): on a wider
// output the scene was drawn at 1280x720 and stretched to 1680x720 (#388). In place of its last call, once the twelve
// sizes are written and before anything reads them: the output's columns for the same lines, then the call.
#define RENDER_SIZES_AT 0x2d8   // twelve {uint32 width, height} in the settings object
#define RENDER_SIZES 12
static void render_sizes_widen(uint32_t (*wh)[2]) {
    if (!(aspect_scale > 1)) return;
    for (int i = 0; i < RENDER_SIZES; i++) {
        uint32_t w = wh[i][0], h = wh[i][1];
        if (!w || !h || fabsf((float)w / (float)h - 16.0f / 9) > 0.03f) continue;   // lines / 9 rounds down: 1408x800
        wh[i][0] = ((uint32_t)((float)h * aspect_out + 0.5f) + 1) & ~1u;   // as output_size: the screen's is the output's
    }
}

// The same function caps every size at 1440 lines: MKW_RESOLUTION=2160 asked for 3324 lines of 3D and 2160 of screen, and
// all twelve came out 2560x1440, so the 3D was drawn at 1440 lines and stretched to the 3840x2160 output (#777). The
// capped ones get the lines asked for: the even entries are the screen's, the odd ones the 3D scene's (written in pairs
// for one, two and four players; with nothing set, the lower level's are 1080 and 900 or 1080). lines / 9 * 16 as the
// game does, so 1441 stays 2560x1440. Only when the 3D asks for more than 1440 lines: with a temporal upscaler drawing
// it at 1440 or less, the upscaler already writes the output's size (vk_temporal.c RT).
#define RENDER_LINES_CAP 1440
static int render_sizes_lift(uint32_t (*wh)[2], int screen, int scene) {
    if (scene / 9 * 9 <= RENDER_LINES_CAP) return 0;
    for (int i = 0; i < RENDER_SIZES; i++) {
        if (wh[i][1] != RENDER_LINES_CAP) continue;
        uint32_t ninths = (uint32_t)(i & 1 ? scene : screen) / 9;
        wh[i][0] = ninths * 16, wh[i][1] = ninths * 9;
    }
    return 1;
}

static void host_render_sizes(Cpu *c) {
    uint32_t (*wh)[2] = (uint32_t (*)[2])(uintptr_t)(*(uint64_t *)(uintptr_t)c->x[0] + RENDER_SIZES_AT);   // x0: &settings
    uint32_t w = wh[1][0], h = wh[1][1];
    render_sizes_lift(wh, romfs_resolution_lines(), romfs_resolution_3d_lines());
    render_sizes_widen(wh);
    static int logged;
    if (wh[1][0] != w && !logged++)
        rt_log("patches: 3D scene %ux%u made %ux%u, screen %ux%u (MKW_RESOLUTION, MKW_ASPECT)", w, h, wh[1][0], wh[1][1], wh[0][0], wh[0][1]);
    rt_call(c, rt_main_addr(rt_version()->render_sizes_next), 1, c->x[0]);
}

// In place of fdiv s0, s0, s1 (recomp/patches-mkw.txt): the camera's aspect, fitted.
static void host_aspect(Cpu *c) {
    float w, h;
    memcpy(&w, &c->v[0], sizeof w), memcpy(&h, &c->v[1], sizeof h);
    float scale = aspect_widen(w, h);
    // Keep the first projection's 16:9 layout calibration. The second projection receives
    // the race camera's fresh corrected request at 45fba4. UI draw projections fit the 16:9 canvas separately.
    if (scale < 1 && c->x[30] == rt_main_addr(rt_version()->aspect_first_lr)) scale = 1;
    float a = w / h * scale;
    c->v[0] = 0;
    memcpy(&c->v[0], &a, sizeof a);
}

// In place of the bl to nn::ui2d::DrawInfo's projection getter (main+0x1682c9c: the 4x4 at [x0+0x10] to [x1]) from the
// two draw constant-buffer setups of the 2D layouts: the same copy, and a 16:9 projection gets its x row narrowed by
// 16:9 over the output's aspect, so the 2D keeps its shape in the middle 16:9 of a wider picture: the idea of oot-mod's
// 2D canvas hook (craftycorvid/oot-mod c5ccd1c, MIT; docs/project/research.md). MKW's layouts are drawn in perspective (uw6-menu: rows 1.358 0 0 0 /
// 0 2.414 0 0 / 0 0 -1.0002 1301.94 / 0 0 -1 1303.68, 45 degrees at 16:9), not through the orthographic cameras of
// main+0x460c10 (uw5-menu: none of those calls). Row-major, x row first: x and y unskewed, its aspect m[5] / m[0].
static int is_16x9(const float *m) {
    if (m[1] || m[2] || m[4] || m[6] || m[8] || m[9] || m[12] || m[13]) return 0;
    float a = m[0] ? m[5] / m[0] : 0, d = (a < 0 ? -a : a) - 16.0f / 9;
    return d < 0.008f && d > -0.008f;
}

// Whether the UI hooks may read what they are handed. ui_full_screen, ui_tall_backdrop and host_ui_proj test x22 and
// x23 on every 2D draw setup of an output that is not 16:9, a pane's or not, before reading the pane's first 0xa0 or
// 0xe0 bytes. The platform's test (plat_mem_readable) is a VirtualQuery on Windows, which walks the page tables from
// that page to the end of its committed run (a bench of ours: 5 us for 2 MiB, 195 us for 64 MiB, 7.2 ms for 1 GiB)
// inside the reservation the replay thread's GetWriteWatch reads, and the two contend. A pane is a nn::ui2d object in
// the game's memory, which memory.c's books answer with no system call (mem_guest_readable); the platform is asked
// only where they cannot vouch for the range. Windows, 1.8.0 at 3440x1440, a session of two races with MKW_AB=10
// (25/11/2026): about 3 800 checks a second, whose VirtualQuery calls took 0.49 s of the game's threads a second;
// with the books, GetWriteWatch took 11 us a query instead of 81 (the same ~175 queries a race frame) and the replay
// 9.0 ms a race frame instead of 21.1. In check mode (the title, then a Grand Prix) the books answered all 2.9 million
// checks, the same as the platform each time.
// MKW_UI_PANE_MAP (default 1; "ab": the books in the MKW_AB B blocks only): 0 asks the platform every time, as before;
// check asks both and keeps the platform's answer, counting where they differ. With MKW_TRACE=perf, or in check mode,
// a line every 10 s counts the checks, those the books answered and the platform's calls with their time.
enum { PANE_CHECKS, PANE_BOOKS, PANE_ASKED, PANE_ASK_NS, PANE_ASK_MAX_NS, PANE_BOOKS_ONLY, PANE_PLAT_ONLY, PANE_STATS };
static volatile int64_t pane_stat[2][PANE_STATS];   // [schedule side]
static volatile int64_t pane_report_ns;              // plat_now_ns of the last line, 0 before the first check
static volatile int pane_mode_v = -1;                // 0, 1, A/B schedules or check

static int pane_mode(void) {
    int m = __atomic_load_n(&pane_mode_v, __ATOMIC_ACQUIRE);
    if (m >= 0) return m;
    const char *e = cfg_get("MKW_UI_PANE_MAP");
    m = e && !strcmp(e, "check") ? RT_KNOB_SPECIAL : rt_knob("UI_PANE_MAP", "1");
    int unset = -1;
    if (!__atomic_compare_exchange_n(&pane_mode_v, &unset, m, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return unset;
    if (m == 1 && e && *e && strcmp(e, "1"))
        rt_log("patches: MKW_UI_PANE_MAP=%s is not 0, 1, ab, ba, ab2, ab3 or check: 1", e);
    if (m != 1)
        rt_log("patches: UI pane checks by %s (MKW_UI_PANE_MAP)",
               m == 0 ? "the platform" : m == RT_KNOB_SPECIAL ? "both, the platform's answer kept"
               : m == 3 ? "the game's books in the A blocks" : "the game's books in the B blocks");
    return m;
}

static void pane_report(void) {
    int64_t now = (int64_t)plat_now_ns(), last = __atomic_load_n(&pane_report_ns, __ATOMIC_RELAXED);
    if (last && now - last < 10000000000ll) return;
    if (!__atomic_compare_exchange_n(&pane_report_ns, &last, now, 0, __ATOMIC_RELAXED, __ATOMIC_RELAXED) || !last)
        return;
    const char *ab = cfg_get("MKW_AB");
    int ab_on = ab && atof(ab) > 0;   // the lines name the blocks
    for (int b = 0; b < 2; b++) {
        int64_t v[PANE_STATS];
        for (int k = 0; k < PANE_STATS; k++) v[k] = plat_xchg64(&pane_stat[b][k], 0);
        if (!v[PANE_CHECKS]) continue;
        char differ[96] = "";
        if (pane_mode() == RT_KNOB_SPECIAL)
            snprintf(differ, sizeof differ, "; readable to the books only %lld, to the platform only %lld",
                     (long long)v[PANE_BOOKS_ONLY], (long long)v[PANE_PLAT_ONLY]);
        rt_log("patches: UI pane checks%s in %.1f s: %lld, %lld by the game's books, %lld asked the platform (%.2f ms, "
               "max %.0f us)%s",
               ab_on ? (b ? " (B blocks)" : " (A blocks)") : "", (now - last) / 1e9, (long long)v[PANE_CHECKS],
               (long long)v[PANE_BOOKS], (long long)v[PANE_ASKED], v[PANE_ASK_NS] / 1e6, v[PANE_ASK_MAX_NS] / 1e3,
               differ);
    }
}

static int pane_readable(uint64_t a, uint64_t n) {
    if (a + n < a) return 0;   // past 2^64: Linux's plat_mem_readable says 1 to such a range (its loop never runs)
    int mode = pane_mode(), checking = mode == RT_KNOB_SPECIAL;
    int use_books = checking || RT_KNOB_ON(mode);
    if (!checking && !(rt_trace & RT_TRACE_PERF))
        return (use_books && mem_guest_readable(a, n)) || plat_mem_readable(a, n);
    int b = mode == 4 || mode == 5 ? use_books : rt_ab();
    int books = use_books && mem_guest_readable(a, n), plat = 0;
    volatile int64_t *s = pane_stat[b];
    if (checking || !books) {
        uint64_t t0 = plat_now_ns();
        plat = plat_mem_readable(a, n);
        int64_t ns = (int64_t)(plat_now_ns() - t0), max = __atomic_load_n(&s[PANE_ASK_MAX_NS], __ATOMIC_RELAXED);
        plat_inc64(&s[PANE_ASKED]);
        plat_add64(&s[PANE_ASK_NS], ns);
        while (ns > max && !__atomic_compare_exchange_n(&s[PANE_ASK_MAX_NS], &max, ns, 1, __ATOMIC_RELAXED,
                                                        __ATOMIC_RELAXED)) {}
    }
    plat_inc64(&s[PANE_CHECKS]);
    if (books) plat_inc64(&s[PANE_BOOKS]);
    if (checking && books != plat) plat_inc64(&s[books ? PANE_BOOKS_ONLY : PANE_PLAT_ONLY]);
    pane_report();
    return checking ? plat : books || plat;
}

// The pane whose material host_ui_proj sets up: the panes' draws (main+0x16ac070...) pass its global matrix (pane +
// 0x70) and its size (pane + 0x50) as the setup's x5 and x6, which keeps them in x23 and x22; the text setup
// (main+0x169ada0, returning to main+0x169aeb4) holds the pane itself in x21 (uw15-split: the HUD's digits stayed
// where its frames moved). Whether its scaled size
// covers the canvas, 1920x1080 layout units (the projection: 45 degrees at a distance of 1303.68 is 1080 high); *tx:
// its x on the canvas, 0 from its middle. Returns -1 when x22 and x23 are not such a pane.
static int ui_full_screen(const Cpu *c, float *tx) {
    int text = rt_version()->ui_text_lr && c->x[30] == rt_main_addr(rt_version()->ui_text_lr);
    uint64_t mtx = text ? c->x[21] + 0x70 : c->x[23], size = text ? c->x[21] + 0x50 : c->x[22], pane = mtx - 0x70;
    *tx = 0;
    if (size != mtx - 0x20 || (mtx & 3) || mtx < 0x70 || !pane_readable(pane, 0xa0)) return -1;
    const float *g = (const float *)(uintptr_t)mtx, *sz = (const float *)(uintptr_t)size;
    float w = fabsf(g[0] * sz[0]), h = fabsf(g[5] * sz[1]);
    *tx = g[3];
    return w > 1920 * 0.98f && h > 1080 * 0.98f;
}

// Fit a complete 16:9 layout without losing either axis. Narrow windows spend the extra height, not width.
static void aspect_ui_fit(float *m, float scale) {
    if (scale < 1) m[5] *= scale, m[7] *= scale;
    else m[0] /= scale, m[3] /= scale;
}

// 1.8.0's UI renderer embeds DrawInfo at +0x20; its +0x410 points to the current rendering layer,
// whose +0x18 is the render-info object. Its viewport at +0x30 is a min/max rectangle in the console's
// 1280x720 coordinate space (#197, two-player 32:9 measurement): 0,0,640,720 and 640,0,1280,720 for two players,
// 0,0,1280,720 for the shared minimap. The output widens each viewport by aspect_scale. At 32:9 the
// two-player halves are already 16:9, so fitting them by the full screen's factor narrows them twice.
// Only the verified renderer subclass has these trailing fields; ordinary SDK DrawInfos use the full canvas.
static int ui_viewport_rect(uint64_t info, float rect[4]) {
    rect[0] = rect[1] = 0, rect[2] = 1280, rect[3] = 720;
    uint64_t vtable = rt_version()->ui_renderer_vtable;
    if (!vtable || *(const uint64_t *)(uintptr_t)info != rt_main_addr(vtable) ||
        !pane_readable(info + 0x3f0, 8)) return 0;
    uint64_t layer = *(const uint64_t *)(uintptr_t)(info + 0x3f0);
    if (!layer || !pane_readable(layer + 0x18, 8)) return 0;
    uint64_t render = *(const uint64_t *)(uintptr_t)(layer + 0x18);
    if (!render || !pane_readable(render + 0x30, 16)) return 0;
    const float *r = (const float *)(uintptr_t)(render + 0x30);
    float w = r[2] - r[0], h = r[3] - r[1];
    if (!(w > 0 && h > 0) || !isfinite(w) || !isfinite(h) || !isfinite(r[0]) || !isfinite(r[1])) return 0;
    memcpy(rect, r, 16);
    return 1;
}

static float ui_viewport_scale(uint64_t info) {
    float rect[4];
    ui_viewport_rect(info, rect);
    float w = rect[2] - rect[0], h = rect[3] - rect[1];
    return aspect_scale * (w / h) / (16.0f / 9);
}

// All callers of 1.8.0's DrawInfo projection copy (main+0x2f47f0), before the minimap outline,
// CPU-projected icons, text and material setups read it. Keep the source intact: the renderer uses it again.
static void host_ui_set(Cpu *c) {
    float m[16];
    memcpy(m, (const void *)(uintptr_t)c->x[1], sizeof m);
    float scale = 0;
    if (is_16x9(m)) {
        scale = ui_viewport_scale(c->x[0]);
        if (scale > 0) aspect_ui_fit(m, scale);
    }
    if (seqwatch_probe()) {   // MKW_PROBE: each fit in its window, with the viewport it took (#561's split menus)
        float r[4];
        int renderer = ui_viewport_rect(c->x[0], r);
        rt_log("patches: probe uiset frame %llu di %#llx renderer %d rect %g,%g,%g,%g x %g,%g -> %g,%g scale %g "
               "lr main+%#llx", (unsigned long long)frame_step_ticks(), (unsigned long long)c->x[0], renderer, r[0], r[1],
               r[2], r[3], ((const float *)(uintptr_t)c->x[1])[0], ((const float *)(uintptr_t)c->x[1])[5], m[0], m[5],
               scale, (unsigned long long)(c->x[30] - (rt_main_addr(4) - 4)));
    }
    memcpy((void *)(uintptr_t)(c->x[0] + 0x10), m, sizeof m);
}

// CharaSelect_00 and MachineSelect_00 use 100-unit screen-capture masks at the list's
// left/right edges (1.0.0 pane traces: height 1080 / 954.8). Their texture contains the
// already fitted screen, including the footer. Fitting that capture again creates
// rectangular seams. MenuCupSelect_00 also has a 1080-square left backdrop: it must
// cover the added height, not expose its top/bottom rectangle. Pane names and sizes
// come from those layouts, confirmed in live draws. Keep controls and wide modes unchanged.
static int ui_tall_backdrop(const Cpu *c) {
    if (!(aspect_scale > 0 && aspect_scale < 1)) return 0;
    uint64_t mtx = c->x[23];
    if (mtx < 0x70 || (mtx & 3) || c->x[22] != mtx - 0x20 ||
        !pane_readable(mtx - 0x70, 0xe0)) return 0;
    const float *sz = (const float *)(uintptr_t)c->x[22];
    const char *name = (const char *)(uintptr_t)(mtx + 0x40);
    if (fabsf(sz[0] - 1080) < 0.01f && fabsf(sz[1] - 1080) < 0.01f && !memcmp(name, "P_BG_00", 8)) return 1;
    return fabsf(sz[0] - 100) < 0.01f && sz[1] >= 900 && sz[1] <= 1080 &&
        (!memcmp(name, "P_Cap_00", 9) || !memcmp(name, "P_Cap_01", 9));
}

#define UI_LEFT_REST 900.0f

static const char *pane_name(uint64_t pane) { return (const char *)(uintptr_t)(pane + 0xb0); }
static uint64_t pane_parent(uint64_t pane) { return *(const uint64_t *)(uintptr_t)(pane + 0x18); }

// The panes host_pane_matrix leaves for the widened projection (add) and whether a drawn pane is one (query): by
// address and name, so a freed pane's address taken by another pane is not drawn wide. A pane built again and not
// placed (add -1: another menu's of the same name, or the same one in a player's half) is no longer one.
static int ui_mask_mark(uint64_t pane, int add) {
    static struct { uint64_t pane; char name[24]; } set[32];
    static unsigned next;
    for (unsigned i = 0; add < 0 && i < sizeof set / sizeof *set; i++)
        if (set[i].pane == pane) set[i].pane = 0;
    if (add < 0) return 0;
    const char *name = pane_name(pane);
    for (unsigned i = 0; i < 32; i++)
        if (set[i].pane == pane && !strncmp(set[i].name, name, 24)) return 1;
    if (!add) return 0;
    unsigned at = next++ % 32;
    set[at].pane = pane;
    strncpy(set[at].name, name, 24);
    return 1;
}

// The pane calculation context points to DrawInfo's view matrix at +8.
static void ui_context_rect(uint64_t context, float rect[4]) {
    rect[0] = rect[1] = 0, rect[2] = 1280, rect[3] = 720;
    if (context && pane_readable(context + 8, 8)) {
        uint64_t view = *(const uint64_t *)(uintptr_t)(context + 8);
        if (view >= 0x50 && pane_readable(view - 0x50, 8)) ui_viewport_rect(view - 0x50, rect);
    }
}


// Whether a pane is laid out for the whole picture's width, not for a player's part of it
static int ui_whole_view(uint64_t context) {
    float rect[4];
    ui_context_rect(context, rect);
    return rect[0] <= 0 && rect[2] >= 1280;
}

// A left backdrop's global x row and translation (3x4 row-major g, width w; ui_cup_backdrop) for a wider output s: its
// left side to the screen edge while it rests there, then divided by s
static void ui_left_place(float *g, float w, float scale) {
    float hw = g[0] * w / 2, l = g[3] - hw, r = g[3] + hw;
    if (l <= -UI_LEFT_REST) l = -960.0f * scale;
    if (w > 0) g[0] = (r - l) / w;
    g[3] = (l + r) / 2;
    g[0] /= scale, g[1] /= scale, g[2] /= scale, g[3] /= scale;
}

// The race and pause prompts (KeyAssign_00: "Photo Mode", "Settings", the controller guide) on an output that is not
// 16:9. On the console they sit at the display's corners. Their two groups, L_Key_02 under N_LeftKey_00 (bottom left)
// and A_Align_00 under N_Key_00 (bottom right; the only panes of 1.8.0's layouts with those names and parents), get the
// fitted projection like the rest, so they are only moved to their side, by 960 (s - 1) with s the output's aspect over
// 16:9: the same corner, the 16:9 shape. On a taller output the same on y. Their children follow through the matrix.
// Divided by s as well they were narrowed twice, 0.76 of their width at 21:9 and short of the corner (the main menu's
// "Free Roam", the pause's "Photo Mode"; #718).
static int ui_prompt(uint64_t pane, int *ax) {
    uint64_t parent = pane_parent(pane);
    if (!parent) return 0;
    const char *name = pane_name(pane), *up = pane_name(parent);
    if (!strncmp(name, "L_Key_02", 24) && !strncmp(up, "N_LeftKey_00", 24)) return *ax = -1, 1;
    if (!strncmp(name, "A_Align_00", 24) && !strncmp(up, "N_Key_00", 24)) return *ax = 1, 1;
    return 0;
}

static void ui_prompt_place(float *g, int ax, float scale) {
    if (scale > 1) g[3] += (float)ax * 960.0f * (scale - 1);
    else g[7] -= 540.0f * (1 / scale - 1);   // both groups are at the bottom
}

// ---- The HUD and the menus' chrome at the screen edges (MKW_HUD_POSITION=edges, opt-in; 1.0.0 and 1.8.0)
// The 2D is fitted to the middle 16:9 of a wider or taller picture (host_ui_proj). Like CSS position: fixed, the HUD
// and the menus' chrome (header and footer bands, title telops, button prompts) go to their own screen edge or corner,
// and content (lists, grids, 3D previews, dialogs) stays in the middle. MKW places every pane by a translation from the
// canvas centre (all origins C/C), so the layout carries no anchor to follow; these panes get their edge from tables.
// 1. The layout. Each pane is classified by the layout it belongs to first: hud_layouts.h (build/obj/rt/, written by
//    tools/build/build.py with recomp/hud_layouts.py from recomp/hud-layouts-180.tsv and hud-layouts-100.tsv, the
//    layouts' signatures in each version, and the reviewed recomp/hud-classes-180.tsv; 1.0.0's 218 layouts all exist in
//    1.8.0, 36 with fewer panes) gives every layout a class. A pane's layout is found from the root of its run-time
//    tree: the RootPane, the pane without a parent (+0x18). Its signature is the sum of a hash of its size and of each
//    distinct (depth, name) of the panes at depths 1 to 3 below it (a part pane's run-time children are its part layout's top panes),
//    from each pane's intrusive child list (head at +0x20, linked through each child's +0x08). It is computed when
//    nn::ui2d builds the root's own matrix (a new layout always builds it before its children) and cached by root.
// 2. The pane. Only hud and menu layouts move panes, and only those named in hud_anchors for that layout: a hud
//    layout's HUD pieces, a menu layout's chrome. Everything else keeps its place: content, world-placed UI, panes
//    that game code reads for geometry (N_CameraArea_*, Vote_00's overlap panes) and all capture masks (P_Cap_*).
// The offset is added to the pane's global translation right after nn::ui2d builds it (main+0x17f89f0 on 1.8.0):
// the children, the text setup and the capture path all read that matrix, so digits stay with their frames.
// Offsets come only from the room beyond the 16:9 fit, so a 16:9 output is never offset, and
// a split screen (a split camera view in the last 30 frames) moves nothing here: ui_split_hud has its own setting.
// An anchor names the layout, the pane, its parent and its depth below the RootPane (1: the RootPane's child): part
// layouts repeat names (CupBtn_00 has its own N_Btn_00 under N_All_00, inside MenuCupSelect_00's cup buttons; the
// first tall run moved those twice, v180p3b-probe-tall-a), and the depth tells them apart.
//   ax: -1 left, +1 right; ay: +1 top, -1 bottom; 0 keeps that axis.
//   HUD_EDGE: to the edge. An axis moves only while the pane rests in that edge's zone (|x| or |y| >= HUD_ZONE), so a
//     pane an animation carries to the middle (the character select's key guide in its other state) is not pushed.
//   HUD_BAND: a 1920-wide header or footer band: to its edge (same zone rule), and as wide as the picture on a wider
//     one; its own children (a header's title) keep their width and place on the band. The width, not the move, is
//     also given with the HUD in the middle 16:9 (hud_band_fit).
//   HUD_GROUP: a container at the canvas centre that holds only one edge's chrome (the cup select's button band):
//     moved as one group whatever its own position, so it keeps its children's In/Out animations.
//   HUD_WIDEN: as wide as the picture on a wider one, no move, children included (a band inside a moved group, or a
//     container of bands).
//   HUD_MINIMAP: the race minimap, which game code places: to the right edge, at the same share of the height; the
//     racers' and items' map icons (MapIcon_00/01, their own layouts, also placed by code) inside its rect move with it.
//   HUD_SUBMAP: free roam's round minimap (SubMonitor): to its edge as HUD_EDGE, and the map icons inside its rect
//     move with it (outside a race too; hud_map_icon).
// Names, parents, positions and animations: the 1.8.0 layouts (names, numbers and flags only) and MKW_HUD_PROBE logs.
enum { HUD_EDGE, HUD_BAND, HUD_GROUP, HUD_WIDEN, HUD_MINIMAP, HUD_SUBMAP };
#define HUD_ZONE 300.0f
typedef struct { const char *layout, *pane, *parent; int depth, ax, ay, kind; } HudAnchor;
static const HudAnchor hud_anchors[] = {
    // hud: RaceInfo_1 (1 player)
    {"RaceInfo_1", "L_ItemSlot_00", "N_Root", 2, -1, 1, HUD_EDGE},        // item slot: top-left
    {"RaceInfo_1", "N_Pers_00", "N_Root", 2, -1, -1, HUD_EDGE},           // coins, lap (and balloons): bottom-left
    {"RaceInfo_1", "L_Rank_00", "N_Root", 2, 1, -1, HUD_EDGE},            // place: bottom-right
    {"RaceInfo_1", "L_PassingRange_00", "N_Root", 2, 1, -1, HUD_EDGE},    // passing range, by the place
    {"RaceInfo_1", "L_Timer_00", "N_TimeAttack_00", 3, 1, 1, HUD_EDGE},   // time trial timer: top-right
    {"RaceInfo_1", "L_ItemWarning_00", "N_Root", 2, 0, -1, HUD_EDGE},     // incoming item warning: bottom centre
    {"RaceInfo_1", "L_Hit_00", "N_Root", 2, -1, 0, HUD_EDGE},             // hit notice: left
    {"MiniMap_01", "P_Map_00", "N_SunLight_00", 4, 1, 0, HUD_MINIMAP},
    {"MiniMap_01", "P_Map_01", "N_SunLight_00", 4, 1, 0, HUD_MINIMAP},
    // hud: free roam and missions
    {"Mission_00", "L_Timer_00", "N_All_00", 2, 1, 1, HUD_EDGE},          // mission timer: top-right
    {"Mission_00", "L_PlusTime_00", "N_PlusTime_00", 3, 1, 1, HUD_EDGE},  // its added time, under it
    {"Mission_00", "L_CoinCountSet_00", "N_CoinCountSet_00", 3, 1, 1, HUD_EDGE},
    {"Mission_00", "L_Sticker_00", "N_All_00", 2, 0, -1, HUD_EDGE},       // sticker: bottom centre
    {"Mission_00", "L_Lap_00", "N_All_00", 2, -1, -1, HUD_EDGE},          // lap: bottom-left
    {"MissionTitle_00", "P_NameBase_00", "N_All_00", 2, -1, -1, HUD_EDGE},   // mission name band from the left edge
    {"MissionTitle_00", "P_NameBasePattern_00", "N_All_00", 2, -1, -1, HUD_EDGE},
    {"MissionTitle_00", "T_MissionName_00", "N_All_00", 2, -1, -1, HUD_GROUP},   // its text, with the band on both axes
    {"MapInfo_00", "L_PeachMedal_00", "N_InOut_00", 2, -1, -1, HUD_EDGE},    // counters: bottom-left
    {"MapInfo_00", "L_Panel_00", "N_InOut_00", 2, -1, -1, HUD_EDGE},
    {"MapInfo_00", "L_PSwitch_00", "N_InOut_00", 2, -1, -1, HUD_EDGE},
    {"MapInfo_01", "N_Pos_00", "N_InOut_00", 2, -1, -1, HUD_EDGE},
    // hud: Knockout Tour, battle, time limit
    {"PassedNum_00", "N_InOut_00", "N_Pos_00", 3, 1, 1, HUD_EDGE},        // pass count: top-right
    {"PassedNum_00", "N_InOut_01", "N_Pos_01", 3, 0, 1, HUD_EDGE},        // its centred variant: top
    {"TimerBattleMode_00", "N_Pos_00", "N_All_00", 2, 1, 1, HUD_EDGE},    // battle timer and team score: top-right
    {"TimeLimit_00", "N_Layout_00", "N_All_00", 2, 1, 1, HUD_EDGE},
    // hud: spectate and replay
    {"Watching_00", "N_Base_00", "N_FadeInOut_00", 3, 1, -1, HUD_EDGE},
    {"Watching_00", "L_Rank_00", "N_FadeInOut_00", 3, 1, -1, HUD_EDGE},
    {"Watching_00", "L_Lap_00", "N_FadeInOut_00", 3, -1, -1, HUD_EDGE},
    {"Watching_00", "L_Balloon_00", "N_FadeInOut_00", 3, -1, -1, HUD_EDGE},
    {"Watching_00", "L_Coin_00", "N_FadeInOut_00", 3, -1, -1, HUD_EDGE},
    {"Watching_00", "A_UserName_00", "N_FadeInOut_00", 3, 0, -1, HUD_EDGE},
    {"Watching_00", "N_Live_00", "N_InOut_00", 2, -1, 1, HUD_EDGE},
    {"Replay_00", "N_Bar_00", "N_OutUI_00", 3, -1, -1, HUD_EDGE},
    {"Replay_00", "N_LR_00", "N_OutUI_00", 3, -1, -1, HUD_EDGE},
    {"Replay_00", "N_Key_03", "N_OutUI_00", 3, 1, -1, HUD_EDGE},
    {"Replay_00", "N_KeyIcon_00", "N_OutUI_00", 3, 1, -1, HUD_EDGE},
    // hud: photo mode (the frame, the stickers and the cursor stay with the picture), pause, misc
    {"PhotoMode_00", "P_KeyAssignBase_01", "N_GuideOnOff_00", 3, -1, 0, HUD_EDGE},
    {"PhotoMode_00", "N_KeyAssign_00", "N_GuideOnOff_00", 3, -1, 0, HUD_GROUP},
    {"PhotoMode_01", "P_KeyAssignBase_01", "N_GuideOnOff_00", 4, -1, 0, HUD_EDGE},
    {"PhotoMode_01", "N_KeyAssign_00", "N_GuideOnOff_00", 4, -1, 0, HUD_GROUP},
    {"PhotoMode_01", "L_Word_13", "N_ModeSticker_00", 3, 1, -1, HUD_EDGE},
    {"PauseMenu_00", "L_SongForward_00", "N_All_00", 2, 1, 1, HUD_EDGE},
    {"OnlinePauseMenu_00", "L_SongForward_00", "N_Alll_00", 2, 1, 1, HUD_EDGE},
    // free roam's round minimap: bottom-right. Its player icon (MapIcon_00, placed by code) is not its child and did
    // not follow a plain HUD_EDGE move at 21:9 (v180p3b-rc-w21-free): HUD_SUBMAP moves it with the map
    {"SubMonitor", "P_SubMonitorSdw_00", "N_InOut_00", 2, 1, -1, HUD_EDGE},
    {"SubMonitor", "P_SubMonitor_00", "N_InOut_00", 2, 1, -1, HUD_SUBMAP},
    {"Notifications_00", "L_Notification_00", "N_Root", 2, 1, 1, HUD_EDGE},
    {"CostumeChange_1", "N_All_00", "RootPane", 1, 0, -1, HUD_EDGE},
    {"AutomaticDemo_00", "P_Logo_01", "N_All_00", 2, 1, 1, HUD_EDGE},
    {"OnlineLoad_00", "P_Load_00", "N_All_00", 2, 1, -1, HUD_EDGE},
    // menu: mode select. Its dark diagonal stripe peeks in at the bottom-right corner, and the mode's caption sits
    // on it: both to that corner (on a taller output the added rows showed most of the stripe)
    {"MenuGameSelect_01", "P_pict_00", "N_InOut_00", 3, 1, -1, HUD_EDGE},
    {"MenuGameSelect_01", "N_ThumbnailIn_01", "N_InOut_00", 3, 1, -1, HUD_GROUP},
    // menu: cup select. The button band (cups, or 50/100/150cc) to the bottom as one group, its base as wide as the
    // picture; the ticket and the 3D cup's camera areas stay (MenuCupSelect_00_In ends with the band at -455)
    {"MenuCupSelect_00", "N_Btn_00", "N_All_00", 2, 0, -1, HUD_GROUP},
    {"MenuCupSelect_00", "P_Base_00", "N_Btn_00", 3, 0, 0, HUD_WIDEN},
    // menu: Knockout rally select. Its carousel holds capture masks, so it stays; the band is widened in place
    {"MenuSurvivalSelect_00", "N_Title_00", "N_All_00", 2, -1, 1, HUD_EDGE},
    {"MenuSurvivalSelect_00", "A_KeyAssign_00", "N_All_00", 2, 1, 1, HUD_EDGE},
    {"MenuSurvivalSelect_00", "N_Base_01", "N_Btn_00", 3, 0, 0, HUD_WIDEN},
    {"MenuManual_00", "P_Base_00", "N_All_00", 2, 0, -1, HUD_BAND},
    // menu: header and footer bands
    {"NowLoading_04", "P_HeaderSh_00", "N_Frame_00", 4, 0, 1, HUD_BAND},
    {"NowLoading_04", "P_Header_00", "N_Frame_00", 4, 0, 1, HUD_BAND},
    {"NowLoading_04", "P_FooterSh_00", "N_Frame_00", 4, 0, -1, HUD_BAND},
    {"NowLoading_04", "P_Footer_00", "N_Frame_00", 4, 0, -1, HUD_BAND},
    {"NowLoading_04", "P_Logo_00", "N_InOut_00", 3, 1, 1, HUD_EDGE},
    {"NowLoading_01", "P_Logo_00", "N_InOut_00", 3, 1, 1, HUD_EDGE},
    {"NowLoading_00", "L_parts_00", "N_InOUt_00", 3, 1, -1, HUD_GROUP},   // the loading item icon: bottom-right
    {"TireWipe_01", "L_LoadingItemSlot_00", "N_ItemSlotOnOff_00", 2, 1, -1, HUD_GROUP},
    {"CharacterSelectBG_00", "P_Base_00", "N_Screen_00", 2, 0, -1, HUD_BAND},
    {"CharacterSelectBG_00", "P_Base_01", "N_Screen_03", 2, 0, -1, HUD_BAND},
    {"CharaSelect_00", "P_Base_02", "N_Base_00", 3, 0, -1, HUD_BAND},
    {"MachineSelect_00", "P_Base_02", "N_Base_00", 3, 0, -1, HUD_BAND},
    {"FaceSelect_00", "P_Header_00", "N_All_00", 2, 0, 1, HUD_BAND},
    {"FaceSelect_00", "P_Footer_00", "N_All_00", 2, 0, -1, HUD_BAND},
    {"FaceSelect_00", "N_FaceList_00", "N_All_00", 2, -1, -1, HUD_EDGE},
    {"CharaChangeOk_00", "P_Base_00", "N_All_00", 2, 0, -1, HUD_BAND},
    {"CharaChangeOk_00", "L_parts_00", "N_All_00", 2, 1, -1, HUD_EDGE},
    {"CharaChangeOk_00", "T_Change_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"TelopFooter_00", "N_VRS_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"TelopFooter_00", "P_Base_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"TelopFooter_00", "P_Base_01", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"TelopFooter_00", "T_Message_01", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"TelopFooter_01", "P_Base_00", "N_State_00", 4, 0, -1, HUD_EDGE},
    {"TelopFooter_01", "P_Base_01", "N_State_00", 4, 0, -1, HUD_EDGE},
    {"TelopFooter_01", "N_Message_00", "N_State_00", 4, 0, -1, HUD_EDGE},
    {"TelopFooter_01", "P_Base_02", "N_State_01", 4, 0, -1, HUD_BAND},
    {"TelopFooter_01", "P_Base_03", "N_State_01", 4, 0, -1, HUD_BAND},
    {"TelopFooter_01", "N_Message_01", "N_State_01", 4, 0, -1, HUD_EDGE},
    {"TelopFooter_01", "N_ProgressBar_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    // menu: title screen and logos
    {"TitleLauncher_00", "N_Logo_00", "N_All_00", 2, -1, -1, HUD_EDGE},
    {"TitleLauncher_00", "N_Load_00", "N_All_00", 2, 1, -1, HUD_EDGE},
    {"TitleLogo_00", "T_VerNum_00", "N_Logo_00", 2, 1, -1, HUD_EDGE},
    {"TitleLogo_00", "T_Copyright_00", "N_Logo_00", 2, 1, -1, HUD_EDGE},
    // menu: button prompts (BtnIconFooter_00 in alignment panes; anchor the alignment pane)
    {"CharaSelect_00", "A_alignment_00", "N_Ready_01", 4, 1, -1, HUD_EDGE},
    {"MachineSelect_00", "A_alignment_00", "N_Ready_00", 4, 1, -1, HUD_EDGE},
    {"FaceSelect_00", "A_alignment_00", "N_All_00", 2, 1, -1, HUD_EDGE},
    {"Skip", "A_alignment_00", "N_Alll_00", 3, 1, -1, HUD_EDGE},
    // KeyAssign_00, the race and pause prompts: the game itself places them at the display's corners; ui_prompt keeps
    // their shape there, with or without these anchors (a HUD_EDGE anchor would move them a second time)
    {"MapKey_00", "A_alignment_00", "N_All_00", 2, 1, 1, HUD_EDGE},
    {"BattleCourseSelect_01", "A_alignment_00", "N_Key_00", 3, 1, 1, HUD_EDGE},
    {"StickerSelect_00", "A_alignment_01", "N_State_02", 3, 1, -1, HUD_EDGE},
    {"Observatory_00", "A_alignment_00", "N_keyAssign_00", 3, 0, -1, HUD_EDGE},
    {"Retry_00", "N_Retry_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"RuleSelect_00", "N_OK_00", "N_All_00", 2, 0, -1, HUD_EDGE},
    {"ChatSelect_00", "N_KeyAsign_00", "N_All_00", 2, -1, -1, HUD_EDGE},
    {"Vote_00", "A_KeyAssign_00", "N_Key_00", 3, 1, 1, HUD_EDGE},
};

// The canvas offset of an anchor for the output's aspect s (over 16:9) and the pane's own global position (x, y):
// x by 960 (s - 1) on a wider output, y by 540 (1/s - 1) on a taller one, each only inside its edge's zone (a group
// always); the minimap's y by its share of the added height.
static void hud_offset(const HudAnchor *a, float scale, float x, float y, float *dx, float *dy) {
    *dx = *dy = 0;
    if (!(scale > 0)) return;
    int any = a->kind == HUD_GROUP || a->kind == HUD_MINIMAP;
    if (scale > 1 && a->ax && (any || a->ax * x >= HUD_ZONE)) *dx = (float)a->ax * 960.0f * (scale - 1);
    if (scale < 1) {
        if (a->kind == HUD_MINIMAP) *dy = y * (1 / scale - 1);
        else if (a->ay && (any || a->ay * y >= HUD_ZONE)) *dy = (float)a->ay * 540.0f * (1 / scale - 1);
    }
}


// FNV-1a 64 of a depth byte and a pane name (at most 24 bytes), as recomp/hud_layouts.py computes it
static uint64_t hud_fnv(int depth, const char *name) {
    uint64_t h = (1469598103934665603ull ^ (uint8_t)depth) * 1099511628211ull;
    for (int i = 0; i < 24 && name[i]; i++) h = (h ^ (uint8_t)name[i]) * 1099511628211ull;
    return h;
}

// The hashes of the run-time children at depths 1..3 (the intrusive list: head at +0x20, nodes at each child's +0x08,
// ending back at the head), at most HUD_SIG_MAX of them (a longer or broken list gives no signature)
#define HUD_SIG_MAX 1024
static void hud_sig_walk(uint64_t pane, int depth, uint64_t *h, int *n) {
    uint64_t head = pane + 0x20, node = *(const uint64_t *)(uintptr_t)head;
    while (node && node != head && *n <= HUD_SIG_MAX) {
        uint64_t child = node - 8;
        if (*n < HUD_SIG_MAX) h[*n] = hud_fnv(depth, pane_name(child));
        ++*n;
        if (depth < 3) hud_sig_walk(child, depth + 1, h, n);
        node = *(const uint64_t *)(uintptr_t)node;
    }
}

static int hud_u64_cmp(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

// The size's hash plus each distinct (depth, name) hash once: panes the game clones at run time (a second
// L_ItemWarning_00 in RaceInfo_1, v180p3b-probe5-tall) leave the signature as recomp/hud_layouts.py computes it
static uint64_t hud_layout_sig(uint64_t root) {
    const float *size = (const float *)(uintptr_t)(root + 0x50);
    char wh[32];
    snprintf(wh, sizeof wh, "%dx%d", (int)size[0], (int)size[1]);
    uint64_t h[HUD_SIG_MAX], sum = hud_fnv(0, wh);
    int n = 0;
    hud_sig_walk(root, 1, h, &n);
    if (n > HUD_SIG_MAX) return 0;
    qsort(h, (size_t)n, sizeof *h, hud_u64_cmp);
    for (int i = 0; i < n; i++)
        if (!i || h[i] != h[i - 1]) sum += h[i];
    return sum;
}

static int hud_layout_find(uint64_t sig) {
    for (int i = 0; i < (int)(sizeof hud_layouts / sizeof *hud_layouts); i++)
        if (hud_layouts[i].sig == sig) return i;
    return -1;
}

// The name of the layout with this root pane, read from its tree now; NULL when it is none of the table (hide_hud.c)
const char *ui_layout_name(uint64_t root) {
    uint64_t sig = hud_layout_sig(root);
    int layout = sig ? hud_layout_find(sig) : -1;
    return layout < 0 ? NULL : hud_layouts[layout].name;
}

// Roots seen, with their layout (-1: unknown, nothing moves; HUD_STALE: built again since it was read)
#define HUD_ROOTS 64
#define HUD_STALE (-2)
static struct { uint64_t root; int layout; } hud_roots[HUD_ROOTS];
static unsigned hud_roots_next;
static int hud_probe_mode(void) {
    static int mode = -1;
    if (mode < 0) mode = cfg_get("MKW_HUD_PROBE") ? atoi(cfg_get("MKW_HUD_PROBE")) : 0;
    return mode;
}

// MKW_HUD_PROBE=5: an unknown layout's whole signature input (depth and name of each pane at depths 1 to 3)
static void hud_probe_names(uint64_t pane, int depth, int *budget) {
    uint64_t head = pane + 0x20, node = *(const uint64_t *)(uintptr_t)head;
    while (node && node != head && --*budget > 0) {
        uint64_t child = node - 8;
        rt_log("hud:   name %d %.24s < %.24s", depth, pane_name(child), pane_name(pane));
        if (depth < 3) hud_probe_names(child, depth + 1, budget);
        node = *(const uint64_t *)(uintptr_t)node;
    }
}

static void hud_probe_layout(uint64_t root, uint64_t sig, int layout) {
    static uint64_t seen[256];
    static int n;
    if (hud_probe_mode() < 4) return;
    for (int i = 0; i < n; i++)
        if (seen[i] == sig) return;
    if (n < 256) seen[n++] = sig;
    rt_log("hud: layout %s (%s) sig %016llx root %#llx frame %llu", layout >= 0 ? hud_layouts[layout].name : "?",
           layout >= 0 ? hud_class_names[hud_layouts[layout].cls] : "unknown", (unsigned long long)sig,
           (unsigned long long)root, (unsigned long long)frame_step_ticks());
    if (layout < 0) {   // its top panes, to name it from the inventory
        uint64_t head = root + 0x20, node = *(const uint64_t *)(uintptr_t)head;
        for (int k = 0; node && node != head && k < 12; k++, node = *(const uint64_t *)(uintptr_t)node) {
            uint64_t child = node - 8, h2 = child + 0x20, n2 = *(const uint64_t *)(uintptr_t)h2;
            char kids[160] = "";
            for (int j = 0; n2 && n2 != h2 && j < 6; j++, n2 = *(const uint64_t *)(uintptr_t)n2)
                snprintf(kids + strlen(kids), sizeof kids - strlen(kids), " %.24s", pane_name(n2 - 8));
            rt_log("hud:   top %.24s:%s", pane_name(child), kids);
        }
        int budget = 600;
        if (hud_probe_mode() == 5) hud_probe_names(root, 1, &budget);
    }
}

// The layout of a root: computed when the root's own matrix is built (fresh), else from the cache
static int hud_layout_of_root(uint64_t root, int fresh) {
    unsigned at = HUD_ROOTS;
    for (unsigned i = 0; i < HUD_ROOTS; i++)
        if (hud_roots[i].root == root) {
            if (!fresh && hud_roots[i].layout != HUD_STALE) return hud_roots[i].layout;
            at = i;
            break;
        }
    uint64_t sig = hud_layout_sig(root);
    int layout = sig ? hud_layout_find(sig) : -1;
    hud_probe_layout(root, sig, layout);
    if (at == HUD_ROOTS) at = hud_roots_next++ % HUD_ROOTS;
    hud_roots[at].layout = layout, hud_roots[at].root = root;
    return layout;
}

// A root's matrix is built (its menu opens, or moves): the next question about its layout reads its tree again. The
// game builds a menu at the addresses of a closed one, and only the screen-edge HUD asks for every root as it is built.
static void hud_root_stale(uint64_t root) {
    for (unsigned i = 0; i < HUD_ROOTS; i++)
        if (hud_roots[i].root == root) hud_roots[i].layout = HUD_STALE;
}

// The layout of a pane's run-time tree, and the pane's depth below its RootPane
static int hud_layout_of(uint64_t pane, int *depth) {
    uint64_t root = pane, parent;
    int d = 0;
    while (d < 32 && (parent = pane_parent(root))) root = parent, d++;
    *depth = d;
    return pane_parent(root) ? -1 : hud_layout_of_root(root, root == pane);
}

// Whether the pane is depth levels below the RootPane of that layout. Its signature is read each time, not from the
// cache: a layout made later at a freed one's address must not pass for it. Callers check the pane's name first.
static int ui_in_layout(uint64_t pane, int depth, const char *layout) {
    for (; depth > 0 && pane; depth--) pane = pane_parent(pane);
    if (!pane || pane_parent(pane)) return 0;
    uint64_t sig = hud_layout_sig(pane);
    int at = sig ? hud_layout_find(sig) : -1;
    return at >= 0 && !strcmp(hud_layouts[at].name, layout);
}

// The bands of a cup's end (#1093), 1920 units wide in their layouts: at 21:9 they stopped at the middle 16:9 of a
// scene that fills the picture. ParadeTelop_00, over the parade: a dark band at the top and one at the bottom, each
// with a chequered end piece at one side. TrophyGetBg_00, the final standings: the paint stroke at the bottom, whose
// texture is cut at its ends, a little past the canvas (the one at the top ends inside its texture, so it stays). After
// a Knockout Tour the same layout shows two bands of flames instead, both cut: the top one at 1023, the other at 1001.
// TeamResultText_00, a team race's result: the band of its title, with a chequered end piece at each side.
// UI_END_WIDE is drawn as wide as the picture, UI_END_LEFT and UI_END_RIGHT keep their shape and go to their side.
// UI_END_GONE is not drawn: ReplayList_00 (1.9.0) lays two strips of its background over the sides of the canvas, to fade
// the next cards out where the console's picture ends; in a wider one they cut those cards in two (#1418).
enum { UI_END_NONE, UI_END_WIDE, UI_END_LEFT, UI_END_RIGHT, UI_END_GONE };
static int ui_end_band(uint64_t pane) {
    static const struct { const char *layout, *parent, *pane; int depth, how; } kBands[] = {
        {"ParadeTelop_00", "N_band_00", "N_VRS_00", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_00", "P_pict_00", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_00", "P_Graphic_00", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_00", "P_Belt_01", 3, UI_END_LEFT},
        {"ParadeTelop_00", "N_band_01", "N_VRS_01", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_01", "P_pict_05", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_01", "P_Graphic_01", 3, UI_END_WIDE},
        {"ParadeTelop_00", "N_band_01", "P_Belt_03", 3, UI_END_RIGHT},
        {"TrophyGetBg_00", "N_null_01", "P_BandSdw_01", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_01", "P_Band_01", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_01", "P_Band_03", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_02", "P_BandSdw_02", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_02", "P_Band_04", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_02", "P_Band_05", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_03", "P_BandSdw_04", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_03", "P_Band_08", 4, UI_END_WIDE},
        {"TrophyGetBg_00", "N_null_03", "P_Band_09", 4, UI_END_WIDE},
        {"TeamResultText_00", "N_Winner_00", "P_Sdw_00", 5, UI_END_WIDE},
        {"TeamResultText_00", "N_Winner_00", "P_Base_01", 5, UI_END_WIDE},
        {"TeamResultText_00", "N_Winner_00", "P_pict_01", 5, UI_END_WIDE},
        {"TeamResultText_00", "N_Winner_00", "P_Belt_00", 5, UI_END_RIGHT},
        {"TeamResultText_00", "N_Winner_00", "P_Belt_01", 5, UI_END_LEFT},
        {"ReplayList_00", "N_All_00", "P_Cap_00", 2, UI_END_GONE},
        {"ReplayList_00", "N_All_00", "P_Cap_01", 2, UI_END_GONE},
    };
    uint64_t parent = pane_parent(pane);
    if (!parent) return UI_END_NONE;
    for (size_t i = 0; i < sizeof kBands / sizeof *kBands; i++)
        if (!strncmp(pane_name(parent), kBands[i].parent, 24) && !strncmp(pane_name(pane), kBands[i].pane, 24))
            return ui_in_layout(pane, kBands[i].depth, kBands[i].layout) ? kBands[i].how : UI_END_NONE;
    return UI_END_NONE;
}

static void ui_end_place(int how, float *g, float scale) {
    if (how == UI_END_GONE) g[0] = g[1] = g[2] = 0;   // no width
    else if (how == UI_END_WIDE) g[0] *= scale, g[1] *= scale, g[2] *= scale, g[3] *= scale;
    else g[3] += (how == UI_END_LEFT ? -960.0f : 960.0f) * (scale - 1);
}

// The tyre tracks that run behind the OK button before a race (DialogOk_00, #1093): P_TireL* and P_TireR*, 850 wide at
// 610 to each side, ended at 1035 from the middle, over a picture that at 21:9 goes on to 1260. The side away from the
// button goes out with the picture's. They hold words ("MARIO KART"), so they are not stretched: their texture repeats
// (wrap S), and as much more of it is shown as they are longer. That is in the picture itself, the u of its corners
// (nn::ui2d::Picture: how many sets and room for how many, a byte each, at +0xf0; the sets at +0xf8, 8 floats each:
// left top, right top, left bottom, right bottom), where it stays from one frame to the next.
// What was written is kept by address: corners are taken only if they are the whole texture, as the layout has them, or
// what this wrote there. The offsets are 1.8.0's; anything else found at them is not touched.
static struct { uint64_t at; float u; } ui_ok_wrote[24];   // the layout has 12
static unsigned ui_ok_count;

static int ui_ok_corners(uint64_t at, int in, int out) {
    const float *uv = (const float *)(uintptr_t)at;
    if (uv[1] != 0 || uv[3] != 0 || uv[5] != 1 || uv[7] != 1) return 0;
    if ((uv[in] != 0 && uv[in] != 1) || uv[in + 4] != uv[in] || uv[out + 4] != uv[out]) return 0;
    if (uv[out] == 1 - uv[in]) return 1;
    for (size_t i = 0; i < sizeof ui_ok_wrote / sizeof *ui_ok_wrote; i++)
        if (ui_ok_wrote[i].at == at) return ui_ok_wrote[i].u == uv[out];
    return 0;
}

static void ui_ok_keep(uint64_t at, float u) {
    size_t n = sizeof ui_ok_wrote / sizeof *ui_ok_wrote, i = 0;
    while (i < n && ui_ok_wrote[i].at != at) i++;
    if (i == n) i = ui_ok_count++ % n;
    ui_ok_wrote[i].at = at, ui_ok_wrote[i].u = u;
}

// Returns whether the pane is one of them
static int ui_ok_track(uint64_t pane, float *g, uint64_t context) {
    const char *name = pane_name(pane);
    if (strncmp(name, "P_Tire", 6) || (name[6] != 'L' && name[6] != 'R')) return 0;
    uint64_t parent = pane_parent(pane);
    if (!parent) return 0;
    const char *up = pane_name(parent);
    int depth = !strncmp(up, "N_Tire_00", 24) ? 4 : !strncmp(up, "N_RDecide_0", 11) ? 5 : 0;   // at rest, once pressed
    if (!depth || !ui_in_layout(pane, depth, "DialogOk_00") || !ui_whole_view(context)) return 0;
    float w = ((const float *)(uintptr_t)(pane + 0x50))[0];
    if (!(w > 0) || !pane_readable(pane + 0xf0, 16) || *(const uint16_t *)(uintptr_t)(pane + 0xf0) != 0x0101) return 0;
    uint64_t at = *(const uint64_t *)(uintptr_t)(pane + 0xf8);
    int out = name[6] == 'R' ? 2 : 0, in = 2 - out;
    if (!at || (at & 3) || !pane_readable(at, 32) || !ui_ok_corners(at, in, out)) return 0;
    float *uv = (float *)(uintptr_t)at, k = aspect_scale > 1 ? 1 + 960 * (aspect_scale - 1) / w : 1;
    float u = uv[in] == 0 ? k : 1 - k;
    if (u != uv[out]) ui_ok_keep(at, u), uv[out] = uv[out + 4] = u;
    g[3] += (out ? 0.5f : -0.5f) * g[0] * w * (k - 1);
    g[0] *= k, g[1] *= k, g[2] *= k;
    return 1;
}

// The anchors' layouts, resolved once, as the first row of their name: a layout can have a row per game version (its
// 1.0.0 signature after its 1.8.0 one), and hud_canon maps every row to the first of its name
#define HUD_NLAYOUTS (sizeof hud_layouts / sizeof *hud_layouts)
static int hud_anchor_layout[sizeof hud_anchors / sizeof *hud_anchors];
static int hud_canon[HUD_NLAYOUTS];

static void hud_resolve(void) {
    for (int k = 0; k < (int)HUD_NLAYOUTS; k++) {
        hud_canon[k] = k;
        for (int j = 0; j < k; j++)
            if (!strcmp(hud_layouts[j].name, hud_layouts[k].name)) { hud_canon[k] = j; break; }
    }
    for (size_t i = 0; i < sizeof hud_anchors / sizeof *hud_anchors; i++) {
        hud_anchor_layout[i] = -1;
        for (int k = 0; k < (int)HUD_NLAYOUTS && hud_anchor_layout[i] < 0; k++)
            if (!strcmp(hud_layouts[k].name, hud_anchors[i].layout)) hud_anchor_layout[i] = k;
    }
}

static const HudAnchor *hud_anchor_of(uint64_t pane, int layout, int depth) {
    if (layout < 0 || (hud_layouts[layout].cls != HUD_CLASS_HUD && hud_layouts[layout].cls != HUD_CLASS_MENU))
        return NULL;
    const char *name = pane_name(pane);
    uint64_t parent = pane_parent(pane);
    if (!parent) return NULL;
    for (size_t i = 0; i < sizeof hud_anchors / sizeof *hud_anchors; i++)
        if (hud_anchor_layout[i] == hud_canon[layout] && hud_anchors[i].depth == depth &&
            !strncmp(name, hud_anchors[i].pane, 24) &&
            !strncmp(pane_name(parent), hud_anchors[i].parent, 24))
            return &hud_anchors[i];
    return NULL;
}

// Bands widened (HUD_BAND), by pane and name: their children are drawn at their own width and place on the band
#define HUD_BANDS 16
static struct { uint64_t pane, name; } hud_bands[HUD_BANDS];
static unsigned hud_bands_next;

static void hud_band_add(uint64_t pane) {
    uint64_t name = hud_fnv(0, pane_name(pane));
    for (unsigned i = 0; i < HUD_BANDS; i++)
        if (hud_bands[i].pane == pane && hud_bands[i].name == name) return;
    unsigned at = hud_bands_next++ % HUD_BANDS;
    hud_bands[at].pane = pane, hud_bands[at].name = name;
}

static int hud_band_child(uint64_t pane) {
    uint64_t parent = pane_parent(pane);
    if (!parent) return 0;
    for (unsigned i = 0; i < HUD_BANDS; i++)
        if (hud_bands[i].pane == parent && hud_bands[i].name == hud_fnv(0, pane_name(parent))) return 1;
    return 0;
}

// Whether the pane has the name and the parent of a band, before its layout is asked for (only the screen-edge HUD
// asks for every pane's)
static int hud_band_name(uint64_t pane) {
    const char *name = pane_name(pane);
    if (name[1] != '_' || !strchr("BHF", name[2])) return 0;   // P_Base, N_Base, P_Header, P_Footer
    uint64_t parent = pane_parent(pane);
    for (size_t i = 0; parent && i < sizeof hud_anchors / sizeof *hud_anchors; i++)
        if ((hud_anchors[i].kind == HUD_BAND || hud_anchors[i].kind == HUD_WIDEN) &&
            !strncmp(name, hud_anchors[i].pane, 24) && !strncmp(pane_name(parent), hud_anchors[i].parent, 24))
            return 1;
    return 0;
}

// The minimap as last built: its rect before the move and the move, for the map icons drawn over it.
// sub: the rect is SubMonitor's (HUD_SUBMAP), and root its layout's RootPane.
static struct { float x0, y0, x1, y1, dx, dy; int valid, sub; uint64_t root; } hud_map;

// A racer's map icon: the root content pane (N_All_00, under its layout's RootPane) of a MapIcon_* instance, in a race
// or the standings after its finish (race_scene_course: at the finish the race ends for race_scene_on while the map
// stays, and the icons fell back to the 16:9 map, #1093), inside the minimap's rect (with a margin for the icon) before
// the move. Its children (N_All_01 ...) follow it. An item's icon (MapIcon_01: the incoming blue shell) has N_Root_00
// there, with N_All_00 below it (#1093).
// (A first version took N_All_01 and required a RootPane with no parent; the icons are parts of another layout, so it
// never matched, and at 21:9 and 32:9 they stayed behind the moved map: v180p3-candidate-w21/w32.)
static int hud_in_map(const float *g) {
    return g[3] >= hud_map.x0 - 48 && g[3] <= hud_map.x1 + 48 && g[7] >= hud_map.y0 - 48 && g[7] <= hud_map.y1 + 48;
}

// Whether free roam's round map is shown. With the world map open the game hides its RootPane (the flags at +0x58, bit 0
// as in hide_hud.c; 21:9, 1.8.0) but builds none of its panes again, so its rect stays: the world map's own icons (also
// MapIcon layouts) that a zoom took through it were moved off their places (#1093).
static int hud_submap_shown(void) {
    uint64_t root = hud_map.root;
    return pane_readable(root, 0xe0) && (*(const uint8_t *)(uintptr_t)(root + 0x58) & 1);
}

// Free roam's player icon on SubMonitor is a MapIcon layout of its own (its RootPane has no parent) whose N_All_00
// stays at 0,0; a pane below it carries the icon to the map (N_BigSmall_00 < N_All_01 < N_All_00 at 750,-450 while
// the map rests at 750,-330: v180p3c-probe1-w32-free, v180p3c-probe2-w21-free). With the round map, a pane of a
// MapIcon layout (or of an unidentified one) that is in the rect moves, unless its parent moved.
static int hud_map_icon(uint64_t pane, const float *g, int layout) {
    if (!hud_map.valid) return 0;
    uint64_t parent = pane_parent(pane);
    // (nn::ui2d rebuilds a matrix only when its pane changed, so the map's last build is not a sign of a live map; the
    // round map's rect stays in force until the race minimap replaces it, and only MapIcon panes use it)
    if (hud_map.sub) {
        // The icon's N_All_01 is not built through the hooked call sites (it was never seen here; its child
        // N_BigSmall_00 was, at the map: v180p3c-probe2c-w21-free), so the panes moved here are remembered: a pane
        // in the rect moves unless its parent did (its global already holds the move).
        static uint64_t moved[64];
        static unsigned next;
        if (!parent || !hud_in_map(g) || (layout >= 0 && strncmp(hud_layouts[layout].name, "MapIcon", 7))) return 0;
        if (!hud_submap_shown()) return 0;
        int move = 1;
        for (int i = 0; i < 64; i++)
            if (moved[i] == parent) move = 0;
        if (move) {
            int known = 0;
            for (int i = 0; i < 64; i++)
                if (moved[i] == pane) known = 1;
            if (!known) moved[next++ % 64] = pane;
        }
        static int n;
        if (hud_probe_mode() == 2 && n++ < 60)
            rt_log("hud: round-map icon? %.24s < %.24s at %.1f,%.1f (layout %s): %d", pane_name(pane),
                   pane_name(parent), g[3], g[7], layout >= 0 ? hud_layouts[layout].name : "?", move);
        return move;
    }
    if (strncmp(pane_name(pane), "N_All_00", 24) && strncmp(pane_name(pane), "N_Root_00", 24)) return 0;
    if (!parent || strncmp(pane_name(parent), "RootPane", 24)) return 0;
    int in = hud_in_map(g);
    static int n;
    if (hud_probe_mode() == 2 && n < 60) {
        n++;
        uint64_t grand = pane_parent(parent);
        rt_log("hud: icon? at %.1f,%.1f in map %.1f..%.1f,%.1f..%.1f: %d, race %d, root's parent %.24s", g[3], g[7],
               hud_map.x0, hud_map.x1, hud_map.y0, hud_map.y1, in, race_scene_course(), grand ? pane_name(grand) : "-");
    }
    return in && race_scene_course();
}

// MKW_HUD_PROBE=1: each distinct pane/parent/grandparent with its global position, once (finding anchors in a run)
static void hud_probe(uint64_t pane, const float *g) {
    static int n;
    if (hud_probe_mode() != 1 || n >= 2000) return;
    static uint64_t seen[2048];
    uint64_t parent = pane_parent(pane);
    uint64_t grand = parent ? pane_parent(parent) : 0;
    uint64_t h = hud_fnv(0, pane_name(pane)) + (parent ? hud_fnv(1, pane_name(parent)) : 0);
    for (int i = 0; i < n; i++)
        if (seen[i] == h) return;
    seen[n++] = h;
    const float *size = (const float *)(uintptr_t)(pane + 0x50);
    rt_log("hud: probe %.24s < %.24s < %.24s at %.1f,%.1f size %.1fx%.1f scale %.3f,%.3f frame %llu", pane_name(pane),
           parent ? pane_name(parent) : "-", grand ? pane_name(grand) : "-", g[3], g[7], size[0], size[1], g[0], g[5],
           (unsigned long long)frame_step_ticks());
}

// MKW_HUD_PROBE=4: each anchor's first move (layout, pane, its rest position and offset)
static void hud_probe_dock(const HudAnchor *a, const float *g, float dx, float dy) {
    static unsigned char seen[sizeof hud_anchors / sizeof *hud_anchors];
    size_t i = (size_t)(a - hud_anchors);
    if (hud_probe_mode() < 4 || seen[i]) return;
    seen[i] = 1;
    rt_log("hud: dock %s %s < %s at %.1f,%.1f by %.1f,%.1f", a->layout, a->pane, a->parent, g[3], g[7], dx, dy);
}


static int hud_edges(void) {
    static int on = -1;
    if (on < 0) on = !strcmp(cfg_value("MKW_HUD_POSITION"), "edges");
    return on;
}

// A menu's header or footer band as wide as a wider picture, with its children kept at their width and place, wherever
// the HUD is: left in the middle 16:9 it ended in a hard cut at both sides (the one-player character and kart select).
static int hud_band_fit(uint64_t pane, float *g, const HudAnchor *a) {
    if (!(aspect_scale > 1)) return 0;
    if (a && (a->kind == HUD_BAND || a->kind == HUD_WIDEN)) {
        g[0] *= aspect_scale, g[1] *= aspect_scale, g[2] *= aspect_scale;
        if (a->kind == HUD_BAND) hud_band_add(pane);
        return 1;
    }
    if (a || !hud_band_child(pane)) return 0;
    // undo the band's stretch (the child's x row was scaled by aspect_scale about the band)
    const float *b = (const float *)(uintptr_t)(pane_parent(pane) + 0x70);
    g[0] /= aspect_scale, g[1] /= aspect_scale, g[2] /= aspect_scale;
    g[3] = b[3] + (g[3] - b[3]) / aspect_scale;
    return 1;
}

// While a full-screen movie is drawn (host_ui_proj), its skip prompt keeps its place on the movie: a wider output shows
// the movie's 16:9 between black bars, and at the screen's edge the prompt was under one (#1093). The same prompt over
// a scene that fills the output still goes to the corner.
static volatile uint64_t movie_drawn_at;   // 1 + the tick the movie's pane was last drawn; 0 none yet
static int hud_on_movie(int layout) {
    uint64_t at = movie_drawn_at;
    return aspect_scale > 1 && at && frame_step_ticks() + 1 - at < 30 && layout >= 0 &&
           !strcmp(hud_layouts[layout].name, "Skip");
}

// A pane of a hud or menu layout moved to its edge, a widened band's child kept at its width, or a map icon moved with
// its map (g: its global matrix, 3x4 row-major; layout and depth: hud_layout_of)
static void hud_dock(uint64_t pane, float *g, int layout, int depth) {
    if (hud_on_movie(layout)) return;
    const HudAnchor *a = hud_anchor_of(pane, layout, depth);
    float dx = 0, dy = 0;
    if (a) {
        hud_offset(a, aspect_scale, g[3], g[7], &dx, &dy);
        if (a->kind == HUD_MINIMAP || a->kind == HUD_SUBMAP) {
            // the extent through the whole 2x2: the map's own matrix need not be a plain scale (a first version read
            // only g[0]/g[5] and got an empty rect at run time)
            const float *size = (const float *)(uintptr_t)(pane + 0x50);
            float hw = (fabsf(g[0]) * size[0] + fabsf(g[1]) * size[1]) / 2;
            float hh = (fabsf(g[4]) * size[0] + fabsf(g[5]) * size[1]) / 2;
            hud_map.x0 = g[3] - hw, hud_map.x1 = g[3] + hw, hud_map.y0 = g[7] - hh, hud_map.y1 = g[7] + hh;
            hud_map.dx = dx, hud_map.dy = dy, hud_map.valid = 1;
            hud_map.sub = a->kind == HUD_SUBMAP;
            uint64_t root = pane;
            for (int i = 0; i < depth; i++) root = pane_parent(root);
            hud_map.root = root;
        }
        hud_band_fit(pane, g, a);
        hud_probe_dock(a, g, dx, dy);
    } else if (hud_band_fit(pane, g, NULL)) {
        return;
    } else if (hud_map_icon(pane, g, layout)) {
        dx = hud_map.dx, dy = hud_map.dy;
    }
    g[3] += dx, g[7] += dy;
}

// The players' footer bands: P_Base_2P1_00 and 2P2 with two players, P_Base_4P1_00 to 4P4 with three and four.
static int ui_split_footer(const char *name) {
    return (!strncmp(name, "P_Base_2P", 9) && (name[9] == '1' || name[9] == '2') && !strcmp(name + 10, "_00")) ||
           (!strncmp(name, "P_Base_4P", 9) && name[9] >= '1' && name[9] <= '4' && !strcmp(name + 10, "_00"));
}

// The footer bands belong to the shared background; on a wider output each is widened about the shared origin, to fill
// its player's half or quarter (the quarters' ended at the 16:9 picture's sides, #1093). On a taller one they fill it
// as they are. Sort prompts belong to the player layout and need only the added margin of its viewport.
static void ui_split_menu_place(uint64_t pane, float *g, int layout, int depth, uint64_t context) {
    if (layout < 0) return;
    const char *name = pane_name(pane), *screen = hud_layouts[layout].name;
    if (!strcmp(screen, "CharacterSelectBG_00") && ui_split_footer(name) && pane_parent(pane) &&
        !strcmp(pane_name(pane_parent(pane)), "N_Screen_00")) {
        for (int i = 0; aspect_scale > 1 && i < 4; i++) g[i] *= aspect_scale;
    } else if (!strcmp(screen, "SplitLine_00")) {
        // The lines between the views, as long as the 16:9 picture: the one across (1920) goes on to the sides of a
        // wider output, the one down (1080, turned) to the top and bottom of a taller one.
        int across = !strcmp(name, "P_Line_01") && aspect_scale > 1, down = !strcmp(name, "P_Line_00") && aspect_scale < 1;
        for (int i = 0; across && i < 3; i++) g[i] *= aspect_scale;
        for (int i = 4; down && i < 7; i++) g[i] /= aspect_scale;
    } else if ((!strcmp(screen, "CharaSelect_00") || !strcmp(screen, "MachineSelect_00")) &&
               !strcmp(name, "A_alignment_00") && hud_anchor_of(pane, layout, depth)) {
        float rect[4];
        ui_context_rect(context, rect);
        // A player's canvas is their view's share of the 1920x1080 one, so a half's and a quarter's right side is 480
        // from its middle at 16:9; a wider output adds to the width alone (630 at 21:9). The prompt was sent to 918, and
        // 283 further down, out of the view, except in a half at 32:9 (#561).
        if (aspect_scale > 1) g[3] += 960 * (rect[2] - rect[0]) / 1280 * (aspect_scale - 1);
    }
}

// Each player's race HUD at the sides of their own view (MKW_HUD_SPLIT_EDGES, off by default, #1093): a wider output adds
// to both sides of a half (RaceInfo_2) or a quarter (RaceInfo_4, for three and four players). The item, the place, the
// coins with the laps and the hit notice go to the side they rest on: not one of a table, as player 2's item is at the
// right where player 1's is at the left. What is in the middle (names, warnings, damage) and the map, which the players
// share, stay. Returns whether the pane is one of them.
#define UI_SPLIT_SIDE 200.0f   // from the middle of a view that is 480 to a side; they rest at 302 to 460
static int ui_split_hud(uint64_t pane, float *g, uint64_t context) {
    static int on = -1;
    static const char *const names[] = {"L_ItemSlot_00", "L_Rank_00", "L_PassingRange_00", "N_Pers_00", "L_Hit_00"};
    if (on < 0) on = cfg_bool("MKW_HUD_SPLIT_EDGES");
    if (!on || !(aspect_scale > 1)) return 0;
    const char *name = pane_name(pane);
    size_t i = 0;
    while (i < sizeof names / sizeof *names && strcmp(name, names[i])) i++;
    uint64_t parent = pane_parent(pane);
    if (i == sizeof names / sizeof *names || !parent || strcmp(pane_name(parent), "N_ChangeLayout_00")) return 0;
    if (!ui_in_layout(pane, 3, "RaceInfo_2") && !ui_in_layout(pane, 3, "RaceInfo_4")) return 0;
    float rect[4];
    ui_context_rect(context, rect);
    float more = 960 * (rect[2] - rect[0]) / 1280 * (aspect_scale - 1);   // as the sort prompt's (ui_split_menu_place)
    if (fabsf(g[3]) >= UI_SPLIT_SIDE) g[3] += g[3] < 0 ? -more : more;
    return 1;
}

// The cup select's backdrops (MenuCupSelect_00) that end at the 16:9 picture's edge. The map under them is drawn over
// the whole picture, so on a wider output each ended in a hard line down the screen, also in the blurred copy behind
// the Grand Prix notice (#718).
//   UI_CUP_LEFT: the left shade, P_BG_00 (1080x1080 at -422 under N_All_00, a gradient that is clear at its right edge),
//     and the course box, P_Base_00 of the part L_Ticket_00 (1230 wide at -384, with its scales). Their left side
//     reaches out to the screen edge (ui_left_place); their right side, at the map, stays.
//     Drawn with the widened projection as the masks are, their own width stays under the canvas's; stretched in place
//     they would be 2040 and 2190 units wide at 32:9, and the shade pass for a pane over the whole canvas
//     (ui_full_screen), widened a second time.
//   UI_CUP_BAND: the band under the cups, P_Base_00 of N_Btn_00: as wide as the picture, about its middle. With
//     MKW_HUD_POSITION=edges its anchor does the same (HUD_WIDEN).
// The cup select is one view for all the players: in a player's part of a split screen nothing is taken for it.
enum { UI_CUP_LEFT = 1, UI_CUP_BAND };
static int ui_cup_backdrop(uint64_t pane, uint64_t context) {
    const char *name = pane_name(pane);
    int shade = !strncmp(name, "P_BG_00", 24), base = !strncmp(name, "P_Base_00", 24);
    uint64_t parent = shade || base ? pane_parent(pane) : 0;
    if (!parent) return 0;
    const char *up = pane_name(parent);
    int box = base && !strncmp(up, "N_Open_01", 24), band = base && !strncmp(up, "N_Btn_00", 24);
    if (!shade && !box && !band) return 0;
    int depth, layout = hud_layout_of(pane, &depth);
    if (layout < 0 || depth != (shade ? 2 : band ? 3 : 5) || strcmp(hud_layouts[layout].name, "MenuCupSelect_00"))
        return 0;
    return !ui_whole_view(context) ? 0 : band ? UI_CUP_BAND : UI_CUP_LEFT;
}

// The Knockout Tour's rally select (MenuSurvivalSelect_00) on a wider output (#1093):
//   UI_RALLY_BACK: P_CmnBG_00, the shaded copy of the map behind the menu (a capture, 1920x990 at 0,45 under N_All_00):
//     it ended in a hard line at both sides of the 16:9 picture. As wide as the picture, about its middle.
//   UI_RALLY_ROW: S_scissor_00, the row of rallies' scissor, as wide as the canvas. The masks that fade the row's ends
//     (P_Cap_00 and P_Cap_01, 100 wide at -910 and 910) stay at the 16:9 picture's sides, so past them the next rally
//     showed again, cut in half: the row is cut at the canvas's sides, as on a 16:9 screen (host_ui_scissor).
// One view for all the players, as the cup select.
enum { UI_RALLY_BACK = 1, UI_RALLY_ROW };
static int ui_rally_pane(uint64_t pane, uint64_t context) {
    const char *name = pane_name(pane);
    int back = !strncmp(name, "P_CmnBG_00", 24);
    if (!back && strncmp(name, "S_scissor_00", 24)) return 0;
    uint64_t parent = pane_parent(pane);
    if (!parent || strncmp(pane_name(parent), back ? "N_All_00" : "N_Cup_00", 24)) return 0;
    int depth, layout = hud_layout_of(pane, &depth);
    if (layout < 0 || depth != (back ? 2 : 4) || strcmp(hud_layouts[layout].name, "MenuSurvivalSelect_00")) return 0;
    return !ui_whole_view(context) ? 0 : back ? UI_RALLY_BACK : UI_RALLY_ROW;
}

static uint64_t ui_rally_row;   // the row's ScissorPane as last built

// The countdown, FINISH and the race's texts of a split screen (#1093). Each is one layout over the whole picture, not
// one in each player's view: N_Count_00 to N_Count_03 under N_All_00 are the players', which the game puts on the
// middles of their views at 16:9 (480 to a side; in quarters also 300 up or down). An output that is not 16:9 has those
// middles further out, so at 21:9 both numbers were 150 units nearer the middle of the picture. Each goes out with its
// view, at its own size; a single player's, in the middle, stays.
static int ui_view_text(uint64_t pane, uint64_t context) {
    const char *name = pane_name(pane);
    if (strncmp(name, "N_Count_0", 9) || name[9] < '0' || name[9] > '3' || name[10]) return 0;
    uint64_t parent = pane_parent(pane);
    if (!parent || strncmp(pane_name(parent), "N_All_00", 24)) return 0;
    int depth, layout = hud_layout_of(pane, &depth);
    if (layout < 0 || depth != 2) return 0;
    const char *in = hud_layouts[layout].name;
    return (!strcmp(in, "rc_View_00") || !strcmp(in, "RaceFinish_00") || !strcmp(in, "RaceText_00")) &&
           ui_whole_view(context);
}

// Only a part nearer a view's middle than the picture's moves: the layouts' own animation puts a single player's at 0, 0.
static void ui_view_text_place(float *g, float scale) {
    float middle = scale > 1 ? 480 : 270, out = middle * ((scale > 1 ? scale : 1 / scale) - 1);
    float *at = scale > 1 ? &g[3] : &g[7];
    if (fabsf(*at) > middle / 2) *at += *at < 0 ? -out : out;
}

// A racer's name on its pole (ID_00, shown as L_Name_00 of the race HUD, one and its clones) is put over a kart of the
// scene. The game takes the kart's place in the picture and multiplies it by the canvas's half, so on an output that is
// not 16:9 the names stood nearer the middle than their karts by as much as the 2D is narrowed: 0.75 at 21:9 (#1093,
// two photos). Out again by it, at their own size; the middle is each player's view's in a split screen too.
static int ui_over_kart(uint64_t pane) {
    if (strncmp(pane_name(pane), "L_Name_00", 24)) return 0;
    uint64_t parent = pane_parent(pane);
    if (!parent || strncmp(pane_name(parent), "N_Root", 6)) return 0;   // N_Root; N_Root_00 with 2 to 4 players
    int depth, layout = hud_layout_of(pane, &depth);
    return layout >= 0 && depth == 2 && !strncmp(hud_layouts[layout].name, "RaceInfo_", 9);
}

// In place of the calls of nn::ui2d's pane global-matrix builder (pane, draw info; version.c pane_matrix_fn):
// the builder itself, then the cup select's backdrop, a prompt or (MKW_HUD_POSITION=edges) a race HUD piece placed for an output
// that is not 16:9. Children built after it multiply by its matrix.
static void host_pane_matrix(Cpu *c) {
    static int resolved;   // a flag, not a counter: once++ on every pane overflowed a signed int (UB) in a long run
    if (!resolved) resolved = 1, hud_resolve();
    uint64_t pane = c->x[0], info = c->x[1];
    rt_call(c, rt_main_addr(rt_version()->pane_matrix_fn), 2, pane, info);
    if (!(aspect_scale > 0) || (aspect_scale == 1 && !ui_ok_count)) return;
    float *g = (float *)(uintptr_t)(pane + 0x70);
    if (!pane_parent(pane)) hud_root_stale(pane);
    if ((aspect_scale > 1 || ui_ok_count) && ui_ok_track(pane, g, info)) {
        ui_mask_mark(pane, -1);
        return;
    }
    if (aspect_scale == 1) return;
    int depth = 0, layout = hud_edges() || hud_probe_mode() ? hud_layout_of(pane, &depth) : -1;
    hud_probe(pane, g);
    int cup = aspect_scale > 1 ? ui_cup_backdrop(pane, info) : 0;
    if (cup == UI_CUP_LEFT) {
        ui_left_place(g, ((const float *)(uintptr_t)(pane + 0x50))[0], aspect_scale);
        ui_mask_mark(pane, 1);
        return;
    }
    if (cup == UI_CUP_BAND) {
        ui_mask_mark(pane, -1);
        for (int i = 0; i < 3; i++) g[i] *= aspect_scale;
        return;
    }
    int rally = aspect_scale > 1 ? ui_rally_pane(pane, info) : 0;
    if (rally == UI_RALLY_ROW) ui_rally_row = pane;
    else if (ui_rally_row == pane) ui_rally_row = 0;   // its address, taken by another pane
    if (rally == UI_RALLY_BACK) {
        ui_mask_mark(pane, -1);
        for (int i = 0; i < 3; i++) g[i] *= aspect_scale;
        return;
    }
    if (ui_view_text(pane, info)) {
        ui_mask_mark(pane, -1);
        ui_view_text_place(g, aspect_scale);
        return;
    }
    if (ui_over_kart(pane)) {
        ui_mask_mark(pane, -1);
        if (aspect_scale > 1) g[3] *= aspect_scale;
        else g[7] /= aspect_scale;
        return;
    }
    uint64_t at = split_at;
    int split = at && frame_step_ticks() + 1 - at < 30;
    int ax;
    ui_mask_mark(pane, -1);
    if (split) {
        if (ui_split_hud(pane, g, info)) return;
        const char *name = pane_name(pane);
        if (layout < 0 &&
            (ui_split_footer(name) || !strncmp(name, "P_Line_0", 8) || !strcmp(name, "A_alignment_00")))
            layout = hud_layout_of(pane, &depth);
        ui_split_menu_place(pane, g, layout, depth, info);
        return;   // what else a player has keeps its place in their view
    }
    int band = aspect_scale > 1 ? ui_end_band(pane) : UI_END_NONE;
    if (band) {
        ui_end_place(band, g, aspect_scale);
        return;
    }
    if (ui_prompt(pane, &ax)) {
        ui_prompt_place(g, ax, aspect_scale);
    } else if (hud_edges()) {
        hud_dock(pane, g, layout, depth);
    } else if (aspect_scale > 1) {
        int named = hud_band_name(pane);
        if (!(named || hud_band_child(pane)) || !ui_whole_view(info)) return;
        if (named && layout < 0) layout = hud_layout_of(pane, &depth);
        hud_band_fit(pane, g, named ? hud_anchor_of(pane, layout, depth) : NULL);
    }
}

// Whether the pane is a layer of the world map (Map_00), which host_ui_proj leaves in the 2D's own scale. P_Map_00 is
// not one: it shows the picture the game takes of those layers for the loading screen (C_Map_00, 1920x1080), already
// drawn through the fitted projection, so it holds the wider view squeezed into 16:9 and must be drawn wide as the
// other captures are. Kept at 16:9 it left bars at the sides, with the course icons off their places on it (#561).
static int ui_map_content(const Cpu *c) {
    uint64_t pane = c->x[23] - 0x70;
    if (c->x[23] < 0x70 || c->x[22] != c->x[23] - 0x20 || !pane_readable(pane, 0xe0)) return 0;
    if (!strncmp(pane_name(pane), "P_Map_00", 24)) return 0;
    int depth, layout = hud_layout_of(pane, &depth);
    return layout >= 0 && !strcmp(hud_layouts[layout].name, "Map_00");
}

// The pane a full-screen movie is shown in (Movie_00's only one: the cups' openings and emblems, the credits). It is the
// one full-canvas pane that keeps 16:9 on another output, with bars at the present, for as long as it is drawn: the
// others drawn then or just after (the frozen last picture a fade shows, the black of a fade) cover the picture as
// always. They were all held at 16:9 while ov_movie_playing(), half a second past the movie's last frame: the frozen
// picture, a capture of the whole output, came out narrowed a second time over the next scene, and a black fade left
// the scene's sides showing (#1093).
static int ui_movie_pane(const Cpu *c) {
    uint64_t pane = c->x[23] - 0x70;
    return c->x[23] >= 0x70 && c->x[22] == c->x[23] - 0x20 && pane_readable(pane, 0xe0) &&
           !strncmp(pane_name(pane), "P_pict_00", 24) && ui_in_layout(pane, 1, "Movie_00");
}

// Whether the frame now presented had that pane: only then the present cuts the picture to 16:9 (gfx_present.c). The
// flag is taken when the game queues the frame, so the cut goes with the frame and ends with the movie.
static volatile int32_t ui_movie_drawn;
int ui_movie_take(void) { return plat_xchg32(&ui_movie_drawn, 0); }

// Whether the pane drawn covers a player's whole canvas, their view's share of the 1920x1080 one: 960x1080 for a half
// (Fader_2), 960x540 for a quarter (Fader_4, the backdrop of Setting_4). The black after a fall and the blur behind a
// player's settings covered only the 16:9 part of a wider view (#1093). One twice as high does not: it is a step of
// Setting_2's blur (P_CaptureStep_00, 960x2160), drawn into its own copy, where widening it stretched the blur.
// A pane as large as the picture is ui_full_screen's.
static int ui_covers_view(const Cpu *c) {
    if (c->x[23] < 0x70 || c->x[22] != c->x[23] - 0x20 || !pane_readable(c->x[23] - 0x70, 0xe0)) return 0;
    const float *g = (const float *)(uintptr_t)c->x[23], *sz = (const float *)(uintptr_t)c->x[22];
    float w = fabsf(g[0] * sz[0]), h = fabsf(g[5] * sz[1]), r[4];
    if (!(w > 960 * 0.98f && h > 540 * 0.98f)) return 0;
    ui_viewport_rect(c->x[0], r);
    float vw = (r[2] - r[0]) * 1.5f, vh = (r[3] - r[1]) * 1.5f;   // 1280x720 to the canvas's units
    return vw < 1920 * 0.98f && w > vw * 0.98f && h > vh * 0.98f && h < vh * 1.5f;
}

static void host_ui_proj(Cpu *c) {
    float *s = (float *)(uintptr_t)(c->x[0] + 0x10);
    float *m = (float *)(uintptr_t)c->x[1];
    memcpy(m, s, 16 * sizeof *m);
    // A pane over the whole canvas (fades, blurred backdrops, the cup map: uw11-menu showed the race loading at the
    // sides of a fade) is drawn wide again, to the edges of the picture; a movie's stays 16:9 (bars at the present)
    float tx;
    int full = aspect_out ? ui_full_screen(c, &tx) : -1;
    // World-map layers are pannable content, not full-screen effects. Expanding just the large sea/ground
    // panes makes them move twice as far as their location illustrations at 32:9 (#197).
    if (full == 1 && ui_map_content(c)) full = 0;
    int movie = full == 1 && ui_movie_pane(c);
    if (movie) plat_xchg32(&ui_movie_drawn, 1), movie_drawn_at = frame_step_ticks() + 1;
    if ((full == 1 && !movie) || (ui_tall_backdrop(c) && !ov_movie_playing())) {
        float scale = ui_viewport_scale(c->x[0]);
        if (scale < 1) m[5] /= scale, m[7] /= scale;
        else m[0] *= scale, m[3] *= scale;
    } else if (full == 0 && aspect_scale > 1 && ui_covers_view(c)) {
        m[0] *= aspect_scale, m[3] *= aspect_scale;   // a player's view is wider than their canvas by as much
    } else if (full == 0 && aspect_scale > 1 && c->x[22] == c->x[23] - 0x20 && pane_readable(c->x[23] - 0x70, 0xe0) &&
               ui_mask_mark(c->x[23] - 0x70, 0)) {
        m[0] *= aspect_scale, m[3] *= aspect_scale;   // the cup select's left backdrop (ui_left_place)
    }
    if (seqwatch_probe())   // MKW_PROBE: every 2D projection setup in its window (the split HUD's digits, uw18-uw20)
        rt_log("patches: probe ui2d frame %llu di %#llx x %g -> %g lr main+%#llx full %d tx %g",
               (unsigned long long)frame_step_ticks(), (unsigned long long)c->x[0], s[0], m[0],
               (unsigned long long)(c->x[30] - 0x7000000000ull), full, full == -1 ? 0 : tx);
}

// Loads of DrawInfo's projection rows that game code generated before 25/12/2026 calls here to narrow; host_ui_set has
// already fitted them, so they are the instruction they replaced: ldp q2, q3, [x20, #0x10] (1.0.0) and ldp q0, q4,
// [x21, #0x10] (1.8.0, 1.9.0). The tables no longer name them.
static void host_ui_rows(Cpu *c) {
    memcpy(&c->v[2], (const void *)(uintptr_t)(c->x[20] + 0x10), 16);
    memcpy(&c->v[3], (const void *)(uintptr_t)(c->x[20] + 0x20), 16);
}
static void host_ui_rows2(Cpu *c) {
    memcpy(&c->v[0], (const void *)(uintptr_t)(c->x[21] + 0x10), 16);
    memcpy(&c->v[4], (const void *)(uintptr_t)(c->x[21] + 0x20), 16);
}

// Where the game cuts a list (its ScissorPane, a pane with the user data ScissorOn) and where it copies the picture
// under a pane from (DynamicCapturePane: the glass at a list's ends, a dialog's blurred backdrop), it takes the canvas
// as stretched over the whole output. On a wider output the 2D is drawn with square units (host_ui_set), so both were as
// far from the view's middle as the output is wider: the lists' names were cut off and their ends showed another place
// (#1418, and the character and kart lists of #718 and #561). How much larger the game takes a unit to be than it is
// drawn, across, for a canvas of cw x ch. Down it takes it right: the 2D is drawn at the output's full height, in a
// player's half too. The game gives a half a projection as wide as the half, not a 16:9 one that host_ui_set would
// shrink to fit (1.8.0, two players at 21:9: 1.167). Taken as shrunk, its lists were cut by 2 instead of 1.31 and
// their ends showed a strip of the character (#1093); at 32:9 both come to 2. Not from the output's size as the game
// has it: 1.0.0 goes on drawing its 2D in 1280x720 for a 2560x720 output, where that said 1 and left the lists cut
// (28/12/2026, two players at 32:9).
static float ui_cut_stretch(float cw, float ch) {
    float k = aspect_scale * (16.0f / 9) * ch / cw;
    return aspect_scale > 1 && isfinite(k) && k > 1.01f ? k : 1;
}

// A side on the edge of the view v0..v1, or past it, stays there: what it hid is outside a 16:9 picture, not of the list.
// Not for a list whose ends are masked at the canvas's sides (all): it ends there too.
// The game rounds the sides to whole pixels of its 1280x720, several of the output's. A list's fade begins half a
// canvas unit outside its cut, so a side rounded outwards let a line of the list show beside it (#1093, at 3440x1440:
// 189.46 to 189, the fade from 189.02). Rounded inwards here, it stays under the fade; 0.01 is for a side that is whole. A cut with no whole pixel inside is not rounded.
static void ui_cut_sides(float *l, float *r, float v0, float v1, float k, int all) {
    float mid = (v0 + v1) / 2, l1 = mid + (*l - mid) / k, r1 = mid + (*r - mid) / k;
    if (!all && *l <= v0 + 0.75f) l1 = *l;
    if (!all && *r >= v1 - 0.75f) r1 = *r;
    float in_l = l1 == *l ? l1 : ceilf(l1 - 0.01f), in_r = r1 == *r ? r1 : floorf(r1 + 0.01f);
    if (!all && in_l < in_r) l1 = in_l, r1 = in_r;   // all: host_ui_scissor takes a pixel more
    *l = l1, *r = r1;
}

// In place of `fsub s3, s16, s6` in ScissorPane's draw, where its sides are known (left s6, top s7, right s16, bottom
// s17, in the pixels the game gives the output) and its parent's scissor, already cut here, has not been applied yet.
// x19 is where it is drawn: the output's buffer (its size at +8), the view at +0x10 (its sides at +8), and at +0x28
// whether a unit is a pixel; x20 is DrawInfo and x22 the pane (read in 1.8.0's code; it is only compared with the rally
// row's, so another value there changes nothing). The canvas is the game's (RtVersion ui_canvas) or, when that is
// empty, the layout's, as ScissorPane chooses it.
static void host_ui_scissor(Cpu *c) {
    uint64_t draw = c->x[19], info = c->x[20];
    const float *size = (const float *)(uintptr_t)(LD64(draw) + 8), *view = (const float *)(uintptr_t)(LD64(draw + 0x10) + 8);
    const float *canvas = (const float *)(uintptr_t)rt_main_addr(rt_version()->ui_canvas);
    if (*(const uint8_t *)(uintptr_t)(draw + 0x28)) canvas = size;
    else if (canvas[0] == 0 || canvas[1] == 0) canvas = (const float *)(uintptr_t)(LD64(info + 0xc0) + 0x28);
    static const uint8_t side[4] = {6, 7, 16, 17};
    float s[4], k = ui_cut_stretch(canvas[0], canvas[1]);
    for (int i = 0; i < 4; i++) memcpy(&s[i], &c->v[side[i]], 4);
    float l = s[0], r = s[2];
    int row = ui_rally_row && c->x[22] == ui_rally_row;
    if (k > 1) ui_cut_sides(&s[0], &s[2], view[0], view[2], k, row);
    // The game rounds the sides to whole pixels: one pixel inside the masks, or a column of the rally shows beside them
    // (21:9, 1680x720, the left end).
    if (row && k > 1) s[0] += 1, s[2] -= 1;
    for (int i = 0; i < 4; i++) c->v[side[i]] = 0, memcpy(&c->v[side[i]], &s[i], 4);
    float w = s[2] - s[0];
    c->v[3] = 0, memcpy(&c->v[3], &w, 4);
    if (seqwatch_probe())
        rt_log("patches: probe uicut frame %llu output %gx%g view %g..%g canvas %gx%g k %g x %g..%g -> %g..%g",
               (unsigned long long)frame_step_ticks(), size[0], size[1], view[0], view[2], canvas[0], canvas[1], k, l,
               r, s[0], s[2]);
}

// In place of an fmov of 0.5 in DynamicCapturePane's copy, once the view's size in canvas units is in s0 and s1: the
// copy's place and scale both come from it. The view is the whole output's, in a player's half too, and so is its
// canvas. A capture of the whole canvas, or of a player's (960 wide), keeps the whole view, as it is drawn wide
// (host_ui_proj). ui_capture_v: the registers of the view's pixels (w, h) and of the 0.5; the pane's size is s10, s9.
static void host_ui_capture(Cpu *c) {
    const uint8_t *v = rt_version()->ui_capture_v;
    float cw, ch, pw, ph, vw, vh, half = 0.5f;
    memcpy(&cw, &c->v[0], 4), memcpy(&ch, &c->v[1], 4), memcpy(&pw, &c->v[10], 4), memcpy(&ph, &c->v[9], 4);
    memcpy(&vw, &c->v[v[0]], 4), memcpy(&vh, &c->v[v[1]], 4);
    c->v[v[2]] = 0;
    memcpy(&c->v[v[2]], &half, 4);
    int whole = pw > 1920 * 0.98f && ph > 1080 * 0.98f, player = fabsf(pw - 960) < 1 && ph > 540 * 0.98f;
    float k = whole || player ? 1 : ui_cut_stretch(cw, ch);
    if (seqwatch_probe())
        rt_log("patches: probe uicap frame %llu pane %gx%g view %gx%g canvas %gx%g k %g",
               (unsigned long long)frame_step_ticks(), pw, ph, vw, vh, cw, ch, k);
    if (k > 1) cw *= k, c->v[0] = 0, memcpy(&c->v[0], &cw, 4);
}

// The screen effects (issue #425: Knockout Tour's checkpoint rainbow, Drv_SurvivalScreenEffect) are a frame mesh and
// emitters held a few units in front of the camera, sized for a 16:9 view: under the widened projection they covered
// only its middle 16:9 (wi425b dump: their vertex shader places them with nn::vfx2's view constants, c8, projection
// rows 4-7, which carry the race camera's x scale 0.6727 at 21:9). A view reaches the GPU buffer a draw binds as c8
// through a memcpy of its ViewParam (0x250 bytes) in main+0x22d1f4 or in its twins main+0xd60a0 and main+0x166bfa0;
// the screen effects' goes through main+0xd60a0's, where host_fx_view makes the copy and, for them, gives the GPU
// copy 16:9's x scale: the projection's and the view-projection's x rows times the widening, the x columns of their
// inverses divided by it (rows of 16 bytes: projection 4-7, view-projection 8-11, inverse projection 16-19, inverse
// view-projection 20-23). The screen effects are draw group 7 of the group draw main+0x14df10 (its w3, kept in x27
// and saved by main+0xd58f8's prologue at [x29 + 0x18]; the world's effects are groups 2 and 12): RtVersion
// fx_group_lr is main+0xd58f8's return there, fx_group_frame/word where the group is saved and fx_screen_group the
// group (wi425i-j). MKW_FX_WIDE_LR=all
// (diagnosis) widens every copy there; with MKW_PROBE, each copy in the window logs its site, slot, group, return
// addresses and GPU buffer.
//
// The group also holds effects that are not a picture of the screen: a course's air (Drv_Env_*: Airship Fortress's
// embers and ash, issue #718), particles in the world around the camera. The game's own view shows them in their shape
// and over the whole wide picture, as it does the other courses' Drv_Env_* sets in group 2; with 16:9's x scale the
// embers were streaks. One view serves every set of the group, so where the version's addresses are known
// (fx_view_bind) the group gets both: the game's copy stays as it is, the widened one goes to a second buffer from the
// same allocator, and the draw's callback before each emitter set (host_fx_set, in the system's field fx_set_hook, null
// in this game) binds the one that set needs.
#define FX_VIEW_BYTES 0x250   // sizeof ViewParam
#define FX_VIEW_SLOT 5        // the uniform block the view copy's function binds it to, in stages 0 and 4
#define FX_CTX_LIST 0x98      // nn::vfx2::System: its per-thread draw contexts
#define FX_CTX_SIZE 0x828
#define FX_CTX_VIEW 0x780     // the context's view buffer: {address, pool}, as the allocator writes it
static int fx_wide_all = -1;
static uint64_t fx_set_fn;    // host_fx_set's address for the game
static _Thread_local struct {
    int on, bound;            // the group being drawn has both views; the one bound: 0 the game's, 1 widened
    uint64_t cmd, own;        // the command buffer; where the context keeps the game's view buffer
    uint64_t view[2][2];
} fx_two;

static void fx_widen(float *vp) {
    for (int i = 0; i < 4; i++) {
        vp[16 + i] *= aspect_scale, vp[32 + i] *= aspect_scale;          // rows 4 and 8
        vp[64 + 4 * i] /= aspect_scale, vp[80 + 4 * i] /= aspect_scale;  // column 0 of rows 16-19 and 20-23
    }
}

// Whether an emitter set of the screen effects' group keeps the game's view: set + 0x10 is its handle, whose first
// field is the set's block in the effect file, with the name at + 0x10.
static int fx_set_in_world(uint64_t set) {
    return !strncmp((const char *)(uintptr_t)(LD64(LD64(set + 0x10)) + 0x10), "Drv_Env_", 8);
}

// The draw's callback before each emitter set (x0: {set, ...}); what it returns says whether the set is drawn.
static void host_fx_set(Cpu *c) {
    uint64_t set = LD64(c->x[0]);
    // another function that copies a view (the twins above) allocates a new buffer: this group is over
    if (fx_two.on && memcmp((const void *)(uintptr_t)fx_two.own, fx_two.view[0], 16)) fx_two.on = 0;
    int want = fx_two.on && !fx_set_in_world(set);
    if (fx_two.on && want != fx_two.bound) {
        c->sp -= 16;   // the buffer's description, where the game's code can read it
        uint64_t at = c->sp;
        memcpy((void *)(uintptr_t)at, fx_two.view[want], 16);
        for (uint64_t stage = 0; stage <= 4; stage += 4)
            rt_call(c, rt_main_addr(rt_version()->fx_view_bind), 5, fx_two.cmd, (uint64_t)FX_VIEW_SLOT, stage, at,
                    (uint64_t)FX_VIEW_BYTES);
        c->sp += 16;
        fx_two.bound = want;
    }
    c->x[0] = 1;
}

// The second, widened view for the group about to be drawn. In the view copy's function x19 is the command buffer, x20
// the system, x21 whether it binds the view, x24 the draw context's index. 0: not here, the group has one view.
static int fx_view_second(Cpu *c, const float *vp) {
    const RtVersion *v = rt_version();
    if (!v->fx_view_bind || !fx_set_fn || !(c->x[21] & 1)) return 0;
    uint64_t *hook = (uint64_t *)(uintptr_t)(c->x[20] + v->fx_set_hook);
    if (*hook && *hook != fx_set_fn) return 0;
    uint64_t ctx = LD64(c->x[20] + FX_CTX_LIST) + (uint64_t)((int64_t)(int32_t)c->x[24] * FX_CTX_SIZE);
    c->sp -= 16;
    uint64_t at = c->sp, wide = rt_call(c, rt_main_addr(v->fx_view_alloc), 3, ctx, at, (uint64_t)FX_VIEW_BYTES);
    memcpy(fx_two.view[1], (const void *)(uintptr_t)at, 16);
    c->sp += 16;
    if (!wide) return 0;   // the frame's effect memory is full
    memcpy((void *)(uintptr_t)wide, vp, FX_VIEW_BYTES);
    fx_widen((float *)(uintptr_t)wide);
    mem_mark(wide, FX_VIEW_BYTES);
    fx_two.own = ctx + FX_CTX_VIEW;
    memcpy(fx_two.view[0], (const void *)(uintptr_t)fx_two.own, 16);
    fx_two.cmd = c->x[19], fx_two.bound = 0, fx_two.on = 1;
    *hook = fx_set_fn;
    return 1;
}

static void fx_view(Cpu *c) {
    fx_two.on = 0;
    float *vp = (float *)(uintptr_t)c->x[0];
    memcpy(vp, (const void *)(uintptr_t)c->x[1], c->x[2]);
    if (aspect_scale <= 1) return;
    int all = __atomic_load_n(&fx_wide_all, __ATOMIC_ACQUIRE);
    if (all < 0) {
        const char *e = cfg_get("MKW_FX_WIDE_LR");
        all = e && !strcmp(e, "all");
        if (all) rt_log("patches: every effect view at 16:9 (MKW_FX_WIDE_LR all)");
        __atomic_store_n(&fx_wide_all, all, __ATOMIC_RELEASE);
    }
    // the copy's frame record (x29) holds its caller's (main+0xd58f8's) frame and return address; one up, the group
    // draw's return address; the group is a register one of the two prologues saved
    const RtVersion *v = rt_version();
    const uint64_t *f1 = (const uint64_t *)(uintptr_t)c->x[29];
    const uint64_t *f2 = (const uint64_t *)(uintptr_t)f1[0];
    const uint64_t *fg = v->fx_group_frame == 1 ? f1 : f2;
    uint64_t lr1 = f1[1], lr2 = f2 ? f2[1] : 0, group = fg ? fg[v->fx_group_word] : 0;
    int wide = all || (v->fx_group_lr && lr2 == rt_main_addr(v->fx_group_lr) && group == v->fx_screen_group);
    if (seqwatch_probe()) {
        uint64_t base = rt_main_addr(4) - 4;
        rt_log("patches: probe fxview frame %llu site main+%#llx slot %d group %#llx lr main+%#llx main+%#llx dst %#llx "
               "x %g%s", (unsigned long long)frame_step_ticks(), (unsigned long long)(c->x[30] - base), (int)c->x[23],
               (unsigned long long)group, (unsigned long long)(lr1 - base), (unsigned long long)(lr2 - base),
               (unsigned long long)c->x[0], vp[16], wide ? " -> 16:9" : "");
    }
    if (wide && (all || !fx_view_second(c, vp))) fx_widen(vp);
}

// The copy lands in a GPU buffer: its pages are marked after its last write (mem_mark, MKW_PAGE_MARKS), as the game's own
// memcpy would have marked them; without it the marks never sent the effects' view to the GPU. It returns the
// destination as memcpy does: the second view's allocation leaves its own result in x0.
static void host_fx_view(Cpu *c) {
    uint64_t dst = c->x[0], n = c->x[2];
    fx_view(c);
    mem_mark(dst, n);
    c->x[0] = dst;
}

static int has_set(const RtGame *g, const char *name) {
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, name)) return 1;
    return 0;
}

static void aspect_set(const RtGame *g) {
    // Without the set (a game version whose sites are not found yet) the picture stays 16:9: a wider output alone
    // would stretch the game's 16:9 cameras.
    aspect_out = has_set(g, "aspect") ? aspect_of() : 0;
    if (aspect_out > 0 && aspect_out < 16.0f / 9 && !has_set(g, "vertplus")) {
        rt_log("patches: tall Window needs regenerated game code with the vertplus FOV set; keeping 16:9");
        aspect_out = 0;
    }
    if (aspect_out > 0 && !has_set(g, "uiproj")) {
        rt_log("patches: MKW_ASPECT needs regenerated game code with the uiproj set (prepare the game again); keeping 16:9");
        aspect_out = 0;
    }
    if (!aspect_out && strcmp(cfg_value("MKW_ASPECT"), "16:9") && !has_set(g, "aspect"))
        rt_log("patches: MKW_ASPECT %s has no effect on game version %s (no aspect set)", cfg_value("MKW_ASPECT"),
               rt_version()->display);
    aspect_scale = aspect_out / (16.0f / 9);
    gfx_aspect_set(aspect_out);
    for (int i = 0; i < g->npatch_sets; i++) {
        if (!strcmp(g->patch_sets[i].name, "aspect")) g->patch_on[i] = aspect_out != 0;
        if (!strcmp(g->patch_sets[i].name, "vertplus")) g->patch_on[i] = 1;   // (also a headset's angle and fpcam's near distance, live)
        if (!strcmp(g->patch_sets[i].name, "uiproj")) g->patch_on[i] = aspect_out != 0;
        if (!strcmp(g->patch_sets[i].name, "display")) g->patch_on[i] = aspect_out != 0;   // 1.8.0's table only
    }
    if (aspect_out) rt_log("patches: camera aspect %.3f, x%.3f over 16:9 (MKW_ASPECT %s)", aspect_out, aspect_scale,
                           cfg_value("MKW_ASPECT"));
}

// The rendersize set (1.0.0): on above 16:9; MKW_RENDER_SIZE_PATCH=0 keeps the 3D scene at 16:9's columns, stretched.
static void render_size_set(const RtGame *g) {
    const char *off = cfg_get("MKW_RENDER_SIZE_PATCH");
    for (int i = 0; i < g->npatch_sets; i++) {
        if (strcmp(g->patch_sets[i].name, "rendersize")) continue;
        g->patch_on[i] = (aspect_scale > 1 || romfs_lines_asked() > RENDER_LINES_CAP) && !(off && !strcmp(off, "0"));
        if (g->patch_on[i] && aspect_scale > 1) scene_widen = aspect_scale;
    }
}

// The output set: with MKW_RESOLUTION not original, that resolution's lines at 16:9 (720: 1280x720) in place of the
// output the game fixes in code (1.0.0 2560x1440, 1.8.0 3840x2160: RtVersion.output_lines); with original, the lines
// the picture gets in the window when fewer than that
// (Adrià 08/11/2026: the present shrank 2560x1440 to a 1080-line window with its 2x2 bilinear blit, jagged edges,
// nit-off; a smaller output goes through FSR instead). MKW_OUTPUT_PATCH=0 keeps the game's at any resolution. With
// MKW_ASPECT set, the width is the lines times that aspect (1440 lines when nothing else sets them).
static void aspect_tall_target(uint32_t wh[2], int lines, float aspect, int native_w, int native_h) {
    // Keep horizontal resolution; add render rows rather than shrinking the image's width.
    wh[0] = (uint32_t)(lines * 16 / 9);
    wh[1] = ((uint32_t)(wh[0] / aspect + 0.5f) + 1) & ~1u;
    if (native_w > 0 && native_h > 0) wh[0] = (uint32_t)native_w, wh[1] = (uint32_t)native_h;
}

static void output_size(const RtGame *g) {
    const char *res = cfg_value("MKW_RESOLUTION"), *off = cfg_get("MKW_OUTPUT_PATCH");
    int asked = romfs_lines_asked(), lines = asked, native = rt_version()->output_lines;
    // 1.8.0 draws its last pass at the screen render's size (2560x1440 at original) whatever the output: an output
    // with fewer lines cuts the picture to its top-left corner (pr450-180b/d, vp 2560x1440 on a 1280x800 texture).
    // Its output keeps at least those lines, 16:9; the present stretches the crop to MKW_ASPECT (gfx_present.c).
    int at_screen = rt_version()->final_at_screen;
    if (!lines && !at_screen) {
        // the lines the picture gets in the window: fewer than the window's when it is narrower than the picture and
        // the present letterboxes it (gfx_fit_rect, MKW_PICTURE_FIT=keep). A 16:9 picture on the Steam Deck's
        // 1280x800 gets 720, and an output of 800 lines (1422x800, 1.23 times the pixels) was shrunk to them.
        int w = 0, h = 0;
        if (gfx_window_shape(&w, &h)) {
            float a = aspect_out ? aspect_out : 16.0f / 9;
            if (w > 0 && strcmp(cfg_value("MKW_PICTURE_FIT"), "stretch") && w < h * a) h = (int)(w / a + 0.5f);
            if (h >= 360 && h < native) lines = h;
            // with a temporal upscaler (gfx/vk/exec/vk_temporal.c) a taller window gets its own lines: the upscaler and
            // the HUD then reach the window at its resolution instead of being scaled up from the game's own output
            else if (h > native && strcmp(cfg_value("MKW_TEMPORAL"), "off")) lines = h;
        }
    }
    if (!lines && aspect_out && !(at_screen && aspect_scale < 1)) lines = 1440;
    // With the display set (1.8.0) the picture takes the output's shape itself (display_fit): a tall output gets the
    // rows of that shape too, or the fitted picture would be shrunk into 16:9's lines. Without a size of its own the
    // output stays the game's (output_lines at 16:9: 3840x2160), which display_fit fits.
    int display = 0;
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, "display")) display = g->patch_on[i];
    output_wh[0] = (uint32_t)(native * 16 / 9), output_wh[1] = (uint32_t)native;
    for (int i = 0; i < g->npatch_sets; i++) {
        if (strcmp(g->patch_sets[i].name, "output")) continue;
        if (lines <= 0 || (off && !strcmp(off, "0"))) {
            g->patch_on[i] = 0;   // the page holds no size: the site would read 0x0
            return;
        }
        int tall_at_screen = at_screen && aspect_out > 0 && aspect_scale < 1;   // 16:9 at the lines
        uint32_t wide = aspect_out && !tall_at_screen ? ((uint32_t)(lines * aspect_out + 0.5f) + 1) & ~1u : 0;
        uint32_t wh[2] = {wide ? wide : (uint32_t)(lines * 16 / 9), (uint32_t)lines};
        if (aspect_out > 0 && aspect_scale < 1 && (!at_screen || display)) {
            int w = 0, h = 0;
            if (!asked && !at_screen) gfx_window_shape(&w, &h);
            aspect_tall_target(wh, lines, aspect_out, w, h);
        }
        if (at_screen) {
            // 1.8.0 crops its picture out of the window textures (WindowCrop), so a bigger texture costs memory only,
            // while a smaller one cuts what the game draws past it: the last pass at the 3D scene's lines (For3D =
            // lines / 0.65 docked, #512) and the photo mode's 1.5 x Screen supersample (#515 #545 #687, 2880x1620 at
            // 1080) were clipped to the corner, a x1.5 zoom (p515a/p515b, 26/11/2026: the same photo with the output
            // at 3840x2160 came out right). So the textures hold 1/0.65 of the lines, up to 4432 lines for a 2880-line docked scene.
            // (0.1.19's leak at this size, #961 #967 #467, was a recording copy never released, 57151073; capped to the
            // game's 3840x2160 meanwhile, which brought the photo mode's crop back at 2160 lines)
            for (int k = 0; k < 2; k++) wh[k] = ((uint32_t)ceil(wh[k] / OUTPUT_SCENE_SCALE) + 1) & ~1u;
            const uint32_t max_height = 4432;  // ceil(2880 / 0.65), rounded up to even
            if (wh[1] > max_height) wh[0] = wh[0] * max_height / wh[1] & ~1u, wh[1] = max_height;
        }
        output_wh[0] = wh[0], output_wh[1] = wh[1];
        memcpy((void *)(uintptr_t)(g->patch_page + OUTPUT_SIZE), wh, sizeof wh);
        g->patch_on[i] = 1;
        rt_log("patches: game output %ux%u instead of %dx%d (MKW_RESOLUTION %s, MKW_ASPECT %s, window lines %d)",
               wh[0], wh[1], native * 16 / 9, native, res, cfg_value("MKW_ASPECT"), gfx_window_lines());
        return;
    }
}

void rt_patches_init(void) {
    const RtGame *g = rt_game();
    if (!g->npatch_sets) {
        logic_hz_set(g);   // no sets: MKW_LOGIC_HZ back to 60
        return;
    }
    if (!plat_mem_commit(g->patch_page, 0x1000))
        rt_fatal("patches: cannot commit the patch page at %#llx", (unsigned long long)g->patch_page);
    char list[512];
    size_t n = 0;
    list[0] = 0;
    for (int i = 0; i < g->npatch_sets; i++) {
        const RtPatchSet *s = &g->patch_sets[i];
        const char *e = cfg_get(s->env);
        // a set with a row in the settings table takes its default from there; the generated default serves the rest
        g->patch_on[i] = (uint8_t)(cfg_meta(s->env) ? cfg_bool(s->env) : e && *e ? strcmp(e, "0") != 0 : s->on);
        if (!strcmp(s->name, "motionbatch") && (!e || !*e))
            g->patch_on[i] = vk_compute_shared_limit() < 49152;
        n += (size_t)snprintf(list + n, sizeof list - n, "%s%s %s", i ? ", " : "", s->name, g->patch_on[i] ? "on" : "off");
        if (n >= sizeof list) n = sizeof list - 1;
    }
    rt_log("patches: %s (page %#llx)", list, (unsigned long long)g->patch_page);
    aspect_set(g);
    render_size_set(g);
    output_size(g);
    shadow_set(g);
    seed_set(g);
    logic_hz_set(g);
    frame_rate_init(g->patch_page);
}

// The camera set (recomp/patches-mkw-180.txt): the console with no camera attached. main+0xcdebc0, which opens the
// camera service, does not run; in place of main+0xcdc560, which attaches that service's event to the
// SystemEventType at x0, the event is a real one that never fires, and the global the service object lives in
// (version.c camera_service) gets a stand-in whose every request fails as a camera that is not there: result
// 0x7c4 (module 452, the camera's, description 3) for slot 0xd8, which main+0x25a680 asks at boot and passes over, and
// 0x5c4 (description 2), which the session functions main+0x1c6b630..0x1c6c270 pass over, for the rest.
#define CAMERA_SLOTS 64
static uint64_t camera_absent_fn, camera_unavailable_fn;
static void camera_absent(Cpu *c) { ret_x(c, 0x7c4); }
static void camera_unavailable(Cpu *c) { ret_x(c, 0x5c4); }
static void host_camera_event(Cpu *c) {
    static uint64_t create;
    if (!create && !(create = ldr_symbol("_ZN2nn2os17CreateSystemEventEPNS0_15SystemEventTypeENS0_14EventClearModeEb")))
        rt_fatal("patches: nn::os::CreateSystemEvent not found");
    uint64_t ev = c->x[0], at = rt_main_addr(rt_version()->camera_service);
    if (at && !*(uint64_t *)(uintptr_t)at) {
        uint64_t *obj = mem_kernel_alloc(16 + 8 * CAMERA_SLOTS, 16), *vt = obj + 2;
        for (int i = 0; i < CAMERA_SLOTS; i++) vt[i] = i == 0xd8 / 8 ? camera_absent_fn : camera_unavailable_fn;
        obj[0] = (uint64_t)(uintptr_t)vt;
        *(uint64_t *)(uintptr_t)at = (uint64_t)(uintptr_t)obj;
        rt_log("patches: no camera: the camera service is a stand-in whose requests fail (MKW_CAMERA_SKIP)");
    }
    rt_call(c, create, 3, ev, 0, 0);
}

void zstd_patch_hosts(uint64_t page);   // ov_zstd.c
void graphchk_hosts(uint64_t page);     // diag/graphchk.c
void host_path_score(Cpu *c);           // path_score.c
void host_param_load(Cpu *c);           // missing_params.c
void host_rot_curve(Cpu *c);            // curve_thin.c
void host_value_curve(Cpu *c);
void host_point_curve(Cpu *c);

void rt_patch_hosts(void) {
    const RtGame *g = rt_game();
    if (g->npatch_sets) zstd_patch_hosts(g->patch_page);
    if (g->npatch_sets) rt_register_host(g->patch_page + SHADOW_HOST, host_shadow_rb);
    if (g->npatch_sets) rt_register_host(g->patch_page + SHADOW_POOL_HOST, host_shadow_pool);
    if (g->npatch_sets) rt_register_host(g->patch_page + SEED_HOST, host_seed_tick);
    if (rt_version()->param_load) rt_register_host(g->patch_page + PARAM_LOAD_HOST, host_param_load);
    if (rt_version()->path_score) rt_register_host(g->patch_page + PATH_SCORE_HOST, host_path_score);
    if (rt_version()->curves[0]) {
        rt_register_host(g->patch_page + ROT_CURVE_HOST, host_rot_curve);
        rt_register_host(g->patch_page + VALUE_CURVE_HOST, host_value_curve);
        rt_register_host(g->patch_page + POINT_CURVE_HOST, host_point_curve);
    }
    if (g->npatch_sets) rt_register_host(g->patch_page + ASPECT_HOST, host_aspect);
    if (g->npatch_sets) rt_register_host(g->patch_page + CAMERA_FOV_HOST, host_camera_fov);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_PROJ_HOST, host_ui_proj);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_SET_HOST, host_ui_set);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_ROWS_HOST, host_ui_rows);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_ROWS2_HOST, host_ui_rows2);
    if (g->npatch_sets) rt_register_host(g->patch_page + FX_VIEW_HOST, host_fx_view);
    if (rt_version()->fx_view_bind) fx_set_fn = hostfn_register("effects: a set's view", host_fx_set);
    if (g->npatch_sets) rt_register_host(g->patch_page + DISPLAY_SIZE_HOST, host_display_size);
    if (g->npatch_sets) rt_register_host(g->patch_page + DISPLAY_SET_HOST, host_display_set);
    if (rt_version()->render_sizes_next) rt_register_host(g->patch_page + RENDER_SIZES_HOST, host_render_sizes);
    if (g->npatch_sets) rt_register_host(g->patch_page + PANE_MATRIX_HOST, host_pane_matrix);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_SCISSOR_HOST, host_ui_scissor);
    if (g->npatch_sets) rt_register_host(g->patch_page + UI_CAPTURE_HOST, host_ui_capture);
    if (g->npatch_sets) rt_register_host(g->patch_page + LOGIC_HZ_HOST, host_logic_step);
    if (g->npatch_sets) rt_register_host(g->patch_page + LOGIC_IV_HOST, host_logic_copy);
    if (g->npatch_sets) rt_register_host(g->patch_page + MOTION_BUDGET_HOST, host_motion_budget);
    if (g->npatch_sets) frame_rate_host(g->patch_page);
    if (g->npatch_sets) race_scene_host(g->patch_page);
    if (g->npatch_sets) scene_order_host(g->patch_page);
    if (g->npatch_sets) lod_distance_host(g->patch_page);
    if (g->npatch_sets) fpcam_host(g->patch_page);
    if (g->npatch_sets) photo_pointer_host(g->patch_page);
    if (g->npatch_sets) movie_rate_host(g->patch_page);
    if (g->npatch_sets) race_hacks_host(g->patch_page);
    if (g->npatch_sets) hide_hud_host(g->patch_page);
    if (g->npatch_sets) graphchk_hosts(g->patch_page);
    if (g->npatch_sets) rt_register_host(g->patch_page + CAMERA_EVENT_HOST, host_camera_event);
    if (rt_version()->camera_service) {
        camera_absent_fn = hostfn_register("camera: absent", camera_absent);
        camera_unavailable_fn = hostfn_register("camera: unavailable", camera_unavailable);
    }
}

// At the end of a test run (seqwatch.c, --seconds). #1418, 28/12/2026: a fix went into a hook on a function those menus
// never call, and two runs were spent before it was seen.
void rt_patch_report(void) {
    const RtGame *g = rt_game();
    char list[2048];
    if (!g->npatch_sets) return;
    int n = rt_host_uncalled(g->patch_page, g->patch_page + 0x1000, list, sizeof list);
    if (n) rt_log("patches: %d hooks the game never called in this run (patch page offset, function):%s", n, list);
}

void rt_patch_switch(int set, int on) {
    const RtGame *g = rt_game();
    if (set >= 0 && set < g->npatch_sets) __atomic_store_n(&g->patch_on[set], (uint8_t)(on != 0), __ATOMIC_RELAXED);
}
