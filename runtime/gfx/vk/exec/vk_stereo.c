// Stereoscopic 3D: the frame drawn from two cameras (MKW_STEREO). MKW draws a frame in one submission: simulations,
// probes and shadow maps first, then everything that depends on the camera in one stretch, from the full-size depth pass
// to the HUD. The stretch is replayed twice: once for each eye, in runs (all of the left eye, then all of the right one),
// with the shadow maps and simulations drawn once and shared.
// - vk_st_plan walks the submission before it is recorded and finds where the stretch begins, the cameras it draws with
//   and the texture that will be presented. It hands the replay the game's recordings followed by a few of our own:
//   an OP_QUEUE that puts the replay state back to the stretch's start, the copy of the left eye's picture, and a jump to
//   the stretch's first op. The serial replay, the light walk and the chunk threads all follow them as any others.
// - The uniform snapshot (vk_usnap.c) keeps three copies of the submission's constants: the game's and one per eye, with
//   the camera's numbers changed wherever they are found (vk_stereo_cam.c). vk_st_eye says which one a thread binds.
// - The convergence follows what is seen (vk_stereo_auto.c), measured in the left eye's depth buffer (vk_stereo_depth.c).
// - In a mirrored race the game draws the course as it is and turns the finished picture round, under the HUD. What the left
//   eye sees then moves the other way, and with the eyes where they are all depth is inside out: they change places.
// - What the right eye draws goes into the same targets: in a race frame of 1.9.0 the stretch reads nothing it has not
//   written first but the ocean's waves, which no camera changes (every image of a frame compared, 21/12/2026).
#include "vk_stereo.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "core/boot/fpcam.h"
#include "host.h"
#include "platform/platform.h"
#include "vk_draw_internal.h"
#include "vk_temporal.h"
#include "vr/vr.h"

_Thread_local int vk_st_eye;

enum { CAMS = 64, CLUSTERS = 8, BOXES = 16, CAM_SLOT = VK_ST_CAM_SLOT };

typedef struct { uint64_t addr, n; int pos; } Hit;
typedef struct { Hit *h; int n, cap; } HitVec;
typedef struct { uint64_t addr, size; int cam; } Boxes;   // a storage buffer that may hold st_boxes' records
typedef struct { uint64_t points, spots, grid; int cam; } Cluster;   // the light clustering dispatch's three blocks

static struct {
    int planned;
    const void *first, *start;      // payloads of two OP_SET_RT: the submission's first, where the right eye's walk
                                    // begins, and the first of the cameras' passes
    const tex_t *canvas;            // the texture the frame is drawn into for the present
    struct { uint64_t addr; int main, view; } cam[CAMS];   // main: a view's scene is drawn with it
    int ncam;
    StCam c[CAMS];
    int ok[CAMS];                   // c holds a camera
    StEye e[CAMS][2];
    Cluster cl[CLUSTERS];
    int ncl;
    Boxes box[BOXES];
    int nbox, boxes;                // boxes: found in them, for the log
    VkStView view[VK_ST_VIEWS];
    int nview;
    StAuto conv[VK_ST_VIEWS];
    float conv0;                    // the first view's convergence, for the log
    uint64_t conv_ns;
    int mirrored;                   // the picture is turned round: the eyes change places
    int near_on;                    // vk_st_keeps_near answers
    StPats pats;
    HitVec hits[VK_ST_SLICES], all;   // rows changed per eye, by address
    struct { const VkExecQueues *of; VkExec ex; VkExecQueues q; } snap[2];   // the replay's and the light walk's state at start
    int nsnap;
    uint64_t *handles;
    int chandles;
    uint64_t rec[8 + 3 * (VK_EXEC_CALL_DEPTH + 1) * 2];   // our recordings
    uint64_t frames, seen;
    int on;                         // the last submission found 3D on
    float head;                     // half the distance between the player's eyes, in a VR headset's frame; else 0
} S;

// ---- settings

int vk_st_mode(void) {
    if (vr_immersive()) return VK_ST_VR;
    static unsigned ver;
    static int mode = -1;
    unsigned v = cfg_version();
    if (__atomic_load_n(&mode, __ATOMIC_RELAXED) >= 0 && __atomic_load_n(&ver, __ATOMIC_RELAXED) == v) return mode;
    static const char *const names[] = {"off", "sbs", "sbs-full", "ou", "ou-full"};
    const char *e = cfg_value("MKW_STEREO");
    int m = VK_ST_OFF;
    for (int i = 0; e && i < (int)(sizeof names / sizeof *names); i++)
        if (!strcmp(e, names[i])) m = i;
    if (m != __atomic_exchange_n(&mode, m, __ATOMIC_RELAXED) && m) rt_log("vk_stereo: 3D %s (MKW_STEREO)", names[m]);
    __atomic_store_n(&ver, v, __ATOMIC_RELAXED);
    return m;
}

// The eyes for a view whose near things (the kart) are `plane` away (st_rig). MKW_STEREO_STRENGTH 50: a parallax of 2 % of
// the width; MKW_STEREO_DEPTH 50: a depth of 1.
static StRig rig(float plane, float fill) {
    return st_rig((float)cfg_int("MKW_STEREO_STRENGTH") * 0.0004f, (float)cfg_int("MKW_STEREO_DEPTH") / 50, plane, fill, 0.15f);
}

// The distance at the screen's plane (world units) without the automatic convergence, at MKW_STEREO_CONVERGENCE 100: a
// little behind the kart in a race.
#define CONVERGENCE 8.0f

// ---- finding the stretch

static int scene_depth(const tex_t *t) {   // a depth target a scene is drawn into: not the shadow map's 16 bits
    return t && t->d.depth <= 1 &&
           (t->d.format == NVN_FORMAT_DEPTH32F || t->d.format == NVN_FORMAT_DEPTH32F_STENCIL8 ||
            t->d.format == NVN_FORMAT_DEPTH24 || t->d.format == NVN_FORMAT_DEPTH24_STENCIL8);
}

static int is_draw(uint32_t op) { return op == OP_DRAW || op == OP_DRAW_IDX || op == OP_DRAW_IDX_IND || op == OP_DRAW_MESH; }

// Whether p's program of that stage is one of the n whose keys begin with those bytes. known: the answers, a thread's own.
typedef struct { uint64_t serial; int yes; } Known;
enum { KNOWN = 256 };
static int prog_is(Known *known, const prog_t *p, int stage, const uint64_t *key, int n) {
    if (!p || !p->serial) return 0;
    Known *k = &known[p->serial % KNOWN];
    if (k->serial != p->serial) {
        const uint8_t *ctl, *code;
        uint8_t h[32];
        k->serial = p->serial, k->yes = 0;
        if (find_stage(p, stage, &ctl, &code)) {
            uint64_t is = 0;
            nvn2_program_key(ctl, code, h);
            for (int i = 0; i < 8; i++) is = is << 8 | h[i];
            for (int i = 0; i < n; i++) k->yes |= is == key[i];
        }
    }
    return k->yes;
}

// Whether p's vertex program is the one that turns a picture round: a full-screen triangle with 1 - u (1.9.0, by its code;
// of the game's programs without a buffer one more has that, with 1 - v besides).
static int turns_round(const prog_t *p) {
    static const uint64_t key[] = {0x3d5affd6f4ac5abcull};
    static Known known[KNOWN];   // the replay thread's
    return prog_is(known, p, NVN_STAGE_VS, key, 1);
}

// 1.9.0: of the game's 11 605 programs those that look up the surroundings (a cube array) and also find the bed under the
// surface from the depth: the water of the lakes and the sea, and eleven smaller ones built like it (23/12/2026).
int vk_st_mirrors(const prog_t *p) {
    static const uint64_t key[] = {
        0x03ebc5f63bb92e7full, 0x0a8cdc17017f3486ull, 0x3995333b00b365bbull, 0x52bfdb19d252a3a4ull,
        0x5610cdcd807264dbull, 0x6139bbc0d33a680aull, 0x84db79ff3931125aull, 0xb614615907d68d97ull,
        0xdadd1b0877873c37ull, 0xf4a703d1aedccd7bull, 0xf8aa977d1a9194c6ull, 0xfc8335cfb487d253ull,
    };
    static _Thread_local Known known[KNOWN];
    return prog_is(known, p, NVN_STAGE_FS, key, sizeof key / sizeof *key);
}

// Our recordings: OP_BEGIN, then ops, the last a jump into the game's. Returns the handle.
static uint64_t *own_at;
static uint64_t own_begin(void) {
    uint64_t h = (uint64_t)(uintptr_t)own_at;
    *(op_hdr *)(void *)own_at++ = (op_hdr){OP_BEGIN, sizeof(op_hdr)};
    return h;
}
static void own_op(uint32_t op, const void *payload, uint32_t size) {
    *(op_hdr *)(void *)own_at++ = (op_hdr){op, (uint32_t)sizeof(op_hdr) + size};
    if (size) memcpy(own_at, payload, size), own_at += size / 8;
}
static void own_jump(const op_hdr *to) {
    p_jump j = {.target = (uint64_t)(uintptr_t)to};
    own_op(OP_JUMP, &j, sizeof j);
}

// A race's soft shadows: 1024 records, 40 in use, drawn by two draws a view (1.9.0, 23/12/2026).
static void note_boxes(const p_bind_buf *b, int cam) {
    if (!b->addr || b->size % ST_BOX_BYTES || b->size < 16 * ST_BOX_BYTES || b->size > 256u << 10 || cam < 0) return;
    for (int i = 0; i < S.nbox; i++)
        if (S.box[i].addr == b->addr && S.box[i].size == b->size) return;
    if (S.nbox < BOXES) S.box[S.nbox++] = (Boxes){b->addr, b->size, cam};
}

int vk_st_buffer(int i, uint64_t *addr, uint64_t *size) {
    if (i >= S.nbox) return 0;
    *addr = S.box[i].addr, *size = S.box[i].size;
    return 1;
}

int vk_st_holds(uint64_t addr, uint64_t size) {
    for (int i = 0; i < S.nbox; i++)
        if (S.box[i].addr == addr && S.box[i].size == size) return 1;
    return 0;
}

// The frame has one picture. canvas: in VR, where it is one of the game's own cameras, for the headset's screen. The images stay
// then: made again at each cut, in the middle of a load, there was no memory left for them (the 660M, 26/12/2026)
static void one_eye(const tex_t *canvas) {
    vk_st_hud_plan_begin(), S.nbox = S.nview = 0;
    if (canvas) vk_st_pic_gone(canvas);
    if (!S.on) return;
    S.on = 0, vk_tmp_one_eye();
    if (!canvas) vk_st_pics_drop(), vk_st_hud_drop();
}

// The scene's camera says which of the player's heads the frame was simulated for. The uniform snapshot is not made yet, but
// it copies this same memory right after the plan.
static float head_eyes(const tex_t *canvas) {
    StCam c;
    const VkTexImage *to = canvas ? vk_texture_get(canvas) : NULL;
    if (!to) return 0;
    for (int i = 0; i < S.ncam; i++) {
        if (!S.cam[i].main || !st_cam_read((const float *)(uintptr_t)S.cam[i].addr, &c)) continue;
        const float eye[3] = {c.m[0].iv[0][3], c.m[0].iv[1][3], c.m[0].iv[2][3]};
        const float look[3] = {-c.m[0].iv[0][2], -c.m[0].iv[1][2], -c.m[0].iv[2][2]};
        return vr_head_drawn(to->image, __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1, eye, look, 1 / c.m[0].p[1][1]);
    }
    return 0;
}

// Whether the submission is drawn from two eyes. scene: it has a scene; last: its last colour target. A frame has submissions
// without the scene, and they may come after it: only a scene seen by another camera of the game's ends the headset's two pictures
static int two_eyes(int mode, int scene, const tex_t *last) {
    if (!scene) {
        if (last) vk_st_pic_gone(last);
        return 0;
    }
    if (mode == VK_ST_VR && !(S.head = head_eyes(last))) return one_eye(last), 0;
    return S.on = 1;
}

// Whether the scene begins at a pass with sz pixels of depth, after nview views of area pixels each. The largest pass is the
// scene's: what came before it is smaller (probes, menus' models). But in split screen each player's view is a part of the
// picture, and what goes over them all is larger: the effects of an item in use, with a player's camera and a depth target
// as large as the picture. The right eye began there, and was black but for them (#1564). Three players leave a quarter free.
static int scene_begins(uint64_t sz, uint64_t area, int nview) {
    if (sz <= area || sz < 320 * 180) return 0;
    return nview < 2 || (uint64_t)nview * area * 10 < sz * 7;
}

const uint64_t *vk_st_plan(const VkExec *ex, const uint64_t *handles, int *n) {
    S.planned = 0, S.first = S.start = NULL, S.canvas = NULL, S.nsnap = 0, S.nview = 0, S.nbox = 0;
    if (!*n) return handles;
    const int mode = vk_st_mode();
    S.head = 0;
    if (!mode) return one_eye(NULL), handles;
    vk_st_hud_plan_begin();
    for (int i = 0; i < *n; i++)
        if (!handles[i]) return handles;   // (vk_exec_record names it)
    const p_set_rt *rt = &ex->rt;
    const prog_t *prog = ex->prog;
    const p_bind_buf *cam = &ex->ubo[NVN_STAGE_VS][CAM_SLOT], *rec = &ex->ssbo[NVN_STAGE_VS][0], *cs = ex->ubo[NVN_STAGE_CS];
    p_bind_buf csb[3] = {cs[0], cs[1], cs[2]};
    VkExecPos p = {0, 0, nvn_op_first(handles[0]), {0}}, start = {0};
    const void *rt_at = NULL, *start_at = NULL;
    int begun = 0;
    const tex_t *start_depth = NULL, *last = NULL;
    const p_viewports *vp = NULL;
    uint64_t area = 0;
    int fresh = 0, cur = -1, mirrored = 0;   // fresh: no draw since the last OP_SET_RT; cur: the camera last drawn with
    while (vk_exec_settle(&p, handles, *n)) {
        const op_hdr *h = p.h;
        const void *a = nvn_op_payload(h);
        switch (h->op) {
        case OP_SET_RT:
            rt = rt_at = a, fresh = 1;
            vk_st_hud_plan_rt(rt);
            if (!begun++) start = p;
            if (rt->n && rt->color[0]) last = rt->color[0];
            break;
        case OP_BIND_PROGRAM: {
            const p_bind_program *b = a;
            prog = b->prog;
            break;
        }
        case OP_BIND_UBO: {
            const p_bind_buf *b = a;
            if (b->stage == NVN_STAGE_VS && b->index == CAM_SLOT) cam = b;
            else if (b->stage == NVN_STAGE_CS && (uint32_t)b->index < 3) csb[b->index] = *b;
            break;
        }
        case OP_BIND_SSBO: {
            const p_bind_buf *b = a;
            if (b->stage == NVN_STAGE_VS && b->index == 0) rec = b;
            break;
        }
        case OP_VIEWPORTS: {
            const p_viewports *v = a;
            if (v->first == 0 && v->n) vp = v;
            break;
        }
        case OP_DISPATCH: case OP_DISPATCH_IND:
            if (start_depth && csb[0].size == 0x8000 && csb[1].size == 0xc000 && csb[2].size == 0x80 && S.ncl < CLUSTERS)
                S.cl[S.ncl++] = (Cluster){csb[0].addr, csb[1].addr, csb[2].addr, cur < 0 ? 0 : cur};
            break;
        default:
            if (!is_draw(h->op)) break;
            if (start_depth && !mirrored && ((h->op == OP_DRAW && ((const p_draw *)a)->count <= 6) ||
                                             (h->op == OP_DRAW_IDX && ((const p_draw_idx *)a)->count <= 6))) mirrored = turns_round(prog);
            if (cam->size != ST_CAM_BYTES) break;
            if (fresh && scene_depth(rt->depth)) {
                uint64_t sz = (uint64_t)rt->depth->d.width * rt->depth->d.height;
                if (scene_begins(sz, area, S.nview))
                    area = sz, start_at = rt_at, start_depth = rt->depth, S.ncam = S.ncl = S.nview = S.nbox = 0;
            }
            fresh = 0;
            if (!start_depth) break;
            note_boxes(rec, cur);
            if (cur < 0 || cur >= S.ncam || S.cam[cur].addr != cam->addr) {
                for (cur = 0; cur < S.ncam && S.cam[cur].addr != cam->addr; cur++) {}
                if (cur == S.ncam) {
                    if (S.ncam == CAMS) { cur = -1; break; }
                    S.cam[S.ncam].addr = cam->addr, S.cam[S.ncam].view = 0, S.cam[S.ncam++].main = 0;
                }
            }
            if (!S.cam[cur].main && scene_depth(rt->depth) && rt->depth->d.width == start_depth->d.width &&
                rt->depth->d.height == start_depth->d.height) {   // (in split screen each player's scene has a target of its own)
                int v = 0;
                while (v < S.nview && S.view[v].depth != rt->depth) v++;
                if (v == VK_ST_VIEWS) v--;
                else if (v == S.nview) {
                    S.view[S.nview++] = (VkStView){.depth = rt->depth};
                    if (vp) memcpy(S.view[v].rect, vp->v[0], sizeof S.view[v].rect);
                }
                S.cam[cur].main = 1, S.cam[cur].view = v;
            }
        }
        p.h = nvn_op_next(h);
    }
    if (!two_eyes(mode, start_depth != NULL, last)) return handles;
    if (mirrored != S.mirrored) rt_log("vk_stereo: the picture is %s", mirrored ? "mirrored: the eyes change places" : "no longer mirrored");
    S.mirrored = mirrored;
    S.canvas = last, S.first = nvn_op_payload(start.h), S.start = start_at;
    vk_st_hud_plan_end(last);
    int need = *n - start.hi + *n + start.depth + 1, k = 0;
    if (S.chandles < need && !(S.handles = realloc(S.handles, sizeof *S.handles * (size_t)(S.chandles = need + 64))))
        rt_fatal("vk_stereo: out of memory");
    memcpy(S.handles, handles, sizeof *handles * (size_t)*n), k = *n;
    own_at = S.rec;
    S.handles[k++] = own_begin();
    p_queue q = {.id = VK_ST_QUEUE};
    own_op(OP_QUEUE, &q, sizeof q);
    own_op(OP_STEREO, NULL, 0);
    own_jump(start.h);
    for (int d = start.depth; d-- > 0;) S.handles[k++] = own_begin(), own_jump(start.ret[d]);
    for (int i = start.hi + 1; i < *n; i++) S.handles[k++] = handles[i];
    *n = k;
    S.planned = 1;
    static uint32_t told;   // the size last logged
    S.frames++;
    if (told != start_depth->d.width && (told = start_depth->d.width))
        rt_log("vk_stereo: a scene of %ux%u with %d cameras", start_depth->d.width, start_depth->d.height, S.ncam);
    return S.handles;
}

int vk_st_planned(void) { return S.planned; }

// ---- the two eyes in the replay state

int vk_st_begins(VkExec *w, const VkExecQueues *t, const void *a) {
    if (!S.planned || (a != S.start && a != S.first)) return 0;
    if (a == S.first) {
        if (t && !w->eye) {
            int i = 0;
            while (i < S.nsnap && S.snap[i].of != t) i++;
            if (i == 2) rt_fatal("vk_stereo: more than two walks of a submission");
            if (i == S.nsnap) S.nsnap++, S.snap[i].of = t, S.snap[i].ex = *w, S.snap[i].q = *t;
        }
        vk_st_note_begin(w, t && !w->eye);
    }
    if (a != S.start) return 0;
    w->eye_ahead = 0;
    if (w->eye) return 0;
    vk_st_note_start(w);
    w->eye = 1, w->hud = 0, w->dirty = VK_EXEC_DIRTY_ALL;
    return 1;
}

// What is nearer than the camera's near distance is cut away. The game keeps its camera far enough from walls for that to
// stay outside the picture, but an eye beside it sees the cut at its outer edge: a gap beside a wall the kart drives
// along (17 of 3840 columns at 300 %, 23/12/2026). So an eye's solid draws, and those that shade what these left in the
// depth buffer, are not cut; what lies that near has the near distance's depth. What has a depth offset is cut as in 2D:
// the offset grows with the triangle's slope, and that of a triangle going on past the eye came out so steep that a road's
// painted line lay over the kart on it (Free Roam, NVIDIA, 24/12/2026). Such things lie on others, which are not cut.
int vk_st_keeps_near(const VkPipeState *s) {
    return S.near_on && s->depth_fmt && s->ds.dt && (s->ds.dw || s->ds.df == NVN_DEPTH_FUNC_EQUAL) && !s->poly.offset_en;
}

void vk_st_right_eye(VkExec *w, VkExecQueues *t) {
    vk_st_decide(w);
    for (int i = 0; i < S.nsnap; i++) {
        if (S.snap[i].of != t) continue;
        *w = S.snap[i].ex, *t = S.snap[i].q;
        w->eye = 2, w->eye_ahead = 1, w->hud = 0;
        return;
    }
    rt_fatal("vk_stereo: the right eye before the left one");
}

// The right eye's op is left out: what the game reads back is the left eye's, and vk_stereo_dep.c says what else is.
int vk_st_skips(const VkExec *ex, uint32_t op) {
    switch (op) {
    case OP_COPY_T2B: case OP_SIGNAL_EVENT: case OP_REPORT_COUNTER: case OP_RESET_COUNTER: return 1;
    case OP_DRAW: case OP_DRAW_IDX: case OP_DRAW_IDX_IND: case OP_DRAW_MESH: case OP_CLEAR_COLOR: case OP_CLEAR_DS:
    case OP_DISPATCH: case OP_DISPATCH_IND:
    case OP_COPY_B2B: case OP_COPY_B2T: case OP_COPY_T2T: case OP_CLEAR_TEX: case OP_CLEAR_BUF: return !vk_st_repeats(ex);
    default: return 0;
    }
}

void vk_st_left_done(VkExec *ex) {
    if (S.canvas) vk_st_pic_copy(ex, S.canvas, 0);
    if (cfg_bool("MKW_STEREO_AUTO")) vk_st_measure(ex, S.view, S.nview, S.frames);
}

void vk_st_end(VkExec *ex) {
    if (S.planned && S.canvas && ex->eye == 2) vk_st_pic_copy(ex, S.canvas, 1);
    ex->eye = ex->eye_ahead = ex->hud = 0, vk_st_eye = 0;
}

int vk_st_hit(uint64_t addr, uint64_t n) {
    int lo = 0, hi = S.all.n;
    while (lo < hi) {
        int m = (lo + hi) / 2;
        if (S.all.h[m].addr < addr) lo = m + 1;
        else hi = m;
    }
    for (; lo < S.all.n && S.all.h[lo].addr < addr + n; lo++)
        if (!S.all.h[lo].pos) return 1;
    return 0;
}

// ---- the eyes' uniform blocks

static const uint8_t *(*host_of)(uint64_t addr, uint64_t n);   // vk_st_scan_begin's, for the submission

void vk_st_scan_begin(const uint8_t *(*at)(uint64_t addr, uint64_t n)) {
    host_of = at;
    st_pats_reset(&S.pats);
    for (int k = 0; k < VK_ST_SLICES; k++) S.hits[k].n = 0;
    S.all.n = 0, S.boxes = 0;
    float scale = (float)cfg_int("MKW_STEREO_CONVERGENCE") / 100, ease[VK_ST_VIEWS];
    StRig eyes[VK_ST_VIEWS];
    int stepped = 0, follow = cfg_bool("MKW_STEREO_AUTO");
    uint64_t now = plat_now_ns();
    float dt = fminf((float)(now - S.conv_ns) * 1e-9f, 0.1f);
    S.conv_ns = now;
    static int near_knob = -1;   // MKW_STEREO_NEAR=0: solid things are cut at the camera's near distance, as in 2D
    if (near_knob < 0) near_knob = rt_knob("STEREO_NEAR", "1");
    S.near_on = cfg_int("MKW_STEREO_STRENGTH") > 0 && RT_KNOB_ON(near_knob) && vk_pipeline_clamp_dynamic() &&
                !(fpcam_near() > 0);   // (from the driver's seat what is that near is the driver's own head)
    for (int i = 0; i < VK_ST_VIEWS; i++) eyes[i] = rig(CONVERGENCE * scale, 1), ease[i] = 1;
    for (int i = 0; i < S.ncam; i++) {
        const uint8_t *b = at(S.cam[i].addr, ST_CAM_BYTES);
        S.ok[i] = b && st_cam_read((const float *)(const void *)b, &S.c[i]);
        int v = S.cam[i].view;
        if (!S.ok[i] || !S.cam[i].main || stepped >> v & 1) continue;
        stepped |= 1 << v;
        S.view[v].proj[0] = S.c[i].m[0].p[2][2], S.view[v].proj[1] = S.c[i].m[0].p[2][3];
        if (!follow) continue;
        uint64_t at = 0;
        const uint32_t *bin = vk_st_measured(v, &at);
        float plane = st_auto_step(&S.conv[v], &S.c[i], S.frames, dt, bin, at, CONVERGENCE) * scale;
        eyes[v] = rig(plane, S.conv[v].fill), ease[v] = S.conv[v].ease;
    }
    for (int v = 0; v < VK_ST_VIEWS; v++)
        if (!(stepped >> v & 1) || !follow) S.conv[v].seen = 0;
    S.conv0 = eyes[0].conv;
    static int say = -1;
    if (say < 0) say = cfg_get("MKW_STEREO_LOG") && atoi(cfg_get("MKW_STEREO_LOG"));
    for (int v = 0; say && v < S.nview; v++) {
        uint64_t at = 0;
        const uint32_t *bin = vk_st_measured(v, &at);
        rt_log("vk_stereo: frame %llu view %d convergence %.2f far %.4f plane %.2f goal %.2f fill %.2f shown %.2f cut %llu, measured %.2f of frame %llu, scene "
               "%.0f %.0f %.0fx%.0f", (unsigned long long)S.frames, v, eyes[v].conv, eyes[v].far_, exp2f(S.conv[v].conv),
               exp2f(S.conv[v].goal), S.conv[v].fill, ease[v],
               (unsigned long long)S.conv[v].cut, bin ? st_auto_distance(bin) : 0, (unsigned long long)at, S.view[v].rect[0],
               S.view[v].rect[1], S.view[v].rect[2], S.view[v].rect[3]);
    }
    for (int i = 0; i < S.ncam; i++) {
        if (!S.ok[i]) continue;
        int v = S.cam[i].main ? S.cam[i].view : -1;
        for (int j = 0; j < S.ncam && v < 0; j++)   // the same view with other planes (a half-size pass)
            if (S.ok[j] && S.cam[j].main && !memcmp(S.c[i].m[0].v, S.c[j].m[0].v, sizeof S.c[i].m[0].v)) v = S.cam[j].view;
        if (v < 0) { S.ok[i] = 0; continue; }
        for (int k = 0; k < 2; k++)   // a headset's eyes look straight ahead side by side: nothing is shifted
            S.e[i][k] = S.head > 0 ? (StEye){k != S.mirrored ? S.head : -S.head, 0}
                                   : st_eye(&S.c[i], S.mirrored ? 2 - k : k + 1, eyes[v].far_ * ease[v], eyes[v].conv);
        int same = 0;
        for (int j = 0; j < i && !same; j++) same = S.ok[j] && !memcmp(&S.c[i], &S.c[j], sizeof S.c[i]);
        if (!same) st_pats_add(&S.pats, &S.c[i], S.e[i]);
    }
    int m = 0;
    for (int i = 0; i < S.ncl; i++) {   // the blocks are the light clusters' when the grid's size says so
        const float *g = (const float *)(const void *)at(S.cl[i].grid, 0x80);
        if (g && g[4] == 32 && g[5] == 18 && g[6] == 32 && S.cl[i].cam < S.ncam && S.ok[S.cl[i].cam]) S.cl[m++] = S.cl[i];
    }
    S.ncl = m;
}

typedef struct { HitVec *v; const uint8_t *host; uint64_t addr; uint8_t *eye[2]; } ScanCtx;

static void hit_add(HitVec *v, uint64_t addr, uint64_t n, int pos) {
    if (v->n == v->cap && !(v->h = realloc(v->h, sizeof *v->h * (size_t)(v->cap = v->cap ? v->cap * 2 : 256))))
        rt_fatal("vk_stereo: out of memory");
    v->h[v->n++] = (Hit){addr, n, pos};
}

static void on_hit(void *ctx, uint32_t row, const float add[2][4], int pos) {
    ScanCtx *c = ctx;
    float r[4];
    memcpy(r, c->host + 16ull * row, 16);
    for (int e = 0; e < 2; e++) {
        float o[4];
        for (int j = 0; j < 4; j++) o[j] = r[j] + add[e][j];
        memcpy(c->eye[e] + 16ull * row, o, 16);
    }
    hit_add(c->v, c->addr + 16ull * row, 16, pos);
}

// The view-space lights of the clustering dispatch: point lights of 2 rows [x y z radius], spot lights of 6.
static void lights(ScanCtx *c, uint64_t n, uint64_t block, uint64_t size, uint32_t stride, const StEye e[2]) {
    if (block < c->addr || block + size > c->addr + n) return;
    uint64_t at = block - c->addr;
    for (uint64_t o = at; o + 16 * stride <= at + size; o += 16 * stride) {
        float r[4];
        memcpy(r, c->host + o, 16);
        if (r[3] == 0) continue;
        for (int k = 0; k < 2; k++) {
            float x = r[0] - e[k].d;
            memcpy(c->eye[k] + o, &x, 4);
        }
    }
    hit_add(c->v, block, size, 0);
}

void vk_st_scan(int slice, const uint8_t *host, uint64_t addr, uint64_t n, uint8_t *left, uint8_t *right) {
    memcpy(left, host, n), memcpy(right, host, n);
    ScanCtx c = {&S.hits[slice], host, addr, {left, right}};
    st_scan(&S.pats, host, n, on_hit, &c);
    for (int i = 0; i < S.ncl; i++) {
        const Cluster *l = &S.cl[i];
        const StEye *e = S.e[l->cam];
        lights(&c, n, l->points, 0x8000, 2, e), lights(&c, n, l->spots, 0xc000, 6, e);
        if (l->grid >= addr && l->grid + 0x80 <= addr + n) {   // row 4: the picture's offset at a distance of 1
            uint64_t o = l->grid - addr + 64;
            float x;
            memcpy(&x, host + o, 4);
            for (int k = 0; k < 2; k++) {
                float y = x - e[k].k / S.c[l->cam].m[0].p[0][0];
                memcpy(c.eye[k] + o, &y, 4);
            }
            hit_add(c.v, addr + o, 16, 0);
        }
    }
    for (int i = 0; i < S.nbox; i++) {
        const Boxes *b = &S.box[i];
        if (b->addr < addr || b->addr + b->size > addr + n) continue;
        uint64_t o = b->addr - addr;
        ScanCtx at = {c.v, host + o, b->addr, {left + o, right + o}};
        if (S.ok[b->cam])
            __atomic_fetch_add(&S.boxes, st_boxes(&S.c[b->cam], S.e[b->cam], host + o, b->size, on_hit, &at), __ATOMIC_RELAXED);
    }
}

static void on_row(void *ctx, uint32_t row, const float add[2][4], int pos) {
    (void)pos;
    float *f = (float *)ctx + 4 * (size_t)row;
    for (int i = 0; i < 4; i++) f[i] += add[vk_st_eye - 1][i];
}

void vk_st_rows(const uint8_t *host, uint64_t n, uint8_t *out) {
    memcpy(out, host, n);
    if (vk_st_eye) st_scan(&S.pats, host, n, on_row, out);
}

// The parallax the far distance may have for the eyes that look into water (st_mirror_eye). How alike the eyes see near water
// (the median correlation of 48-pixel patches of 1280, a lake at a strength of 100, 23/12/2026): 0.70 from their own places,
// 0.82 at 0.016, 0.89 here, 0.92 at 0, where the mirrored sky lies on the surface like paint.
#define MIRROR_MOST 0.008f

typedef struct { float *at; int eye; } RowsOf;
static void on_eye_row(void *ctx, uint32_t row, const float add[2][4], int pos) {
    (void)pos;
    const RowsOf *o = ctx;
    for (int i = 0; i < 4; i++) o->at[4 * (size_t)row + i] += add[o->eye][i];
}

int vk_st_mirror_block(int i, uint64_t *addr, float left[ST_CAM_BYTES / 4], float right[ST_CAM_BYTES / 4]) {
    static int knob = -1;   // MKW_STEREO_MIRROR=0: water mirrors from the eyes' own places
    if (knob < 0) knob = rt_knob("STEREO_MIRROR", "1");
    for (int c = 0; RT_KNOB_ON(knob) && c < S.ncam; c++) {
        if (!S.ok[c] || !S.cam[c].main || i--) continue;
        const uint8_t *host = host_of(S.cam[c].addr, ST_CAM_BYTES);
        if (!host) return 0;
        for (int k = 0; k < 2; k++) {
            RowsOf o = {k ? right : left, k};
            memcpy(o.at, host, ST_CAM_BYTES);
            st_scan(&S.pats, host, ST_CAM_BYTES, on_eye_row, &o);
            st_mirror_eye(&S.c[c], S.e[c][k], MIRROR_MOST, o.at);
        }
        *addr = S.cam[c].addr;
        return 1;
    }
    return 0;
}

static int hit_cmp(const void *a, const void *b) {
    uint64_t x = ((const Hit *)a)->addr, y = ((const Hit *)b)->addr;
    return x < y ? -1 : x > y;
}

void vk_st_scan_end(int slices) {
    for (int k = 0; k < slices; k++)
        for (int i = 0; i < S.hits[k].n; i++) hit_add(&S.all, S.hits[k].h[i].addr, S.hits[k].h[i].n, S.hits[k].h[i].pos);
    qsort(S.all.h, (size_t)S.all.n, sizeof *S.all.h, hit_cmp);
    if (S.frames != S.seen && (S.frames <= 3 || S.frames % 3600 == 0)) {
        int use = 0;
        for (int i = 0; i < S.ncam; i++) use += S.ok[i];
        rt_log("vk_stereo: %d of %d cameras for the eyes, %d patterns, %d rows changed, %d light cluster "
               "dispatches, %d soft shadows; eyes %.3f apart, convergence %.2f",
               use, S.ncam, S.pats.n, S.all.n, S.ncl, S.boxes, S.ncam ? S.e[0][1].d - S.e[0][0].d : 0.0f, S.conv0);
    }
    S.seen = S.frames;
}
