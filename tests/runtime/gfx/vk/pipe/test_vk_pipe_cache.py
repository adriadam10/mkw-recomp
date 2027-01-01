"""The pipeline cache persistence of runtime/gfx/vk/pipe/vk_pipe_cache.c, the whole file built against a stand-in
Vulkan pipeline cache and real files on disk:

- a driver whose vkGetPipelineCacheData size stays unchanged after misses (AMD Windows 26.11.2 kept 135,352 KB across
  4,980 new pipelines in #1121) still writes the file when its content hash changed, and skips writing when the bytes
  are identical;
- a run whose creations all hit the cache skips both copying the driver cache blob and writing it to disk (#1140);
- in incremental mode, creations routed to P.cache (or P.delta_old after a compaction) that miss are persisted to
  pipeline-cache.bin instead of being discarded at exit and recompiled on every boot (#1121 on v0.1.25);
- a cache file the driver no longer reads, and whose entries it does not replace either (NVIDIA 621.47 with another
  compression dictionary, #1121), is given up and rebuilt from an empty cache; one that serves most creations is kept,
  whatever the order of its misses, and a rebuilt one the next start does not read either is given up again, three
  times in a row at most (#1543), once when the driver reports no hit at all;
- autosave throttles repeated base-cache rewrites by autosave_wait_ms while keeping P.delta saves fast.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_cache.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_cache.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLAT_PATH_MAX 260
#define VK_UUID_SIZE 16
#define VK_NULL_HANDLE NULL
#define VK_SUCCESS 0
#define VK_PIPELINE_CACHE_HEADER_VERSION_ONE 1
#define VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO 17
#define VK_STRUCTURE_TYPE_PIPELINE_CREATION_FEEDBACK_CREATE_INFO 1000192000
#define VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT 1u
#define VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT 2u
#define FNV0 0xcbf29ce484222325ull
#define PLAT_PRIO_BELOW_NORMAL 0
#define PLAT_MUTEX_INIT 0

typedef int VkResult;
typedef int PlatMutex;
typedef struct PlatThread PlatThread;
typedef void *VkDevice;
typedef struct MockCache *VkPipelineCache;

typedef struct {
    uint32_t headerSize, headerVersion, vendorID, deviceID;
    uint8_t pipelineCacheUUID[VK_UUID_SIZE];
} VkPipelineCacheHeaderVersionOne;

typedef struct {
    uint32_t vendorID, deviceID;
    uint8_t pipelineCacheUUID[VK_UUID_SIZE];
} VkPhysicalDeviceProperties;

typedef struct {
    VkDevice device;
    VkPhysicalDeviceProperties props;
} VkCtx;

typedef struct {
    int sType;
    const void *pNext;
    uint32_t flags;
    size_t initialDataSize;
    const void *pInitialData;
} VkPipelineCacheCreateInfo;

typedef struct {
    uint32_t flags;
    uint64_t duration;
} VkPipelineCreationFeedback;

typedef struct {
    int sType;
    const void *pNext;
    VkPipelineCreationFeedback *pPipelineCreationFeedback;
    uint32_t pipelineStageCreationFeedbackCount;
    VkPipelineCreationFeedback *pPipelineStageCreationFeedbacks;
} VkPipelineCreationFeedbackCreateInfo;

typedef struct GfxShader { uint64_t id; } GfxShader;
typedef struct { const GfxShader *vs, *fs, *mesh; uint32_t v; } GKey;
typedef struct { uint32_t v; } ViKey;
typedef struct { const GfxShader *vs; uint32_t v; } PrKey;
typedef struct { const GfxShader *fs; uint32_t v; } FsKey;
typedef struct { uint32_t v; } FoKey;
enum { LIB_VI, LIB_PR, LIB_FS, LIB_FO };

struct MockCache {
    uint8_t data[131072];
    size_t size;
    int fixed_size;
    int unread;   // made from a file whose entries this driver neither reads nor replaces
};

static struct {
    int ready;
    VkDevice device;
    VkPipelineCache cache, delta, delta_old;
    char cache_path[PLAT_PATH_MAX * 2];
} P;

static struct { uint32_t pend_n; } K;
static VkCtx ctx = {
    .device = (VkDevice)1,
    .props = {0x1002, 0x73ff, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}},
};
static char g_game_dir[PLAT_PATH_MAX];
static uint64_t g_now_ms = 100000;
static int g_race_on = 0;
static int g_fixed_driver = 0;
static int g_unread_driver = 0;
static int g_silent_driver = 0;
static int g_few_driver = 0;
static int g_hits = 0, g_misses = 0;
static int g_indexed_write = 0;   // the last write of the cache file found an index beside it
static int g_copy_calls = 0;
static int g_writes_base = 0, g_writes_new = 0, g_writes_idx = 0;

static VkCtx *vk_ctx(void) { return &ctx; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static const char *cfg_game_dir(void) { return g_game_dir; }
static uint64_t plat_now_ms(void) { return g_now_ms; }
static const PlatMutex *g_held[4];
static int g_nheld = 0, g_unlocked = 0;   // g_unlocked: shared state touched without its lock (LOCKED, see guarded)
static void plat_mutex_lock(PlatMutex *m) {
    for (int i = 0; i < g_nheld; i++)
        if (g_held[i] == m) abort();   // would hang
    g_held[g_nheld++] = m;
}
static void plat_mutex_unlock(PlatMutex *m) {
    if (!g_nheld || g_held[--g_nheld] != m) abort();
}
static int holds(const PlatMutex *m) {
    for (int i = 0; i < g_nheld; i++)
        if (g_held[i] == m) return 1;
    return 0;
}
#define LOCKED(v) (*(g_unlocked += !holds(&save_lock), &(v)))
static void plat_thread_background(void) {}
static void plat_thread_priority(int p) { (void)p; }
static void plat_sleep_ms(uint32_t ms) { (void)ms; }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *n, int d) {
    (void)fn; (void)arg; (void)n; (void)d; return 1;
}
static int g_threads_joined = 0;
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *n) {
    (void)n;
    fn(arg);   // the load's hash: run at once, joined below
    return (PlatThread *)(uintptr_t)1;
}
static void plat_thread_join(PlatThread *t) { (void)t; g_threads_joined++; }
static int plat_file_atomic_cleanup(const char *p) { (void)p; return 0; }
static int plat_file_sync(FILE *f) { return fflush(f) == 0; }
static void plat_file_delete(const char *p) { remove(p); }
static int race_scene_on(void) { return g_race_on; }
static void keys_flush(void) {}
static void rt_log(const char *fmt, ...) { (void)fmt; }
static uint64_t gfx_shader_spirv_fnv(const GfxShader *s) { return s ? s->id : 0; }
static uint64_t pipe_fnv(uint64_t h, const void *p, size_t n) {
    const uint8_t *b = (const uint8_t *)p;
    for (size_t i = 0; i < n; i++) h = (h ^ b[i]) * 1099511628211ull;
    return h;
}
static uint64_t XXH3_64bits(const void *p, size_t n) { return pipe_fnv(FNV0, p, n); }

static void *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    long len = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (len < 0) { fclose(f); return NULL; }
    uint8_t *b = malloc((size_t)len + 1);
    *size = (uint64_t)fread(b, 1, (size_t)len, f);
    fclose(f);
    return b;
}

static int plat_file_write_atomic(const char *path, const void *d, size_t n) {
    if (strstr(path, "-new.bin")) g_writes_new++;
    else if (strstr(path, ".idx")) g_writes_idx++;
    else {
        char idx[PLAT_PATH_MAX * 2];
        snprintf(idx, sizeof idx, "%s/pipeline-cache.idx", g_game_dir);
        FILE *i = fopen(idx, "rb");
        g_indexed_write = i != NULL;
        if (i) fclose(i);
        g_writes_base++;
    }
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    size_t w = fwrite(d, 1, n, f);
    return fclose(f) == 0 && w == n;
}

static void init_header(struct MockCache *mc) {
    VkPipelineCacheHeaderVersionOne h = {
        sizeof h, VK_PIPELINE_CACHE_HEADER_VERSION_ONE, ctx.props.vendorID, ctx.props.deviceID, {0}
    };
    memcpy(h.pipelineCacheUUID, ctx.props.pipelineCacheUUID, VK_UUID_SIZE);
    memcpy(mc->data, &h, sizeof h);
    mc->size = sizeof h;
}

static VkResult vkCreatePipelineCache(VkDevice dev, const VkPipelineCacheCreateInfo *ci, const void *a, VkPipelineCache *out) {
    (void)dev; (void)a;
    struct MockCache *mc = calloc(1, sizeof *mc);
    mc->fixed_size = g_fixed_driver;
    if (ci->initialDataSize && ci->pInitialData && ci->initialDataSize <= sizeof mc->data) {
        memcpy(mc->data, ci->pInitialData, ci->initialDataSize);
        mc->size = ci->initialDataSize;
        mc->unread = g_unread_driver;
    } else {
        init_header(mc);
    }
    *out = mc;
    return VK_SUCCESS;
}

static VkResult vkGetPipelineCacheData(VkDevice dev, VkPipelineCache pc, size_t *sz, void *out) {
    (void)dev;
    if (!pc) return -1;
    if (!out) { *sz = pc->size; return VK_SUCCESS; }
    g_copy_calls++;
    size_t n = *sz < pc->size ? *sz : pc->size;
    memcpy(out, pc->data, n);
    *sz = n;
    return VK_SUCCESS;
}

static VkResult vkMergePipelineCaches(VkDevice dev, VkPipelineCache dst, uint32_t count, const VkPipelineCache *src) {
    (void)dev;
    for (uint32_t i = 0; i < count; i++) {
        const struct MockCache *s = src[i];
        size_t hdr = sizeof(VkPipelineCacheHeaderVersionOne);
        if (!s || s->size <= hdr) continue;
        size_t payload = s->size - hdr;
        if (dst->size + payload <= sizeof dst->data) {
            memcpy(dst->data + dst->size, s->data + hdr, payload);
            dst->size += payload;
        }
    }
    return VK_SUCCESS;
}

static void vkDestroyPipelineCache(VkDevice dev, VkPipelineCache pc, const void *a) {
    (void)dev; (void)a;
    free(pc);
}

static void mock_add_entry(VkPipelineCache pc, uint64_t tag_byte, int mutate_mode) {
    // mutate_mode: 0 = no-op (driver drops entry), 1 = append bytes (growing), 2 = overwrite in-place (fixed size)
    if (!pc || mutate_mode == 0) return;
    size_t hdr = sizeof(VkPipelineCacheHeaderVersionOne);
    if (mutate_mode == 2 && pc->size > hdr) {
        pc->data[hdr] ^= (uint8_t)(tag_byte & 0xffu);
        pc->data[pc->size - 1] = (uint8_t)(pc->data[pc->size - 1] + (uint8_t)(tag_byte & 0xffu));
        return;
    }
    if (pc->size + 8 <= sizeof pc->data) {
        memcpy(pc->data + pc->size, &tag_byte, 8);
        pc->size += 8;
    }
}

#include "cache.inc"

// A creation as the driver makes it: a hit when pc holds id's entry and can read it, else a compile, stored unless
// pc came from an unread file (its old entry keeps the key).
static void mock_build(uint64_t id) {
    VkPipelineCache pc = cache_for(id);
    int hit = 0;
    int read = !pc->unread || (g_few_driver && id % 64 == 0);
    for (size_t at = sizeof(VkPipelineCacheHeaderVersionOne); read && !hit && at + 8 <= pc->size; at += 8)
        hit = !memcmp(pc->data + at, &id, 8);
    if (!hit) mock_add_entry(pc, id, !pc->unread);
    *(hit ? &g_hits : &g_misses) += 1;
    VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
    if (hit && !g_silent_driver) fb.flags |= VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT;
    cache_built(id, pc, &fb);
}

// Scripted driver commands via argv:
//   DIR MODE CMD...
// MODE: grow | fixed | unread | few (unread but for one entry in 64) | silent (reads its cache as grow does, but never
// reports a hit)
// CMDs:
//   load                 -> cache_load(&ctx)
//   hit:ID               -> cache_for(ID), cache_built(ID, pc, valid+hit)
//   miss_grow:ID:VAL     -> cache_for(ID), append VAL to pc, cache_built(ID, pc, valid+miss)
//   miss_inplace:ID:VAL  -> cache_for(ID), mutate pc in-place with VAL, cache_built(ID, pc, valid+miss)
//   miss_noop:ID         -> cache_for(ID), don't touch pc, cache_built(ID, pc, valid+miss)
//   build:FROM:TO        -> mock_build of the ids 8 * FROM .. 8 * (TO - 1)
//   miss:FROM:TO         -> the same ids missed, nothing stored
//   save                 -> cache_save()
//   compact              -> compact()
//   tick:MS              -> g_now_ms += MS; autosave_once()
//   print                -> print counters + incremental + base/new sizes
int main(int argc, char **argv) {
    snprintf(g_game_dir, sizeof g_game_dir, "%s", argv[1]);
    g_fixed_driver = strcmp(argv[2], "fixed") == 0;
    g_few_driver = strcmp(argv[2], "few") == 0;
    g_unread_driver = g_few_driver || strcmp(argv[2], "unread") == 0;
    g_silent_driver = strcmp(argv[2], "silent") == 0;
    P.ready = 1;
    P.device = ctx.device;
    for (int i = 3; i < argc; i++) {
        const char *cmd = argv[i];
        if (!strcmp(cmd, "load")) {
            cache_load(&ctx);
        } else if (!strncmp(cmd, "hit:", 4)) {
            uint64_t id = strtoull(cmd + 4, NULL, 10);
            VkPipelineCache pc = cache_for(id);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT |
                                             VK_PIPELINE_CREATION_FEEDBACK_APPLICATION_PIPELINE_CACHE_HIT_BIT, 1};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_grow:", 10)) {
            uint64_t id = 0, val = 0;
            sscanf(cmd + 10, "%llu:%llu", (unsigned long long *)&id, (unsigned long long *)&val);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, val, 1);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_inplace:", 13)) {
            uint64_t id = 0, val = 0;
            sscanf(cmd + 13, "%llu:%llu", (unsigned long long *)&id, (unsigned long long *)&val);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, val, 2);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "miss_noop:", 10)) {
            uint64_t id = strtoull(cmd + 10, NULL, 10);
            VkPipelineCache pc = cache_for(id);
            mock_add_entry(pc, 0, 0);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            cache_built(id, pc, &fb);
        } else if (!strncmp(cmd, "build:", 6)) {
            unsigned from = 0, to = 0;
            sscanf(cmd + 6, "%u:%u", &from, &to);
            for (unsigned j = from; j < to; j++) mock_build(8 * (uint64_t)j);
        } else if (!strncmp(cmd, "miss:", 5)) {
            unsigned from = 0, to = 0;
            sscanf(cmd + 5, "%u:%u", &from, &to);
            VkPipelineCreationFeedback fb = {VK_PIPELINE_CREATION_FEEDBACK_VALID_BIT, 10};
            for (unsigned j = from; j < to; j++) cache_built(8 * (uint64_t)j, cache_for(8 * (uint64_t)j), &fb);
        } else if (!strcmp(cmd, "save")) {
            cache_save();
        } else if (!strcmp(cmd, "compact")) {
            compact();
        } else if (!strncmp(cmd, "tick:", 5)) {
            g_now_ms += strtoull(cmd + 5, NULL, 10);
            autosave_once();
        } else if (!strcmp(cmd, "print")) {
            printf("inc=%d copies=%d wbase=%d wnew=%d widx=%d joined=%d base_sz=%zu new_sz=%zu "
                   "hits=%d misses=%d idxw=%d unlocked=%d\n",
                   incremental, g_copy_calls, g_writes_base, g_writes_new, g_writes_idx, g_threads_joined,
                   P.cache ? P.cache->size : 0, P.delta ? P.delta->size : 0, g_hits, g_misses, g_indexed_write, g_unlocked);
        }
    }
    cache_destroy();
    return 0;
}
"""


def guarded(body: str) -> str:
    """The save side's uses of what cache_give_up changes on a creating thread, each checked to hold save_lock."""
    for start, end in (("static void cache_save_ex(", "\n}\n"), ("static void autosave_once(", "\n}\n")):
        at = body.index(start)
        stop = body.index(end, at)
        names = r"(?<!&)\b(P\.cache|incremental|given_up_file|base_written|new_written)\b"
        body = body[:at] + re.sub(names, r"LOCKED(\1)", body[at:stop]) + body[stop:]
    return body


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "vk_pipe_internal.h"', 1)[1]
    return srccut.build(
        tmp_path_factory.mktemp("pipe_cache"),
        HARNESS,
        {"cache.inc": guarded(body)},
        "pipe_cache",
        flags=("-std=gnu11", "-Wall", "-Werror"),
    )


def run_session(exe: Path, game_dir: Path, mode: str, *cmds: str) -> dict[str, int]:
    r = srccut.run(exe, str(game_dir), mode, *cmds, "print")
    assert r.returncode == 0, r.stderr
    line = r.stdout.strip().splitlines()[-1]
    return {k: int(v) for k, v in (tok.split("=") for tok in line.split())}


def test_fixed_size_driver_writes_when_content_changes_after_miss(exe: Path, tmp_path: Path) -> None:
    """AMD Windows (#1121): vkGetPipelineCacheData size stays unchanged after misses, but bytes change."""
    # Seed a base cache with no index (first run after upgrade, or non-incremental run)
    st1 = run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    assert st1["wbase"] == 1 and st1["widx"] == 1
    before = (tmp_path / "pipeline-cache.bin").read_bytes()
    (tmp_path / "pipeline-cache.idx").unlink()  # force non-incremental load of existing fixed-size cache

    # Second run: miss mutates bytes in-place, size stays identical to before
    st2 = run_session(exe, tmp_path, "fixed", "load", "miss_inplace:200:77", "save")
    after = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert len(after) == len(before)
    assert after != before
    assert st2["wbase"] == 1 and st2["widx"] == 1


def test_all_hits_skips_copy_and_write(exe: Path, tmp_path: Path) -> None:
    """#1140: a warm boot with 100% cache hits must not copy or rewrite the cache file."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    st = run_session(exe, tmp_path, "grow", "load", "hit:100", "save")
    assert st["inc"] == 1
    assert st["copies"] == 0
    assert st["wbase"] == 0 and st["wnew"] == 0 and st["widx"] == 0


def test_unchanged_content_after_miss_skips_disk_write(exe: Path, tmp_path: Path) -> None:
    """A miss that leaves the bytes as the file has them writes nothing, from the run's first save on.

    NVIDIA 621.47 reports 5-7 creations a run as misses of a cache whose bytes do not change: without the file's hash
    taken at load (on a thread of its own, joined before the data is freed), each run's first save rewrote 471 MB.
    """
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    st = run_session(exe, tmp_path, "fixed", "load", "miss_noop:100", "save", "miss_noop:100", "save")
    assert st["inc"] == 1
    assert st["joined"] == 1  # the cache file's hash thread (no new file yet)
    assert st["copies"] == 2  # each save after a miss copies to check the content
    assert st["wbase"] == 0 and st["wnew"] == 0


def test_incremental_base_misses_are_persisted(exe: Path, tmp_path: Path) -> None:
    """#1121 on v0.1.25: creations routed to P.cache by pipeline-cache.idx that miss must be saved back."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "miss_grow:101:22", "save")
    before = (tmp_path / "pipeline-cache.bin").read_bytes()

    # Incremental run: IDs 100 and 101 route to P.cache, miss, and compile new entries into P.cache
    st = run_session(exe, tmp_path, "grow", "load", "miss_grow:100:33", "miss_grow:101:44", "save")
    after = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert st["inc"] == 1
    assert st["wbase"] == 1 and st["wnew"] == 0
    assert len(after) > len(before)

    # Same scenario when driver replaces in-place without growing size
    before2 = after
    st2 = run_session(exe, tmp_path, "fixed", "load", "miss_inplace:100:55", "save")
    after2 = (tmp_path / "pipeline-cache.bin").read_bytes()
    assert st2["inc"] == 1
    assert st2["wbase"] == 1
    assert len(after2) == len(before2) and after2 != before2


def test_post_compact_misses_merge_delta_old_into_base(exe: Path, tmp_path: Path) -> None:
    """After compact() moves P.delta to P.delta_old, a base miss must preserve P.delta_old's entries."""
    # Run 1: seed base cache with ID 100
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    # Run 2: add ID 200 into P.delta
    run_session(exe, tmp_path, "grow", "load", "hit:100", "miss_grow:200:22", "save")
    # Run 3: compact (P.delta -> P.delta_old), then miss on ID 200 (in P.delta_old) and ID 100 (in P.cache)
    st = run_session(
        exe,
        tmp_path,
        "grow",
        "load",
        "compact",
        "miss_grow:200:88",
        "miss_grow:100:99",
        "save",
    )
    assert st["inc"] == 1
    assert st["wbase"] == 2  # once for compact, once for save_base_cache
    blob = (tmp_path / "pipeline-cache.bin").read_bytes()
    # Both the pre-compact P.delta entry (22), the post-compact P.delta_old miss (88), and P.cache miss (99) survive
    for marker in (11, 22, 88, 99):
        assert marker.to_bytes(8, "little") in blob


def test_autosave_throttles_base_rewrites_after_initial_miss_save(exe: Path, tmp_path: Path) -> None:
    """Base misses save once on the first eligible autosave, then respect autosave_wait_ms."""
    run_session(exe, tmp_path, "grow", "load", "miss_grow:100:11", "save")
    # In incremental mode: first miss saves on first tick; another miss 5 s later does not trigger another write yet;
    # 25 s later (past the 20 s minimum for a tiny cache) it saves again.
    st = run_session(
        exe,
        tmp_path,
        "grow",
        "load",
        "miss_grow:100:33",
        "tick:1000",
        "miss_grow:100:44",
        "tick:5000",
        "tick:25000",
    )
    assert st["inc"] == 1
    assert st["wbase"] == 2


def test_the_saves_read_the_shared_state_under_its_lock(exe: Path, tmp_path: Path) -> None:
    """cache_give_up replaces the caches on a creating thread while the autosave thread runs."""
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "tick:1000", "save")
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7011", "tick:1000", "save")
    assert (st["inc"], st["unlocked"]) == (1, 0)
    st = run_session(exe, tmp_path, "unread", "load", "build:1:7011", "tick:1000", "tick:25000", "save")
    assert (st["inc"], st["unlocked"]) == (0, 0)


MIN = 2048  # GIVE_UP_MIN


def index_version(game_dir: Path) -> int:
    return int.from_bytes((game_dir / "pipeline-cache.idx").read_bytes()[8:12], "little")


def test_a_file_the_driver_does_not_read_is_rebuilt(exe: Path, tmp_path: Path) -> None:
    """#1121 on 0.1.26: each start missed the whole file and left it as it was, so the next start missed it again."""
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    run_session(exe, tmp_path, "grow", "load", "build:1:7011", "save")  # ten more, in the new pipelines' file
    assert (tmp_path / "pipeline-cache-new.bin").exists() and index_version(tmp_path) == 1

    st = run_session(exe, tmp_path, "unread", "load", "build:1:7011", "save")
    assert (st["inc"], st["misses"], st["wbase"], st["widx"]) == (0, 7010, 1, 1)
    assert not (tmp_path / "pipeline-cache-new.bin").exists()  # as unread as the cache file
    assert index_version(tmp_path) == 2

    # the next start misses only what was built before the file was given up, the one after nothing
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7011", "save")
    assert (st["inc"], st["hits"], st["misses"]) == (1, 7010 - MIN, MIN)
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7011", "save")
    assert (st["hits"], st["misses"], st["wbase"]) == (7010, 0, 0)


def test_a_rebuilt_file_is_given_up_again_only_after_a_run_read_it(exe: Path, tmp_path: Path) -> None:
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    assert run_session(exe, tmp_path, "unread", "load", "build:1:7001", "save")["inc"] == 0
    st = run_session(exe, tmp_path, "unread", "load", "build:1:7001", "save")
    assert st["inc"] == 1 and st["wbase"] == 0 and index_version(tmp_path) == 2

    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    assert index_version(tmp_path) == 1  # read: the mark goes, the entries stay
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    assert (st["hits"], st["misses"]) == (7000, 0)
    assert run_session(exe, tmp_path, "unread", "load", "build:1:7001", "save")["inc"] == 0


def test_a_rebuilt_file_the_next_start_does_not_read_is_given_up_again(exe: Path, tmp_path: Path) -> None:
    """#1543: a file built anew hit 1,226 of 16,910 at its first start and stayed so, 12 s of prewarm at every start."""
    full = ("load", "build:1:12001", "save")  # each give-up leaves the creations before it to the next start
    run_session(exe, tmp_path, "grow", *full)
    runs = [(run_session(exe, tmp_path, "few", *full)["inc"], index_version(tmp_path)) for _ in range(5)]
    assert runs == [(0, 2), (0, 3), (0, 4), (1, 4), (1, 4)]  # three times in a row, no more

    run_session(exe, tmp_path, "grow", *full)
    assert index_version(tmp_path) == 1  # read: it starts again
    assert run_session(exe, tmp_path, "few", *full)["inc"] == 0


def test_a_driver_that_reports_no_hits_gives_its_file_up_once(exe: Path, tmp_path: Path) -> None:
    """The hit bit is a "should" in the specification: without it every start would drop the file and write it anew."""
    run_session(exe, tmp_path, "silent", "load", "build:1:7001", "save")
    starts = [run_session(exe, tmp_path, "silent", "load", "build:1:7001", "save") for _ in range(5)]
    assert [st["inc"] for st in starts] == [0, 1, 1, 1, 1]
    assert sum(st["wbase"] for st in starts) == 1


def test_a_crash_between_the_rebuilt_file_and_its_index_loses_nothing(exe: Path, tmp_path: Path) -> None:
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    st = run_session(exe, tmp_path, "unread", "load", "build:1:7001", "save")
    assert (st["wbase"], st["idxw"]) == (1, 0)  # the old index is gone before the new file is written
    (tmp_path / "pipeline-cache.idx").unlink()  # the run ended there

    st = run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    assert (st["inc"], st["hits"], st["misses"], st["widx"]) == (0, 7000 - MIN, MIN, 1)
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    assert (st["inc"], st["hits"], st["misses"]) == (1, 7000, 0)


@pytest.mark.parametrize("after", [0, 1, MIN - 1])
def test_a_run_that_ends_early_leaves_the_file_as_it_was(exe: Path, tmp_path: Path, after: int) -> None:
    """The next to empty cache of a run that ended just after the give-up replaced thousands of entries."""
    names = ("pipeline-cache.bin", "pipeline-cache-new.bin", "pipeline-cache.idx")
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    run_session(exe, tmp_path, "grow", "load", "build:1:7011", "save")
    before = [(tmp_path / n).read_bytes() for n in names]
    last = 1 + MIN + after
    st = run_session(
        exe, tmp_path, "grow", "load", f"miss:1:{MIN + 1}", f"build:{MIN + 1}:{last}", "tick:25000", "save"
    )
    assert st["inc"] == 0 and st["wbase"] == 0  # given up in memory only
    assert [(tmp_path / n).read_bytes() for n in names] == before
    st = run_session(exe, tmp_path, "grow", "load", "build:1:7011", "save")
    assert (st["hits"], st["misses"]) == (7010, 0)


def test_the_file_is_replaced_once_the_new_cache_has_enough(exe: Path, tmp_path: Path) -> None:
    run_session(exe, tmp_path, "grow", "load", "build:1:7001", "save")
    st = run_session(exe, tmp_path, "unread", "load", f"build:1:{2 * MIN + 1}", "save")
    assert (st["inc"], st["wbase"], st["widx"]) == (0, 1, 1) and index_version(tmp_path) == 2


def test_early_misses_do_not_give_a_useful_file_up(exe: Path, tmp_path: Path) -> None:
    run_session(exe, tmp_path, "grow", "load", "build:1:4001", "save")
    before = (tmp_path / "pipeline-cache.bin").read_bytes()
    st = run_session(exe, tmp_path, "grow", "load", "miss:1:1001", "build:1001:4001", "save")
    assert st["inc"] == 1 and st["hits"] == 3000 and st["wbase"] == 0
    assert (tmp_path / "pipeline-cache.bin").read_bytes() == before


def test_a_file_that_serves_half_of_the_creations_is_kept(exe: Path, tmp_path: Path) -> None:
    """AMD misses whole pipelines at every start (#1121): one RX 6600 log ends at 3,974 hits of 7,540."""
    run_session(exe, tmp_path, "grow", "load", "build:1:7541", "save")
    st = run_session(exe, tmp_path, "grow", "load", "build:1:3975", "miss:3975:7541", "save")
    assert st["inc"] == 1 and st["hits"] == 3974 and st["wbase"] == 0


def test_too_few_creations_do_not_judge_the_file(exe: Path, tmp_path: Path) -> None:
    run_session(exe, tmp_path, "grow", "load", "build:1:4001", "save")
    st = run_session(exe, tmp_path, "unread", "load", f"build:1:{MIN}", "save")  # one short, all missed
    assert st["inc"] == 1 and st["wbase"] == 0
