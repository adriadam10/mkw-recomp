"""GPU renders the CPU reads at a fence (runtime/gfx/vk/tex/vk_tex_wb.c, MKW_TEX_WB_PRE), cut from the real source with
the texture table, the fences and the copies scripted: the copy recorded with the submission is what goes to storage, with
no batch and no wait after the fence; a render is copied once however often its submission asks; a copy recorded before a
fence cut may be taken at the cut, one from the submission's end only once all of it is done; with the game a frame ahead
(MKW_FENCE_LATE) a part's copies go with it, the game waits for the last part that holds one and no longer, and for the
whole submission only for a render no part copied; a render made since the copy
is copied anew and the old copy given back once its fence is done; with the switch off all is copied after the fence; and
the rows written for one render are no write of the game's that drops a newer one recorded meanwhile.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_wb.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_wb.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
#define VK_NULL_HANDLE 0
#define RT_TRACE_PERF 1
#define RT_KNOB_ON(m) ((m) == 1)
#define NVN_TEXTURE_TARGET_3D 2
#define rt_fatal(...) (printf(__VA_ARGS__), exit(3))
#define rt_log(...) ((void)0)
typedef int VkCommandBuffer;
typedef struct { int width, height, depth, target; } nvn_texdesc;
typedef struct { int width, height, depth; } NVNcopyRegion;
typedef struct { size_t img; int nz; } Region;
typedef struct { int value, live; } TexRead;
typedef struct { int set_levels, set_layers; uint8_t base_level; uint16_t min_layer; } view_t;
typedef struct { nvn_texdesc d; struct { uint64_t size; } L; } tex_t;
typedef struct Tex {
    tex_t t;
    struct { uint64_t addr; uint32_t levels, layers, drop; } pub;
    uint8_t gpu_dirty;
    uint32_t gpu_gen, gen;   // the storage's writes up to the last render; all of them
    uint64_t gpu_seq, gpu_fence, gpu_pos;
    int image, storage;   // what the GPU rendered last; what the CPU sees
} Tex;
static int vk_hold_on;   // MKW_CAP_LATE, off
static void vk_hold_reads(uint64_t addr, uint64_t fence, uint64_t pos) { (void)addr, (void)fence, (void)pos; }
static Tex tx[2];
static Tex *owned[2] = {&tx[0], &tx[1]};
static int nowned = 2, rt_trace, small_pending = 1, knob, copies, flushes, live;
static PlatMutex owned_lock;
static uint64_t fence_now;
static const char *cfg_get(const char *n) { (void)n; return NULL; }
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return knob; }
static void lock(void) {}
static void unlock(void) {}
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static int vk_texture_small_dirty(void) { return small_pending; }
static uint64_t vk_sync_fence_done(void) { return fence_now; }
static uint64_t game_now;   // the GPU is past the cut of this one (MKW_FENCE_CUT)
static uint64_t vk_sync_game_done(void) { return game_now > fence_now ? game_now : fence_now; }
static uint64_t part_now;    // parts the GPU has done
static uint64_t vk_sync_part_done(void) { return part_now; }
static int vk_sync_part_wait_ns(uint64_t v, uint64_t ns) {
    (void)ns, printf("part%d ", (int)v);
    return part_now = v, 1;
}
static int vk_sync_fence_wait(uint64_t v, uint64_t ns) { return (void)ns, printf("fence%d ", (int)v), fence_now = v, 1; }
static int wb_at_fence(const nvn_texdesc *d, uint64_t n) { (void)d; return n <= 65536; }
static int nvn_tex_is_linear(const nvn_texdesc *d) { (void)d; return 0; }
static uint32_t mip(int v, uint32_t l) { return (uint32_t)v >> l; }
static int owned_lower(uint64_t a) { int i = 0; while (i < nowned && owned[i]->pub.addr < a) i++; return i; }
static int rewritten_since_gpu(const Tex *e) { return e->gen != e->gpu_gen; }
static int storage_rewritten(const Tex *e, uint32_t since, uint32_t *now) { *now = e->gen; return e->gen != since; }
static void gpu_base_note(Tex *e) { (void)e; }
static int region_of(const tex_t *t, const view_t *v, const NVNcopyRegion *r, uint64_t a, uint64_t b, Region *g) {
    (void)t, (void)v, (void)r, (void)a, (void)b;
    *g = (Region){sizeof(int), 1};
    return 1;
}
static int fail_at, tries;
static int image_read_prepare(const Tex *e, const Region *g, const NVNcopyRegion *r, TexRead *rd, int pre) {
    (void)g, (void)r;
    if (pre && ++tries == fail_at) return 0;
    live++;
    *rd = (TexRead){e->image, 1};
    return 1;
}
static void image_read_record_in(VkCommandBuffer cb, Tex *e, const Region *g, const NVNcopyRegion *r, const TexRead *rd) {
    (void)cb, (void)e, (void)g, (void)r;
    if (!rd->live) abort();
    copies++;
}
static int image_read_record(Tex *e, const Region *g, const NVNcopyRegion *r, TexRead *rd) {
    copies++;
    return image_read_prepare(e, g, r, rd, 0);
}
static void image_read_rows(const Region *g, TexRead *rd, uint8_t *mem) {
    (void)g;
    if (!rd->live) printf("freed twice "), exit(4);
    if (mem) memcpy(mem, &rd->value, sizeof(int));
    rd->live = 0, live--;
}
static int storage_texels(const tex_t *t, const Region *g, const NVNcopyRegion *r, uint8_t *mem, int w) {
    (void)g, (void)r, (void)w;
    memcpy(&((Tex *)(uintptr_t)t)->storage, mem, sizeof(int));
    ((Tex *)(uintptr_t)t)->gen++;
    return 1;
}
static void tex_read_store(Tex *e, const Region *g, const NVNcopyRegion *r, uint8_t *mem) { storage_texels(&e->t, g, r, mem, 1); }
static uint64_t waits_for;   // the render a shut page waits for (vk_tex_read.c)
static int tex_read_waits(const Tex *e, uint64_t seq) { return (void)e, seq == waits_for; }
static void tex_read_shutdown(void) {}
static void render(int i, int value, uint64_t fence);
static int meanwhile;   // what the replay renders while a write-back waits for the GPU without the texture lock
static uint64_t vk_upload_flush(int w) {
    (void)w, flushes++;
    if (meanwhile) render(0, meanwhile, 6), meanwhile = 0;
    return 0;
}
static uint64_t gpu_writes;

#include "wb.inc"

static void render(int i, int value, uint64_t fence) {
    tx[i].image = value, tx[i].gpu_dirty = 1, tx[i].gpu_seq = ++gpu_writes, tx[i].gpu_fence = fence;
    tx[i].gpu_gen = tx[i].gen;
}
static void at_fence(int i) {   // the game waited for a fence: tx[i] goes back
    Tex *hit[1] = {&tx[i]};
    write_back_hits(hit, 1);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *c = argv[1];
    knob = strcmp(c, "off") && strcmp(c, "newer");
    for (int i = 0; i < 2; i++)
        tx[i] = (Tex){.t = {{8, 8, 1, 1}, {256}}, .pub = {0x1000 * (uint64_t)(i + 1), 1, 1, 0}};
    render(0, 11, 5);
    if (!strncmp(c, "fail", 4) || !strcmp(c, "layers")) {
        tx[0].pub.layers = tx[0].pub.levels = 2;
        if (c[0] == 'f') fail_at = atoi(c + 4);
        int commands = vk_texture_wb_prerecord(1, 5, 0);
        printf("%d %d %d %d ", commands, copies, live, npre);
        fence_now = 5;
        at_fence(0);
        printf("%d %d %d %d %d", tx[0].storage, copies, flushes, live, tx[0].gpu_dirty);
        return 0;
    }
    if (!strncmp(c, "split", 5)) {
        int ok = 1;
        knob = strcmp(c, "split_off") != 0;
        if (!strcmp(c, "split_fail")) render(1, 22, 5), fail_at = 2;
        if (!strcmp(c, "split_full")) {
            render(1, 22, 5);
            while (npre < PRE_MAX - 1) pre[npre++].fence = 4;
        }
        int commands = vk_texture_wb_prerecord(1, 5, &ok);
        printf("%d %d %d %d ", ok, commands, live, copies);
        if (!strcmp(c, "split_full")) npre = 1, pre[0] = pre[PRE_MAX - 1];
        fence_now = game_now = 5;
        at_fence(0);
        if (tx[1].gpu_dirty) at_fence(1);
        printf("%d %d %d", tx[0].storage, tx[1].storage, live);
        return 0;
    }
    if (!strncmp(c, "part", 4)) {
        fence_now = 4, tx[0].gpu_pos = 100;
        printf("%d ", vk_texture_wb_part(0, 5, 99, 0));   // a part before its render: nothing to copy, no command buffer
        if (strcmp(c, "part_none")) printf("%d ", vk_texture_wb_part(0, 5, 100, 0)), printf("%d ", vk_texture_wb_part(1, 5, 100, 7));
        printf("%d ", copies);
        if (!strcmp(c, "part_lost")) vk_texture_wb_part_lost(7), printf("live%d ", live);
        if (!strcmp(c, "part_two")) render(1, 22, 5), tx[1].gpu_pos = 200, vk_texture_wb_part(1, 5, 200, 8);
        if (!strcmp(c, "part_again")) render(0, 22, 5), tx[0].gpu_pos = 300, vk_texture_wb_part(1, 5, 300, 9);
        vk_texture_wb_prerecord(1, 5, NULL);   // the submission's end copies only what no part did
        printf("wait%d ", vk_texture_reads_wait(5));
        at_fence(0);
        if (tx[1].gpu_dirty) at_fence(1);
        printf("%d %d %d %d %d", tx[0].storage, tx[1].storage, copies, flushes, tx[0].gpu_dirty);
        return 0;
    }
    if (!strncmp(c, "read", 4)) {   // vk_tex_read.c stores a render when it is read, with a newer one recorded
        vk_texture_wb_prerecord(1, 5, 0);
        if (strcmp(c, "read_late")) waits_for = tx[0].gpu_seq;
        uint64_t seq = tx[0].gpu_seq;
        fence_now = 5;
        if (!strcmp(c, "read_rewritten")) tx[0].gen++;
        else render(0, 22, 6);
        vk_texture_wb_prerecord(1, 6, 0);
        int r = tex_wb_fill(&tx[0], tx[0].pub.addr, seq, 0);
        printf("%d %d %d ", r, tx[0].storage, tx[0].gpu_dirty);
        fence_now = 6;
        if (tx[0].gpu_dirty) at_fence(0);
        printf("%d %d %d", tx[0].storage, flushes, live);
        return 0;
    }
    int ok = 1;
    vk_texture_wb_prerecord(1, 5, !strcmp(c, "cut") ? &ok : NULL);
    if (!strcmp(c, "shutdown")) {
        printf("%d ", live);
        tex_wb_shutdown();
        tex_wb_shutdown();
        printf("%d %d", live, npre);
        return 0;
    }
    if (!strcmp(c, "twice")) vk_texture_wb_prerecord(1, 5, 0);
    if (!strcmp(c, "cut") || !strcmp(c, "end")) game_now = 5;   // the GPU is past the cut of 5, not done as a whole
    if (!strcmp(c, "again")) {   // rendered again by the next submission, which copies it too
        render(0, 22, 6);
        vk_texture_wb_prerecord(1, 6, 0);
        fence_now = 6;
        at_fence(0);
        printf("%d %d %d ", tx[0].storage, copies, flushes);
        render(1, 33, 7);
        vk_texture_wb_prerecord(1, 7, 0);   // gives the first copy back
        printf("%d", live);
        return 0;
    }
    fence_now = strcmp(c, "early") ? 5 : 4;
    if (!strcmp(c, "newer")) {
        meanwhile = 22;
        at_fence(0);
        printf("%d %d ", tx[0].storage, tx[0].gpu_dirty);
        fence_now = 6;
    }
    fence_now = strcmp(c, "early") && !game_now ? 5 : 4;
    at_fence(0);
    printf("%d %d %d %d %d", tx[0].storage, copies, flushes, live, tx[0].gpu_dirty);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "typedef struct {\n    Tex *e;", "// Mirrored textures overlapping [addr")
    return srccut.build(tmp_path_factory.mktemp("texwb"), HARNESS, {"wb.inc": cut})


@pytest.mark.parametrize(
    ("case", "says"),
    [
        ("split", "1 3 1 1 11 0 0"),
        ("split_off", "0 0 0 0 11 0 0"),
        ("split_fail", "0 3 1 1 11 22 0"),  # keep the first copy, complete the rest at the full fence
        ("split_full", "0 3 1 1 11 22 0"),
        ("layers", "12 4 4 1 11 4 0 0 0"),  # both layers and levels in one pre-record
        ("fail1", "0 0 0 0 11 4 1 0 0"),  # no staging available
        ("fail4", "0 0 0 0 11 4 1 0 0"),  # last reservation fails, no partial commands or live staging
        ("shutdown", "1 0 0"),  # no more submissions, staging goes before its pool
        ("copied", "11 1 0 0 0"),  # storage, copies made, batches waited for, staging left, still dirty
        ("twice", "11 1 0 0 0"),  # asked again at the submission's end: not copied again
        ("part", "0 1 1 1 part7 wait1 11 0 1 0 0"),  # the part's copy, and no more than the part waited for
        ("part_two", "0 1 1 1 part8 wait1 11 22 2 0 0"),  # two textures: the later part
        ("part_again", "0 1 1 1 part9 wait1 22 0 2 0 0"),  # rendered again in the submission: the newer one's part
        ("part_none", "0 0 fence5 wait2 11 0 1 0 0"),  # no part copied it: the submission's end did
        ("part_lost", "0 1 1 1 live0 fence5 wait2 11 0 2 0 0"),  # its command buffer failed: as if it had not
        ("off", "11 1 1 0 0"),  # as before: a batch of its own after the fence
        ("early", "11 2 1 1 0"),  # the GPU has not made the submission's copy yet: one is made and waited for
        ("cut", "11 1 0 0 0"),  # recorded before the cut: there at the cut
        ("end", "11 2 1 1 0"),  # recorded at the end: not before the whole submission is done, as "early"
        ("again", "22 2 0 1"),  # the newer render goes back; the first copy's staging is freed later
        ("newer", "11 1 22 2 2 0 0"),  # rendered again during the wait: both go back, each in its turn
        ("read", "1 11 1 22 0 0"),  # read after the next render was recorded: its own texels, and the newer go back later
        ("read_late", "0 0 1 22 0 0"),  # nothing waits for it: its copy was given back
        ("read_rewritten", "1 0 0 0 0 0"),  # the game wrote its storage since: not stored
    ],
)
def test_what_goes_back_at_the_fence(exe: Path, case: str, says: str) -> None:
    r = srccut.run(exe, case)
    assert (r.returncode, r.stdout.strip()) == (0, says), r.stderr
