"""The prefetch thread of runtime/gfx/vk/tex/vk_tex_prefetch.c (pf_main, MKW_TEX_PREFETCH), cut from the real source and
run over a fake clock, a scripted race and a queue of registrations:

- while a race runs the thread makes nothing and counts the pause, 250 ms at a time; the queue waits and is made once
  the race ends (d8151502, #1023: the grind cost the 4-player game thread ~5 ms a frame).
- out of a race, each texture waits PF_DELAY_NS (300 ms) after its registration, in registration order, and one
  already due is made at once.
- near the VRAM budget (tex_pf_room) a texture is made ahead only while the blocks hold PF_SPARE free beside it, and then
  its image (image_in_gaps, vk_tex_image.c) takes a gap in a VRAM block or none: no new block, no system memory (nor a pool there), and it goes back when what
  it really takes leaves the draws less than PF_SPARE.
- the room is asked again after the wait for the batch before it: the draws may have taken it.
- one it made can be copied from (vk_tex_same.c) once the cache has it, under the texture lock.
- MKW_TEX_PREFETCH unset makes textures ahead at their binds on NVIDIA only, the vendor it was measured on; a value that
  is none of its own warns and leaves the default.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_prefetch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_prefetch.c"
IMAGE = ROOT / "runtime/gfx/vk/tex/vk_tex_image.c"

HARNESS = r"""
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatOnce, PlatMutex, PlatCond;
#define PLAT_ONCE_INIT 0
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
#define PF_QUEUE 8
#define PF_SEEN 16
#define PF_DELAY_NS 300000000ull
typedef struct { int id; } tex_t;
static _Thread_local int tex_pf_thread;

static uint64_t clock_ns, race_until_ns;
static jmp_buf idle;
static void plat_thread_background(void) {}
static void tex_par_solo_here(void) {}
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint64_t plat_now_ns(void) { return clock_ns; }
static void plat_sleep_ns(uint64_t ns) { clock_ns += ns; }
static int race_scene_on(void) { return clock_ns < race_until_ns; }

#include "pf.inc"

static void pf_log(void) {}
static void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, int ms) { (void)c, (void)m, (void)ms; longjmp(idle, 1); }
static void prefetch_one(const tex_t *t) { printf("made %d %llu\n", t->id, (unsigned long long)(clock_ns / 1000000)); }

#include "main.inc"

int main(int argc, char **argv) {
    race_until_ns = (uint64_t)atoll(argv[1]) * 1000000ull;
    static struct { tex_t t; uint64_t at; } q[PF_QUEUE];
    PF.q = (void *)q;
    for (int i = 2; i < argc; i++)   // registration times in ms
        q[PF.n].t.id = i - 1, q[PF.n].at = (uint64_t)atoll(argv[i]) * 1000000ull, PF.n++;
    if (!setjmp(idle)) pf_main(NULL);
    printf("paused %llu\n", (unsigned long long)PF.race_paused_ms);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "static struct {\n    PlatOnce once;", "// A capture replay has no game heap")
    state += "static void pf_log(void);\nstatic void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, int ms);\n"
    state += "static void prefetch_one(const tex_t *t);\n"
    main = srccut.function(SOURCE, "static void pf_main(")
    return srccut.build(tmp_path_factory.mktemp("pf"), HARNESS, {"pf.inc": state, "main.inc": main})


def run(exe: Path, *args: int) -> list[str]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_nothing_is_made_while_a_race_runs(exe: Path) -> None:
    assert run(exe, 1000, 0, 100) == ["made 1 1000", "made 2 1000", "paused 1000"]  # d8151502, #1023


def test_out_of_a_race_each_waits_its_delay(exe: Path) -> None:
    assert run(exe, 0, 0, 100, 1000) == ["made 1 300", "made 2 400", "made 3 1300", "paused 0"]


ROOM = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t flags; uint64_t size; } Heap;
typedef struct { uint32_t propertyFlags; } Type;
typedef struct { struct { uint32_t memoryHeapCount; Heap memoryHeaps[2]; Type memoryTypes[2]; } mem_props; void *vma; } VkCtx;
typedef struct { uint64_t blockBytes, allocationBytes; } VmaStatistics;
typedef struct { VmaStatistics statistics; uint64_t usage, budget; } VmaBudget;
typedef void *VmaPool, *VmaAllocation;
typedef int VkResult, VkImage, VkImageCreateInfo;
typedef struct { uint32_t flags, requiredFlags; VmaPool pool; } VmaAllocationCreateInfo;
enum { VK_MAX_MEMORY_HEAPS = 16, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1,
       VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT = 2, VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, VK_NULL_HANDLE = 0, TEX_PLACE_POOL = 1, TEX_PLACE_DEFAULT = 0 };
static VkCtx ctx = {.mem_props = {2, {{0, 16000ull << 20}, {VK_MEMORY_HEAP_DEVICE_LOCAL_BIT, 6000ull << 20}},
                                  {{0}, {VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT}}}};
static VmaBudget heap[2];
static VkCtx *vk_ctx(void) { return &ctx; }
static void vmaGetHeapBudgets(void *a, VmaBudget *b) { (void)a; memcpy(b, heap, sizeof heap); }
static uint32_t tex_pool_type = 1;
static int tl_place, pool_gap, vram_gap;
static uint64_t image_size;
static VkResult vmaFindMemoryTypeIndexForImageInfo(void *a, const VkImageCreateInfo *c, const VmaAllocationCreateInfo *i,
                                                   uint32_t *t) { (void)a, (void)c, (void)i; *t = 1; return VK_SUCCESS; }
// VMA: without NEVER_ALLOCATE a new block, without a required type system memory
static VkResult vmaCreateImage(void *a, const VkImageCreateInfo *c, const VmaAllocationCreateInfo *i, VkImage *img,
                               VmaAllocation *al, void *info) {
    (void)a, (void)c, (void)info;
    if (i->pool ? pool_gap : vram_gap) {
        heap[1].statistics.allocationBytes += image_size, *img = 1, *al = &ctx;
        return VK_SUCCESS;
    }
    if (!(i->flags & VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT)) { printf("new block "); return VK_SUCCESS; }
    if (!i->pool && !(i->requiredFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { printf("system memory "); return VK_SUCCESS; }
    return VK_ERROR_OUT_OF_DEVICE_MEMORY;
}
static void vmaDestroyImage(void *a, VkImage img, VmaAllocation al) {
    (void)a;
    if (img != 1 || al != &ctx) abort();
    heap[1].statistics.allocationBytes -= image_size;
    printf("given back ");
}

#include "room.inc"
#include "gaps.inc"

int main(int argc, char **argv) {
    if (argc == 5) {   // MiB: VRAM use, allocated in its blocks, the texture; its budget
        heap[1] = (VmaBudget){{strtoull(argv[1], 0, 10) << 20, strtoull(argv[2], 0, 10) << 20},
                              strtoull(argv[1], 0, 10) << 20, strtoull(argv[4], 0, 10) << 20};
        printf("%d\n", tex_pf_room(strtoull(argv[3], 0, 10) << 20));
        return 0;
    }
    // a gap in the pool, in VRAM's other blocks; is the pool's memory VRAM; MiB: free in the blocks, what the image takes
    pool_gap = atoi(argv[1]), vram_gap = atoi(argv[2]);
    ctx.mem_props.memoryTypes[1].propertyFlags = atoi(argv[3]) ? VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT : 0;
    uint64_t used = (4608ull - strtoull(argv[4], 0, 10)) << 20;
    heap[1] = (VmaBudget){{4608ull << 20, used}, 4608ull << 20, 5000ull << 20};
    image_size = strtoull(argv[5], 0, 10) << 20;
    VmaAllocationCreateInfo ai = {0};
    VkImageCreateInfo ci = 0;
    VkImage img = 0;
    VmaAllocation al = 0;
    VkResult r = image_in_gaps(&ctx, &ctx, &ci, &ai, &img, &al);
    if (r != VK_SUCCESS && (img || al || heap[1].statistics.allocationBytes != used)) printf("leaked ");
    printf("%s\n", r != VK_SUCCESS ? "none" : tl_place == TEX_PLACE_POOL ? "pool" : "vram");
    return 0;
}
"""


@pytest.fixture(scope="module")
def room(tmp_path_factory: pytest.TempPathFactory) -> Path:
    names = ("static const VmaBudget *vram_budget(", "int tex_pf_room(")
    cut = srccut.between(SOURCE, "#define PF_VRAM_PCT", "// Pace:") + "".join(srccut.function(SOURCE, n) for n in names)
    gaps = srccut.function(IMAGE, "static VkResult image_in_gaps(")
    return srccut.build(tmp_path_factory.mktemp("room"), ROOM, {"room.inc": cut, "gaps.inc": gaps})


@pytest.mark.parametrize(
    ("use", "allocated", "size", "budget", "expected"),
    [
        (3000, 2990, 8, 5000, "1"),  # under 80 % of the budget
        (4608, 3850, 8, 5000, "2"),  # past it, 758 MiB free inside the blocks: nothing was made ahead there before
        (4608, 4300, 8, 5000, "2"),  # 308 MiB: this one still leaves 300
        (4608, 4300, 9, 5000, "0"),
        (4608, 4600, 1, 5000, "0"),
        (4608, 4608, 1, 0, "1"),  # no budget known
    ],
)
def test_near_the_budget_only_the_free_space_of_the_blocks(
    room: Path, use: int, allocated: int, size: int, budget: int, expected: str
) -> None:
    assert run(room, use, allocated, size, budget) == [expected]


@pytest.mark.parametrize(
    ("pool", "vram", "local", "free", "takes", "expected"),
    [
        (1, 1, 1, 700, 8, "pool"),
        (0, 1, 1, 700, 8, "vram"),
        (0, 0, 1, 700, 8, "none"),
        (1, 1, 0, 700, 8, "vram"),  # a pool in system memory is not used, whatever gap it has
        (1, 0, 0, 700, 8, "none"),
        (1, 1, 1, 308, 8, "pool"),  # leaves the 300 MiB
        (1, 1, 1, 308, 16, "given back none"),  # 4 MiB of storage the sieve let through: its image takes more
        (0, 1, 1, 308, 16, "given back none"),
    ],
)
def test_a_texture_made_ahead_near_the_budget_takes_a_gap_or_nothing(
    room: Path, pool: int, vram: int, local: int, free: int, takes: int, expected: str
) -> None:
    assert run(room, pool, vram, local, free, takes) == [expected]


ONE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct { uint64_t addr; } TexKey;
typedef struct { struct { int format; } d; struct { uint64_t size; } L; } tex_t;
typedef struct { int astc_bw, depth, stencil; } TexVkFormat;
enum { PF_OFF, PF_REGISTERED, PF_CREATE, PF_AHEAD };
typedef struct { int unused; } Tex;
static struct { uint64_t skipped, skip_there, skip_mem, skip_vram, skip_watch, failed, fail_create; int on; } PF;
static int tex_pf_gaps, tex_pf_failed, waited, before, after;
static void make_key(const tex_t *t, TexKey *k) { (void)t; k->addr = 1; }
static void lock(void) {}
static void unlock(void) {}
static int present_at(const TexKey *k) { (void)k; return 0; }
static int readable(uint64_t a, uint64_t n) { (void)a, (void)n; return 1; }
static int tex_pf_room(uint64_t n) { (void)n; return waited ? after : before; }
static int tex_vk_format(int f, TexVkFormat *o) { (void)f, (void)o; return 1; }
static void pace_wait(void) { waited = 1; }
static uint64_t plat_now_ns(void) { return 0; }
static int vk_mem_changed(uint64_t a, uint64_t n, int x, uint32_t *g) { (void)a, (void)n, (void)x, (void)g; return 0; }
static Tex *create_tex(const tex_t *t, const TexKey *k, int only) {
    (void)t, (void)k, (void)only;
    printf("%s\n", tex_pf_gaps ? "gaps" : "anywhere");
    return NULL;
}

static int vk_astc_gpu(void) { return 1; }
static void vk_upq_enter(void) {}
#define PF_ADD(f, n) __atomic_add_fetch(&PF.f, (uint64_t)(n), __ATOMIC_RELAXED)

#include "one.inc"
    (void)e, (void)t0;
    return 0;
}

int main(int argc, char **argv) {
    (void)argc;
    before = atoi(argv[1]), after = atoi(argv[2]), PF.on = PF_REGISTERED;
    tex_pf_make(&(tex_t){0}, 0);
    printf("skipped %d\n", (int)PF.skip_vram);
    return 0;
}
"""


PUT = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct { uint64_t addr; } TexKey;
typedef struct Tex { int uploaded, filed; uint8_t pf, pf_init; uint32_t checked, seen; struct Tex *next_at; } Tex;
static struct { Tex *e; } by_addr, by_key;
static int locked, tex_pf_failed, there;
static uint32_t submit_epoch = 9;
static void lock(void) { locked = 1; }
static void unlock(void) { locked = 0; }
static int present_at(const TexKey *k) { (void)k; return there; }
#define nvn_hm_put(m, k, v) ((void)(k), (m)->e = (v))
static void tex_gen_bump(uint64_t a) { (void)a; }
static void tex_same_note(Tex *e) { e->filed = locked && by_key.e == e; }   // under the lock, once others can find it
#include "put.inc"

int main(int argc, char **argv) {
    (void)argc;
    Tex e = {.uploaded = 1};
    there = atoi(argv[1]);
    TexKey k = {1};
    pf_put(&e, &k, 0);
    printf("%s, %s\n", by_key.e ? "in the cache" : "left out", e.filed ? "filed" : "not filed");
    return 0;
}
"""


def test_a_texture_made_ahead_is_a_source_once_the_cache_has_it(tmp_path: Path) -> None:
    exe = srccut.build(
        tmp_path,
        PUT,
        {"put.inc": srccut.function(SOURCE, "static int pf_put(")},
    )
    assert run(exe, 0) == ["in the cache, filed"]
    assert run(exe, 1) == ["left out, not filed"]


@pytest.fixture(scope="module")
def one(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "int tex_pf_make(", "    if (pace) pace_count(")
    return srccut.build(tmp_path_factory.mktemp("one"), ONE, {"one.inc": cut})


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (1, 1, ["anywhere", "skipped 0"]),
        (1, 2, ["gaps", "skipped 0"]),  # past the limit during the wait
        (2, 0, ["skipped 1"]),
        (0, 1, ["skipped 1"]),
    ],
)
def test_the_room_is_asked_again_after_the_wait(one: Path, before: int, after: int, expected: list[str]) -> None:
    assert run(one, before, after) == expected


def test_the_upload_knows_the_generation_its_storage_was_read_from() -> None:
    # vk_tex_keep.c tex_keep_read asks what was written since: from 0, every page was, and no hash was ever kept
    make = srccut.function(SOURCE, "int tex_pf_make(")
    assert "e->wgen = gen;" in make.partition("e->t = *t;")[2].partition("upload_first(e)")[0]


MODE = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { PF_OFF, PF_REGISTERED, PF_CREATE, PF_AHEAD };
static const char *cfg_get(const char *k) { return getenv(k); }
static void rt_log(const char *f, ...) { printf(strstr(f, "budget") ? "small " : "warned "); }
#include "mode.inc"
int main(int argc, char **argv) {
    (void)argc;
    static const char *const names[] = {"off", "registered", "create", "ahead"};
    puts(names[vk_tex_prefetch_mode((uint32_t)strtoul(argv[1], NULL, 0), strtoull(argv[2], NULL, 10) << 20)]);
    return 0;
}
"""
NVIDIA, AMD, INTEL = "0x10de", "0x1002", "0x8086"


@pytest.fixture(scope="module")
def mode_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    limit = next(ln for ln in SOURCE.read_text(encoding="utf-8").splitlines() if ln.startswith("#define PF_AHEAD_VRAM"))
    cut = {"mode.inc": limit + "\n" + srccut.function(SOURCE, "int vk_tex_prefetch_mode(")}
    return srccut.build(tmp_path_factory.mktemp("pfmode"), MODE, cut)


@pytest.mark.parametrize(
    ("vendor", "value", "says"),
    [
        (NVIDIA, None, "ahead"),
        (NVIDIA, "", "ahead"),
        (AMD, None, "off"),
        (INTEL, None, "off"),
        (AMD, "bind", "ahead"),
        (NVIDIA, "0", "off"),
        (NVIDIA, "1", "registered"),
        (AMD, "create", "create"),
        (AMD, "2", "create"),
        (NVIDIA, "on", "warned ahead"),
        (AMD, "1x", "warned off"),
    ],
)
def test_the_mode(mode_exe: Path, monkeypatch: pytest.MonkeyPatch, vendor: str, value: str | None, says: str) -> None:
    monkeypatch.delenv("MKW_TEX_PREFETCH", raising=False)
    if value is not None:
        monkeypatch.setenv("MKW_TEX_PREFETCH", value)
    assert srccut.run(mode_exe, vendor, "7424").stdout.strip() == says


@pytest.mark.parametrize(
    ("budget", "value", "says"),
    [
        ("11264", None, "ahead"),
        ("7424", None, "ahead"),  # an 8 GB card's budget at start: 22 -> 10 late frames
        ("3328", None, "small off"),  # a 4 GB card's: 21 -> 23
        ("5376", None, "ahead"),  # a 6 GB card's: 21 -> 15
        ("4300", None, "small off"),  # 5 GB: not measured
        ("0", None, "small off"),  # not known
        ("3328", "bind", "ahead"),  # asked for
        ("3328", "0", "off"),
    ],
)
def test_the_default_needs_a_card_it_was_seen_to_help(
    mode_exe: Path, monkeypatch: pytest.MonkeyPatch, budget: str, value: str | None, says: str
) -> None:
    monkeypatch.delenv("MKW_TEX_PREFETCH", raising=False)
    if value is not None:
        monkeypatch.setenv("MKW_TEX_PREFETCH", value)
    assert srccut.run(mode_exe, NVIDIA, budget).stdout.strip() == says
