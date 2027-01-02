"""A staging buffer that finds memory full (runtime/gfx/vk/mem/vk_mem_upload.c staging): the thread holds cmd_lock while it
waits for the GPU (wait_and_collect) and while it reports what holds the memory (vk_mem_log.c vram_log). Neither may need
a lock whose holder wants cmd_lock, or the game stops there for good:

- the completion thread (vk_sync.c completion_main) says a submission is done and then frees what it held, under
  cmd_lock: with two submissions in flight it stopped at the first, and the wait is for the second.
- the report counts the textures under tex_lock, and vk_texture_range_gone holds that one while it defers under cmd_lock.

Cut from the real source with the locks scripted: one held by another thread ends the program when it is waited for.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_upload_oom.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

VK = Path(__file__).resolve().parents[5] / "runtime/gfx/vk"
UPLOAD = VK / "mem/vk_mem_upload.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { int owner; } PlatMutex;             // 0 free, 1 this thread, 2 another that never lets go meanwhile
typedef struct { uint32_t owner; int depth; } PlatRMutex;
typedef int PlatCond, PlatOnce;
typedef struct { int none; } VkCtx;
typedef struct { uint32_t epoch; uint64_t live; } VkTexCensus;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint32_t plat_thread_id(void) { return 1; }
static void plat_once(PlatOnce *o, void (*f)(void *), void *a) { if (!*o) *o = 1, f(a); }
static void waits(const char *what) { printf("waits for %s\n", what); exit(0); }
static PlatRMutex cmd_lock;
static PlatMutex tex_lock, st_lock;
static void plat_mutex_lock(PlatMutex *m) { if (m->owner == 2) waits("tex_lock"); m->owner = 1; }
static void plat_mutex_unlock(PlatMutex *m) { m->owner = 0; }
static int plat_mutex_trylock(PlatMutex *m) { return m->owner ? 0 : (m->owner = 1); }
static void plat_rmutex_lock(PlatRMutex *m) { if (m->owner == 2) waits("cmd_lock"); m->owner = 1, m->depth++; }
static void plat_rmutex_unlock(PlatRMutex *m) { if (!--m->depth) m->owner = 0; }
static int plat_rmutex_trylock(PlatRMutex *m) { if (m->owner == 2) return 0; return plat_rmutex_lock(m), 1; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static void rt_log(const char *f, ...) { printf("%s; ", strstr(f, "not counted") ? "not counted" : f); }

static PlatOnce cmd_once;
static void cmd_init(void *p) { (void)p; }
static int collected;
static void collect_locked(VkCtx *c) { (void)c; collected++; }
#include "upload.c"

static uint64_t done;
static PlatCond cv_done;
static int vk_tl_on(void) { return 0; }
static void cb_log(uint64_t n) { (void)n; }
static void done_note(uint64_t a, uint64_t b) { (void)a, (void)b; }
static void game_reached(uint64_t v) { (void)v; }
static void completed(uint64_t reached) {   // completion_main with the GPU at `reached`
    plat_mutex_lock(&st_lock);
#include "completion.c"
    plat_mutex_unlock(&st_lock);
}

static int tex_ready = 1, tex_excl_depth, tex_shared_depth;
static PlatOnce tex_once;
static void tex_init(void *p) { (void)p; }
static uint32_t submit_epoch = 9;
#include "locks.c"
static void tile_census(VkTexCensus *s) { (void)s; }
#include "census.c"
    s->live = 5;   // the count itself
    unlock();
    return 1;
}
static void report(void) {   // vram_log
#include "report.c"
    printf("%d textures\n", (int)t.live);
}

int main(int argc, char **argv) {
    (void)argc;
    cmd_lock.owner = (uint32_t)atoi(argv[2]), cmd_lock.depth = cmd_lock.owner != 0;
    tex_lock.owner = atoi(argv[3]);
    if (!strcmp(argv[1], "report")) { report(); return 0; }
    completed(1), completed(2);
    printf("done %d, collected %d", (int)done, collected);
    cmd_lock.owner = 0, cmd_lock.depth = 0;
    completed(3);
    printf(", then %d\n", collected);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    locks = VK / "tex/vk_tex_internal.h"
    cuts = {
        "upload.c": srccut.function(UPLOAD, "int vk_upload_held(void)")
        + srccut.between(UPLOAD, "void vk_mem_collect(void) {", "uint64_t upload_batches(void)"),
        "completion.c": srccut.between(
            VK / "device/vk_sync.c",
            "        if (reached > done) {\n            // Waiters are released first",
            "    }\n    plat_mutex_unlock(&st_lock);\n    return;",
        ),
        "locks.c": srccut.function(locks, "static inline void lock(void)")
        + srccut.function(locks, "static inline void unlock(void)")
        + srccut.function(locks, "static inline int trylock_excl(void)"),
        "census.c": srccut.between(
            VK / "tex/vk_texture.c", "int vk_texture_census(", "    for (uint32_t i = 0; i < by_key.cap; i++) {"
        ),
        "report.c": srccut.between(VK / "mem/vk_mem_log.c", "    VkTexCensus t;", "    const double M"),
    }
    return srccut.build(tmp_path_factory.mktemp("upload_oom"), HARNESS, cuts)


def play(exe: Path, what: str, cmd_lock: int, tex_lock: int = 0) -> str:
    r = srccut.run(exe, what, str(cmd_lock), str(tex_lock))
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


FREE, MINE, OTHERS = 0, 1, 2


def test_completions_go_on_while_an_upload_waits_for_them(exe: Path) -> None:
    assert play(exe, "completion", OTHERS) == "done 2, collected 0, then 1"


def test_a_completion_frees_what_it_held(exe: Path) -> None:
    assert play(exe, "completion", FREE) == "done 2, collected 2, then 3"


def test_the_report_inside_an_upload_does_not_wait_for_the_textures(exe: Path) -> None:
    assert play(exe, "report", MINE, OTHERS) == "not counted; 0 textures"
    assert play(exe, "report", MINE, FREE) == "5 textures"


def test_the_report_outside_an_upload_waits_to_count_them(exe: Path) -> None:
    assert play(exe, "report", FREE, OTHERS) == "waits for tex_lock"


# staging() with the cap's heap full: argv[1] the cap in MiB (0: none), argv[2] whether the driver has memory past it.
PAST = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fake_vma.h"
typedef struct { VmaAllocator vma; VkPhysicalDevice phys; VkDevice device; VkInstance instance; uint64_t mem_cap_mib; } VkCtx;
#include "types.c"
static struct VmaAllocator_T capped = {1}, past_cap = {2};
static VkCtx ctx = {.vma = &capped};
static int room;
static VkCtx *vk_ctx(void) { return &ctx; }
typedef int PlatOnce, PlatRMutex, PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { if (*m) printf("locked twice\n"); *m = 1; }
static void plat_mutex_unlock(PlatMutex *m) { *m = 0; }
static PlatOnce cmd_once;
static PlatRMutex cmd_lock;
static void cmd_init(void *p) { (void)p; }
static void plat_once(PlatOnce *o, void (*f)(void *), void *a) { (void)o, (void)f, (void)a; }
static void plat_rmutex_lock(PlatRMutex *m) { (void)m; }
static void plat_rmutex_unlock(PlatRMutex *m) { (void)m; }
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
#define rt_fatal(...) (printf("FATAL: " __VA_ARGS__), putchar('\n'), exit(0))
static Batch open_b;
static int ninflight;
static VmaPool stg_pool;
static int stg_pool_tried = 1;
#define STG_BLOCK (64ull << 20)
#define STG_MIN_BLOCKS 2
VkResult vmaFindMemoryTypeIndexForBufferInfo(VmaAllocator v, const VkBufferCreateInfo *b, const VmaAllocationCreateInfo *a,
                                             uint32_t *t) { (void)v, (void)b, (void)a; *t = 0; return VK_SUCCESS; }
VkResult vmaCreatePool(VmaAllocator v, const VmaPoolCreateInfo *i, VmaPool *p) { (void)v, (void)i; *p = NULL; return VK_SUCCESS; }
VkResult vmaCreateAllocator(const VmaAllocatorCreateInfo *i, VmaAllocator *v) { (void)i; *v = &past_cap; return VK_SUCCESS; }
VkResult vmaCreateBuffer(VmaAllocator v, const VkBufferCreateInfo *bi, const VmaAllocationCreateInfo *ai, VkBuffer *b,
                         VmaAllocation *a, VmaAllocationInfo *info) {
    static char mem[16];
    (void)bi, (void)ai;
    if (v->id == 1 || !room) return VK_ERROR_OUT_OF_DEVICE_MEMORY;
    *b = (VkBuffer)(uintptr_t)7, *a = (VmaAllocation)(uintptr_t)8, info->pMappedData = mem;
    return VK_SUCCESS;
}
void vmaDestroyBuffer(VmaAllocator v, VkBuffer b, VmaAllocation a) { (void)b, (void)a; printf("freed in allocator %d\n", v->id); }
void vmaFlushAllocation(VmaAllocator v, VmaAllocation a, VkDeviceSize off, VkDeviceSize n) {
    (void)a, (void)off, (void)n;
    printf("flushed in allocator %d\n", v->id);
}
VkResult vmaCreateImage(VmaAllocator v, const VkImageCreateInfo *ii, const VmaAllocationCreateInfo *ai, VkImage *i,
                        VmaAllocation *a, VmaAllocationInfo *info) {
    (void)ii, (void)info, (void)i, (void)a;
    printf("image in allocator %d, its own memory %d\n", v->id, (ai->flags & VMA_ALLOCATION_CREATE_DEDICATED_MEMORY_BIT) != 0);
    return room ? VK_SUCCESS : VK_ERROR_OUT_OF_DEVICE_MEMORY;
}
static int vk_texture_trim(uint64_t n, int last) { (void)n, (void)last; return 0; }
static void vk_mem_collect(void) {}
static int retiring_count(void) { return 0; }
static int dead_pending(void) { return 0; }
static void wait_and_collect(VkCtx *c) { (void)c; }
static void vram_log(int x) { (void)x; }
static void vk_mem_grow(void **arr, int *cap, size_t elem) { *cap = 16, *arr = realloc(*arr, 16 * elem); }
#include "staging.c"
int main(int argc, char **argv) {
    ctx.mem_cap_mib = (uint64_t)atoi(argv[1]), room = atoi(argv[2]);
    VkBuffer b;
    if (argc > 3) {
        VkImage i;
        VmaAllocation a;
        VmaAllocator from = &capped;
        VkResult r = vk_mem_past_cap_image(&(VkImageCreateInfo){{1, 1}}, (VmaAllocationCreateInfo){0}, "a stand-in image", &from, &i, &a);
        printf("%d from allocator %d\n", (int)r, from->id);
        return 0;
    }
    printf("tried: %s\n", staging(67010560, &b, NULL, 0) ? "made" : "none");
    printf("needed: %s\n", staging(67010560, &b, NULL, 1) ? "made" : "none");
    flush_staging(&open_b);
    free_staging(&open_b);
    return 0;
}
"""
FAKE_VMA = r"""
typedef struct VkBuffer_T *VkBuffer;
typedef struct VkImage_T *VkImage;
typedef struct { struct { uint32_t width, height; } extent; } VkImageCreateInfo;
typedef struct VkFence_T *VkFence;
typedef struct VkCommandBuffer_T *VkCommandBuffer;
typedef struct VkPhysicalDevice_T *VkPhysicalDevice;
typedef struct VkDevice_T *VkDevice;
typedef struct VkInstance_T *VkInstance;
typedef uint64_t VkDeviceSize;
typedef enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2 } VkResult;
typedef struct { int sType; VkDeviceSize size; uint32_t usage; } VkBufferCreateInfo;
enum { VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO = 12, VK_BUFFER_USAGE_TRANSFER_SRC_BIT = 1, VK_BUFFER_USAGE_TRANSFER_DST_BIT = 2,
       VK_API_VERSION_1_3 = 1 << 22 | 3 << 12 };
typedef struct VmaAllocator_T { int id; } *VmaAllocator;
typedef struct VmaPool_T *VmaPool;
typedef struct VmaAllocation_T *VmaAllocation;
typedef struct { int usage; uint32_t flags; VmaPool pool; } VmaAllocationCreateInfo;
typedef struct { uint64_t blockSize; size_t minBlockCount; uint32_t memoryTypeIndex; } VmaPoolCreateInfo;
typedef struct { void *pMappedData; } VmaAllocationInfo;
typedef struct { VkPhysicalDevice physicalDevice; VkDevice device; VkInstance instance; uint32_t vulkanApiVersion; } VmaAllocatorCreateInfo;
enum { VMA_MEMORY_USAGE_AUTO_PREFER_HOST = 1, VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT = 1,
       VMA_ALLOCATION_CREATE_MAPPED_BIT = 2, VMA_ALLOCATION_CREATE_DEDICATED_MEMORY_BIT = 4 };
"""


@pytest.fixture(scope="module")
def past(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "fake_vma.h": FAKE_VMA,
        "types.c": srccut.between(
            UPLOAD, "typedef struct { VkBuffer buf; VmaAllocation alloc;", "enum { DEAD_IMAGE = 1"
        ),
        "staging.c": "#define VK_WHOLE_SIZE (~0ULL)\n"
        + srccut.function(UPLOAD, "static void flush_staging(")
        + srccut.function(UPLOAD, "static void free_staging(")
        + srccut.between(UPLOAD, "static VmaAllocator past_cap_vma(", "VkResult vk_mem_past_cap(")
        + srccut.function(UPLOAD, "VkResult vk_mem_past_cap(")
        + srccut.function(UPLOAD, "VkResult vk_mem_past_cap_image(")
        + srccut.function(UPLOAD, "static void *staging("),
    }
    return srccut.build(tmp_path_factory.mktemp("past"), PAST, cuts, name="past")


@pytest.mark.parametrize(
    ("cap", "room", "end"),
    [
        (
            6400,
            1,
            ["needed: made", "flushed in allocator 2", "freed in allocator 2"],
        ),  # the cap is ours: past it, and back to where it came from
        (6400, 0, ["FATAL: vk: staging buffer of 67010560 bytes failed (-2)"]),
        (0, 1, ["FATAL: vk: staging buffer of 67010560 bytes failed (-2)"]),  # no cap of ours: the driver is full
    ],
)
def test_a_batchs_staging_goes_past_our_cap_before_the_game_stops(
    past: Path, cap: int, room: int, end: list[str]
) -> None:
    """#1475: a BC-250 with GBs free ended in `staging buffer of 67010560 bytes failed (-2)` under our cap of 6400 MiB."""
    r = srccut.run(past, str(cap), str(room))
    lines = r.stdout.splitlines()
    assert lines[0] == "tried: none" and lines[-len(end) :] == end, r.stdout + r.stderr


def test_an_image_the_game_needs_goes_past_our_cap(past: Path) -> None:
    made = srccut.run(past, "2000", "1", "image").stdout.splitlines()
    assert made[0] == "image in allocator 2, its own memory 1" and made[-1] == "0 from allocator 2"
    assert srccut.run(past, "2000", "0", "image").stdout.splitlines()[-1] == "-2 from allocator 2"
    assert srccut.run(past, "0", "1", "image").stdout == "-2 from allocator 1\n"  # no cap of ours: nothing to go past
