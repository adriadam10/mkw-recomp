// Stereoscopic 3D: what of the frame the right eye does again. The right eye's walk goes through the submission from its
// first render target; the camera's passes are drawn again, and of the rest (shadow maps, probes, simulations, light
// clusters) only what that eye would not find as the left eye had it: because it depends on the eye, or because the left
// eye's walk has written something else there since. In split screen every player's passes use the same memory, one after
// the other, so player 1's right eye needs its shadow maps and probes once more; with one view it needs none of them.
//
// The left eye's walk notes each pass, dispatch and copy (a node) with the storage it reads and writes; vk_st_decide then
// marks the nodes to repeat. The same ops make the same nodes in every walk, so a node's number names it in the chunks.
#include <stdlib.h>
#include <string.h>

#include "gfx.h"
#include "host.h"
#include "vk_draw_internal.h"
#include "platform/platform.h"
#include "vk_stereo.h"

enum { IDS = 8192, SLOTS = 4 * IDS, NODES = 4096, REFS = 32768 };
// Frames an unused storage stays known; driving through a course brings 20 to 57 new ones a frame. A power of two: halved
// down to 2, which is what the last frame used.
enum { KEEP = 128 };
enum { PASS, DISPATCH, COPY };
enum { READ = 1, MAYBE = 2, WRITE = 4 };   // MAYBE: a target's or storage's old content may count
enum { SHARED, CAMERA, INPUT, OUTPUT, GONE, ASKED, STATE };   // why a node is (not) done again
// What of the last frame's a node works on that is gone by the end of the left eye. STEP: it carries its own storage on
// (a simulation), a second time would be a step too many. LATE: it only reads a buffer another node renews later: again,
// it reads this frame's. That is the list of what a view shows (trees, by who was hidden): Free Roam's map is a second
// view in the same memory, and without this the right eye drew the map's trees in the scene (DK Spaceport, 22/12/2026).
enum { STEP = 1, LATE = 2 };

typedef struct { uint64_t lo, hi, key; int own, buf; } Range;   // own: an image with memory of its own, not the address's
typedef struct { uint16_t id; uint8_t how; uint32_t sub; } Ref;   // sub: the view's level and layer
typedef struct { uint8_t kind, hit, drawn; uint32_t ref, nref; uint64_t wrote; const void *who; } Node;
typedef struct { int node; uint32_t sub; } Writer;

static struct {
    const VkExec *by;   // whose walk notes
    int n, nref, start, decided;
    Node node[NODES];
    Ref ref[REFS];
    uint8_t why[NODES], old[NODES];   // old: 0, STEP or LATE
    Range id[IDS];                    // storage the GPU writes, in this frame or one of the last
    uint32_t used_at[IDS], frame;     // the last frame that used it
    uint16_t slot[SLOTS];             // hash of id[], 0 empty
    int nid;
    // vk_st_decide's
    Writer w[REFS];
    int wat[IDS + 1], used[IDS], nused, ovat[IDS + 1], *ov, cov;   // each id's writers in order; the used ids it overlaps
    uint8_t seen[IDS], dirty[IDS];
} D;

// ---- the storage

// add: 0 no, 1 a buffer, else an image: 2 in the address's memory, 3 with its own.
static uint32_t slot_of(uint64_t key, uint64_t addr) {   // where it is, or the empty slot for it
    uint32_t h = (uint32_t)(key * 0xbf58476d1ce4e5b9ull >> 40) % SLOTS;
    for (; D.slot[h]; h = (h + 1) % SLOTS) {
        const Range *r = &D.id[D.slot[h] - 1];
        if (r->key == key && r->lo == addr) break;
    }
    return h;
}

static int id_of(uint64_t key, uint64_t addr, uint64_t size, int add) {
    key ^= addr * 0x9e3779b97f4a7c15ull ^ size;
    key ^= key >> 29;
    uint32_t h = slot_of(key, addr);
    if (D.slot[h]) return D.used_at[D.slot[h] - 1] = D.frame, D.slot[h] - 1;
    if (!add || D.nid == IDS || !addr || !size) return -1;
    D.id[D.nid] = (Range){addr, addr + size, key, add == 3, add == 1}, D.used_at[D.nid] = D.frame;
    D.slot[h] = (uint16_t)++D.nid;
    return D.nid - 1;
}

// Between two frames: room for a frame's new storage. What was used lately stays known, because a frame that reads
// something before it writes it (last frame's picture) is told from one that reads what nothing writes only by that.
static void forget(void) {
    for (uint32_t keep = KEEP; D.nid > IDS / 2; keep /= 2) {
        int n = 0;
        for (int i = 0; i < D.nid; i++)
            if (D.frame - D.used_at[i] < keep) D.id[n] = D.id[i], D.used_at[n++] = D.used_at[i];
        D.nid = n;
        memset(D.slot, 0, sizeof D.slot);
        for (int i = 0; i < n; i++) D.slot[slot_of(D.id[i].key, D.id[i].lo)] = (uint16_t)(i + 1);
    }
}

static void ref_add(uint64_t key, uint64_t addr, uint64_t size, uint32_t sub, int how, int add) {
    int id = id_of(key, addr, size, add);
    if (id < 0 || D.nref == REFS) return;
    Node *n = &D.node[D.n - 1];
    if (how & WRITE) n->wrote += size;
    for (uint32_t i = n->ref; i < n->ref + n->nref; i++)
        if (D.ref[i].id == id && D.ref[i].sub == sub) { D.ref[i].how |= (uint8_t)how; return; }
    D.ref[D.nref++] = (Ref){(uint16_t)id, (uint8_t)how, sub}, n->nref++;
}

// The image is asked for only when its storage is new here.
static int new_image(const VkTexStorage *s, int how, const tex_t *t, int slot) {
    if (!(how & WRITE)) return 0;
    if (id_of(s->key, s->addr, s->size, 0) >= 0) return 2;
    const VkTexImage *im = t ? vk_texture_get(t) : vk_texture_by_id(slot, NULL, NULL);
    return im && !im->bound ? 3 : 2;
}

static void ref_tex(const tex_t *t, const view_t *v, int how) {
    VkTexStorage s;
    if (t && vk_texture_storage(t, v, &s)) ref_add(s.key, s.addr, s.size, s.sub, how, new_image(&s, how, t, 0));
}

static void ref_slot(uint64_t handle, int how) {
    VkTexStorage s;
    int slot = (int)(handle & 0xfffff);
    if (handle && vk_texture_slot_storage(slot, &s)) ref_add(s.key, s.addr, s.size, s.sub, how, new_image(&s, how, NULL, slot));
}

static void ref_buf(uint64_t addr, uint64_t size, int how) { ref_add(1, addr, size, 0, how, how & WRITE ? 1 : 0); }

// ---- the notes

// Which of a compute program's storage buffers and images it loads from: the shader's own reflection says only what it
// writes. From its SPIR-V, once per program: bit b for binding b of the pair (buffer or image) it declares.
static uint64_t loads(const GfxShader *s) {
    static struct { const GfxShader *s; uint64_t bits; } known[1024];
    uint32_t h = (uint32_t)((uintptr_t)s >> 4) % 1024;
    uint64_t n = 0;
    for (int i = 0; i < 1024 && known[h].s; i++, h = (h + 1) % 1024)
        if (known[h].s == s) return known[h].bits;
    const uint32_t *w = gfx_shader_spirv(s, &n);
    uint64_t bits = 0;
    uint32_t bound = w && n > 5 ? w[3] : 0;
    uint32_t *root = bound && bound < 1u << 20 ? calloc(bound * 2, sizeof *root) : NULL;   // the variable an id comes from
    if (!root) return ~0ull;
    uint32_t *bind = root + bound;   // a variable's binding + 1
#define ROOT(i) ((i) < bound ? root[i] : 0)
    for (uint64_t at = 5; at < n && w[at] >> 16; at += w[at] >> 16) {
        const uint32_t *o = w + at, len = o[0] >> 16, op = o[0] & 0xffff;
        if (at + len > n) break;
        uint32_t from = 0;
        if (op == 71 && len == 4 && o[2] == 33 && o[1] < bound) bind[o[1]] = o[3] + 1;   // OpDecorate Binding
        else if (op == 59 && o[2] < bound && (o[3] == 12 || o[3] == 2 || o[3] == 0)) root[o[2]] = o[2];   // OpVariable
        else if ((op == 65 || op == 66 || op == 83) && o[2] < bound) root[o[2]] = ROOT(o[3]);   // access chains, copies
        else if (op == 61 && o[2] < bound) root[o[2]] = from = ROOT(o[3]);   // OpLoad: of data, or of an image to use
        else if (op == 98 || (op >= 229 && op <= 242)) from = ROOT(o[3]) | 1u << 31;   // OpImageRead, atomics
        else if (op == 57)   // a call: what its arguments point to
            for (uint32_t k = 4; k < len; k++)
                if (ROOT(o[k]) && bind[ROOT(o[k])] && bind[ROOT(o[k])] <= 64) bits |= 1ull << (bind[ROOT(o[k])] - 1);
        uint32_t var = from & ~(1u << 31);
        if (var && bind[var] && bind[var] <= 64) {
            const GfxShaderRes *r;
            int image = 0;
            for (int i = 0, m = gfx_shader_resources(s, GFX_RES_IMG, &r); i < m; i++) image |= r[i].binding == bind[var] - 1;
            if (!image || from >> 31) bits |= 1ull << (bind[var] - 1);
        }
    }
#undef ROOT
    free(root);
    if (!known[h].s) known[h].s = s, known[h].bits = bits;
    return bits;
}


static void shader_refs(VkExec *ex, int st) {
    int present;
    const GfxShader *s = shader_for(ex, st, &present);
    const GfxShaderRes *r;
    if (!s) return;
    uint64_t in = 0;
    if (st == NVN_STAGE_CS) D.node[D.n - 1].who = s, in = loads(s);
#define HOW(r, wr) (!((r).flags & (wr)) ? READ : (r).binding < 64 && in >> (r).binding & 1 ? WRITE | READ : WRITE | MAYBE)
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_TEX, &r); i < n; i++)
        for (int k = 0; k < (r[i].count ? r[i].count : 1); k++)
            if (r[i].slot >= 0 && r[i].slot + k < 128) ref_slot(ex->tex[st][r[i].slot + k], READ);
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_IMG, &r); i < n; i++)
        for (int k = 0; k < (r[i].count ? r[i].count : 1); k++)
            if (r[i].slot >= 0 && r[i].slot + k < 32) ref_slot(ex->img[st][r[i].slot + k], HOW(r[i], 4));
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_SSBO, &r); i < n; i++) {
        p_bind_buf b;
        if (vk_exec_ssbo_at(ex, st, &r[i], &b)) ref_buf(b.addr, b.size, HOW(r[i], 1));
    }
#undef HOW
    if (st != NVN_STAGE_CS) return;
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_UBO, &r); i < n; i++) {
        const p_bind_buf *b = r[i].slot >= 3 && r[i].slot - 3 < 18 ? &ex->ubo[st][r[i].slot - 3] : NULL;
        if (b && b->addr && vk_st_hit(b->addr, b->size)) D.node[D.n - 1].hit = 1;
    }
}

static int covers(const VkExec *ex, const tex_t *t) {   // a clear reaches all of the target
    const p_scissor *s = &ex->scissor;
    return !ex->has_scissor || (s->x <= 0 && s->y <= 0 && s->x + s->w >= (int)t->d.width && s->y + s->h >= (int)t->d.height);
}

static void cleared(VkExec *ex, const tex_t *t) {   // before the pass's first draw: what was in the target does not count
    VkTexStorage s;
    const Node *n = &D.node[D.n - 1];
    if (n->drawn || !t || !covers(ex, t) || !vk_texture_storage(t, NULL, &s)) return;
    int id = id_of(s.key, s.addr, s.size, 0);
    for (uint32_t i = n->ref; i < n->ref + n->nref; i++)
        if (D.ref[i].id == id) D.ref[i].how = WRITE;
}

void vk_st_note_begin(VkExec *ex, int noting) {
    ex->st_node = -1, ex->st_open = 0;
    if (!noting || (D.by && !D.decided && !D.n)) return;   // (a serial head follows the walk that notes, op by op)
    D.frame++;
    forget();
    D.by = ex, D.n = D.nref = D.decided = 0, D.start = NODES;
}

void vk_st_note_start(const VkExec *ex) {
    if (D.by == ex && !D.decided) D.start = D.n;
}

void vk_st_note(VkExec *ex, uint32_t op, const void *a) {
    int kind;
    switch (op) {
    case OP_SET_RT: ex->st_open = 0; return;
    case OP_DRAW: case OP_DRAW_IDX: case OP_DRAW_IDX_IND: case OP_DRAW_MESH: case OP_CLEAR_COLOR: case OP_CLEAR_DS:
        kind = PASS;
        break;
    case OP_DISPATCH: case OP_DISPATCH_IND: kind = DISPATCH; break;
    case OP_COPY_B2B: case OP_COPY_B2T: case OP_COPY_T2T: case OP_CLEAR_TEX: case OP_CLEAR_BUF: kind = COPY; break;
    default: return;
    }
    int open = kind == PASS && ex->st_open;
    if (!open) ex->st_node++;
    ex->st_open = kind == PASS;
    if (ex->eye == 2 || D.by != ex || D.decided || D.n > NODES - 1) return;
    if (!open) {
        D.node[D.n++] = (Node){.kind = (uint8_t)kind, .ref = (uint32_t)D.nref};
        for (int i = 0; kind == PASS && i < ex->rt.n && i < 8; i++)
            ref_tex(ex->rt.color[i], ex->rt.has_cview[i] ? &ex->rt.cview[i] : NULL, WRITE | MAYBE);
        if (kind == PASS) ref_tex(ex->rt.depth, ex->rt.has_dview ? &ex->rt.dview : NULL, WRITE | MAYBE);
    }
    Node *n = &D.node[D.n - 1];
    switch (op) {
    case OP_CLEAR_COLOR: {
        int i = ((const p_clear_color *)a)->index;
        if (i >= 0 && i < ex->rt.n && i < 8) cleared(ex, ex->rt.color[i]);
        return;
    }
    case OP_CLEAR_DS: cleared(ex, ex->rt.depth); return;
    case OP_DISPATCH_IND: ref_buf(((const p_dispatch_ind *)a)->ind, 12, READ);   // fall through
    case OP_DISPATCH: shader_refs(ex, NVN_STAGE_CS); return;
    case OP_COPY_B2B: {
        const p_copy_b2b *c = a;
        ref_buf(c->src, c->size, READ), ref_buf(c->dst, c->size, WRITE);
        return;
    }
    case OP_COPY_B2T: {
        const p_copy_b2t *c = a;
        ref_tex(c->tex, c->has_view ? &c->view : NULL, WRITE | MAYBE);
        return;
    }
    case OP_COPY_T2T: {
        const p_copy_t2t *c = a;
        ref_tex(c->src, c->has_sv ? &c->sv : NULL, READ), ref_tex(c->dst, c->has_dv ? &c->dv : NULL, WRITE | MAYBE);
        return;
    }
    case OP_CLEAR_TEX: {
        const p_clear_tex *c = a;
        ref_tex(c->tex, c->has_view ? &c->view : NULL, WRITE | MAYBE);
        return;
    }
    case OP_CLEAR_BUF: ref_buf(((const p_clear_buf *)a)->addr, ((const p_clear_buf *)a)->size, WRITE); return;
    }
    n->drawn = 1;
    if (ex->eye) return;   // the camera's passes are drawn again whatever they read
    if (ex->pipe.color.blend_en)
        for (uint32_t i = n->ref; i < n->ref + n->nref; i++)
            if (D.ref[i].how & MAYBE) D.ref[i].how |= READ;
    shader_refs(ex, NVN_STAGE_VS), shader_refs(ex, NVN_STAGE_FS);
}

// ---- the answer

static void lists(void) {
    memset(D.seen, 0, (size_t)D.nid), D.nused = 0;
    memset(D.wat, 0, sizeof *D.wat * (size_t)(D.nid + 1));
    for (int i = 0; i < D.nref; i++) {
        int id = D.ref[i].id;
        if (!D.seen[id]) D.seen[id] = 1, D.used[D.nused++] = id;
        D.wat[id + 1] += D.ref[i].how / WRITE;
    }
    for (int i = 0; i < D.nid; i++) D.wat[i + 1] += D.wat[i];
    static int fill[IDS];
    memcpy(fill, D.wat, sizeof *fill * (size_t)D.nid);
    for (int i = 0; i < D.n; i++)
        for (uint32_t k = D.node[i].ref; k < D.node[i].ref + D.node[i].nref; k++)
            if (D.ref[k].how & WRITE) D.w[fill[D.ref[k].id]++] = (Writer){i, D.ref[k].sub};
    int m = 0, u = 0;
    for (int id = 0; id < D.nid; id++) {
        D.ovat[id] = m;
        if (!D.seen[id]) continue;
        if (D.cov < m + D.nused && !(D.ov = realloc(D.ov, sizeof *D.ov * (size_t)(D.cov = (m + D.nused) * 2))))
            rt_fatal("vk_stereo: out of memory");
        for (u = 0; u < D.nused; u++) {
            const Range *a = &D.id[id], *b = &D.id[D.used[u]];
            if (D.used[u] == id || (!a->own && !b->own && a->lo < b->hi && b->lo < a->hi)) D.ov[m++] = D.used[u];
        }
    }
    D.ovat[D.nid] = m;
}

// The last node before n that writes id's storage, -1 for none; same: id itself only.
static int writer_before(int id, int n, int same) {
    int best = -1;
    for (int o = D.ovat[id]; o < D.ovat[id + 1]; o++) {
        if (same && D.ov[o] != id) continue;
        for (int k = D.wat[D.ov[o] + 1]; k-- > D.wat[D.ov[o]];)
            if (D.w[k].node < n) {
                if (D.w[k].node > best) best = D.w[k].node;
                break;
            }
    }
    return best;
}

// A node from n on writes id's storage; sub: not counting other levels and layers of the same texture.
static int written_from(int id, int n, uint32_t sub) {
    for (int o = D.ovat[id]; o < D.ovat[id + 1]; o++)
        for (int k = D.wat[D.ov[o] + 1]; k-- > D.wat[D.ov[o]] && D.w[k].node >= n;)
            if (D.ov[o] != id || D.w[k].sub == sub) return 1;
    return 0;
}

static int ask(int w, int id, uint32_t sub) {   // a repeated node reads what node w wrote: again, if it is gone
    if (D.why[w] || D.old[w] == STEP || !written_from(id, w + 1, sub)) return 0;
    D.why[w] = ASKED;
    return 1;
}

static int back(void) {
    int more = 0;
    for (int i = D.n; i-- > 0;) {
        if (!D.why[i]) continue;
        for (uint32_t r = D.node[i].ref; r < D.node[i].ref + D.node[i].nref; r++) {
            int id = D.ref[r].id, any = 0;
            if (!(D.ref[r].how & (READ | MAYBE))) continue;
            for (int k = D.wat[id + 1]; k-- > D.wat[id];) {   // each level and layer's last writer
                if (D.w[k].node >= i) continue;
                int last = 1;
                for (int j = k + 1; j < D.wat[id + 1] && D.w[j].node < i; j++) last &= D.w[j].sub != D.w[k].sub;
                if (last) any = 1, more |= ask(D.w[k].node, id, D.w[k].sub);
            }
            int w = any || !(D.ref[r].how & READ) ? -1 : writer_before(id, i, 0);
            if (w >= 0) more |= ask(w, id, 0);
        }
    }
    return more;
}

static int forth(void) {
    int more = 0;
    memset(D.dirty, 0, (size_t)D.nid);
    for (int i = 0; i < D.n; i++) {
        const Node *n = &D.node[i];
        const Ref *r = &D.ref[n->ref];
        int in = 0, out = 0;
        for (uint32_t k = 0; k < n->nref; k++) {
            in |= D.dirty[r[k].id] && r[k].how & READ;
            out |= D.dirty[r[k].id] && r[k].how & WRITE;
        }
        // a few numbers measured off the picture (the exposure): one measure for both eyes, or their brightness would differ
        if (!D.why[i] && D.old[i] != STEP && (out || (in && !D.old[i] && n->wrote > 256))) D.why[i] = out ? OUTPUT : INPUT, more = 1;
        for (uint32_t k = 0; D.why[i] && k < n->nref; k++)
            if (r[k].how & WRITE)
                for (int o = D.ovat[r[k].id]; o < D.ovat[r[k].id + 1]; o++) D.dirty[D.ov[o]] = 1;
    }
    return more;
}

void vk_st_decide(const VkExec *ex) {
    if (D.decided) return;
    D.decided = 1;
    if (D.by != ex || D.n > NODES - 1 || D.nref == REFS || D.nid == IDS) {
        D.decided = -1;
        static int told;
        if (!told++)
            rt_log("vk_stereo: the frame was not noted (%d passes and dispatches, %d uses of %d buffers and images%s): only "
                   "the camera's own is drawn again", D.n, D.nref, D.nid, D.by != ex ? ", another walk's" : "");
        return;
    }
    lists();
    memset(D.why, SHARED, (size_t)D.n);
    for (int i = 0; i < D.n; i++) {
        const Node *n = &D.node[i];
        const Ref *r = &D.ref[n->ref];
        int gone = 0;
        D.old[i] = 0;
        for (uint32_t k = 0; k < n->nref; k++) {
            int w = r[k].how & READ ? writer_before(r[k].id, i, 0) : -1;
            if (r[k].how & READ && (w < 0 || D.old[w] == STEP) && written_from(r[k].id, w < 0 ? i : w + 1, r[k].sub)) {
                int late = w < 0 && !(r[k].how & WRITE) && D.id[r[k].id].buf;
                if (!late || !D.old[i]) D.old[i] = late ? LATE : STEP;
            }
            if (r[k].how & WRITE) gone |= written_from(r[k].id, i < D.start ? D.start : i + 1, r[k].sub);
        }
        if (i >= D.start && (n->kind == PASS || (n->hit && n->wrote > 256))) D.why[i] = CAMERA;
        else if (gone && D.old[i] != STEP) D.why[i] = GONE;
    }
    for (int k = 0; k < 16 && forth() | back(); k++) {}
    vk_st_say();
}

int vk_st_repeats(const VkExec *ex) {
    int i = ex->st_node;
    if (D.decided < 0) return ex->eye_ahead ? 0 : ex->st_open;   // (st_open: a pass)
    return i >= 0 && i < D.n && D.why[i];
}

// ---- the log (MKW_TRACE=gfx or perf): each program's answers when new, and the totals when they change
void vk_st_say(void) {
    static const char *const names[] = {"shared by the eyes", "again: the camera's", "again: reads what depends on the eye",
                                        "again: over what depends on the eye", "again: written over since",
                                        "again: another one needs it"};
    static struct { const void *who; uint32_t whys; } said[512];
    static int nsaid, last[2];
    int count[2][3] = {{0}};
    if (!(rt_trace & (RT_TRACE_GFX | RT_TRACE_PERF))) return;
    for (int i = 0; i < D.n; i++) {
        const Node *n = &D.node[i];
        count[D.why[i] != 0][n->kind]++;
        if (!n->who || !(rt_trace & RT_TRACE_GFX)) continue;
        int k = 0;
        while (k < nsaid && said[k].who != n->who) k++;
        if (k == 512) continue;
        if (k == nsaid) said[nsaid++].who = n->who, said[k].whys = 0;
        uint32_t bit = 1u << (D.old[i] && !D.why[i] ? STATE : D.why[i]);
        if (said[k].whys & bit) continue;
        said[k].whys |= bit;
        const uint8_t *q = gfx_shader_key(n->who);
        rt_log("vk_stereo: cs %02x%02x%02x%02x%02x%02x%02x%02x %s%s", q[0], q[1], q[2], q[3], q[4], q[5], q[6], q[7],
               names[D.why[i]], bit == 1u << STATE ? " (it goes on from its last step)" : "");
    }
    static uint64_t said_ns;   // the counts go back and forth between two frames of some scenes
    uint64_t t = plat_now_ns();
    if (said_ns && t - said_ns < 10000000000ull) return;
    int now = count[1][PASS] << 16 | count[1][DISPATCH];
    if (abs(count[1][PASS] - last[0]) > 8 || abs(count[1][DISPATCH] - last[1]) > 8)
        said_ns = t, last[0] = count[1][PASS], last[1] = count[1][DISPATCH],
        rt_log("vk_stereo: the right eye repeats %d of %d passes, %d of %d dispatches, %d of %d copies", now >> 16,
               count[0][PASS] + count[1][PASS], count[1][DISPATCH], count[0][DISPATCH] + count[1][DISPATCH], count[1][COPY],
               count[0][COPY] + count[1][COPY]);
}
