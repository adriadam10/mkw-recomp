"""The memory layer's device class, mode and census in runtime/gfx/vk/mem/vk_mem_log.c, cut from the real source with
the device's heaps, the pools and the logs scripted:

- the device class: discrete only for a discrete GPU with a device-local heap of 1 GiB or more beside host memory;
  integrated, virtual and all-device-local GPUs are uma. Discrete defaults to the mirror mode, uma to import;
  MKW_MEMORY picks one, an unknown value is auto.
- shadow storage: off on Windows unless MKW_SHADOW; on elsewhere except NVIDIA's driver on a discrete GPU (#641);
  shadow_live follows it (#438, #628: a pool whose import failed got a zero buffer).
- the vram report a failed shadow or chunk asks for under pool_lock comes at the next census, once (7fd358ec: the
  report taken there froze the game); MKW_VRAM_LOG sets a period.
- the census: pools grouped by kind and flags at frames 600 and 1800, the traffic per frame since frame 1200,
  counted per thread (MKW_COUNT_LOCAL) and flushed into it.
- VRAM in use: VMA's device-local blocks on a discrete GPU, the driver's usage otherwise, against the driver's budget.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_log.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_log.c"
WINDOWS = os.name == "nt"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Vulkan and VMA, as far as the cut uses them
typedef uint32_t VkMemoryPropertyFlags;
enum { VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1, VK_MEMORY_HEAP_MULTI_INSTANCE_BIT = 2 };
enum { VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 2, VK_MEMORY_PROPERTY_HOST_COHERENT_BIT = 4,
       VK_MEMORY_PROPERTY_HOST_CACHED_BIT = 8, VK_MEMORY_PROPERTY_LAZILY_ALLOCATED_BIT = 16 };
enum { VK_PHYSICAL_DEVICE_TYPE_OTHER, VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU, VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU,
       VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU, VK_PHYSICAL_DEVICE_TYPE_CPU };
enum { VK_DRIVER_ID_AMD_PROPRIETARY = 1, VK_DRIVER_ID_NVIDIA_PROPRIETARY = 4, VK_DRIVER_ID_MESA_RADV = 3 };
enum { VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_BUDGET_PROPERTIES_EXT = 1, VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MEMORY_PROPERTIES_2 = 2 };
#define VK_MAX_MEMORY_HEAPS 16
typedef struct { uint64_t size; uint32_t flags; } VkMemoryHeap;
typedef struct { VkMemoryPropertyFlags propertyFlags; uint32_t heapIndex; } VkMemoryType;
typedef struct {
    uint32_t memoryTypeCount;
    VkMemoryType memoryTypes[32];
    uint32_t memoryHeapCount;
    VkMemoryHeap memoryHeaps[VK_MAX_MEMORY_HEAPS];
} VkPhysicalDeviceMemoryProperties;
typedef struct { int deviceType; char deviceName[256]; } VkPhysicalDeviceProperties;
typedef struct { int sType; void *pNext; uint64_t heapBudget[VK_MAX_MEMORY_HEAPS], heapUsage[VK_MAX_MEMORY_HEAPS]; } VkPhysicalDeviceMemoryBudgetPropertiesEXT;
typedef struct { int sType; void *pNext; VkPhysicalDeviceMemoryProperties memoryProperties; } VkPhysicalDeviceMemoryProperties2;
typedef struct { struct { uint64_t blockBytes; } statistics; } VmaBudget;
typedef struct { VkPhysicalDeviceMemoryProperties mem_props; int has_memory_budget; void *phys, *vma; } VkCtx;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint64_t usage[VK_MAX_MEMORY_HEAPS], budget[VK_MAX_MEMORY_HEAPS], vma_blocks[VK_MAX_MEMORY_HEAPS];
static void vkGetPhysicalDeviceMemoryProperties2(void *p, VkPhysicalDeviceMemoryProperties2 *p2) {
    (void)p;
    p2->memoryProperties = ctx.mem_props;
    VkPhysicalDeviceMemoryBudgetPropertiesEXT *b = p2->pNext;
    memcpy(b->heapBudget, budget, sizeof budget), memcpy(b->heapUsage, usage, sizeof usage);
}
static void vmaGetHeapBudgets(void *v, VmaBudget *b) {
    (void)v;
    for (int i = 0; i < VK_MAX_MEMORY_HEAPS; i++) b[i].statistics.blockBytes = vma_blocks[i];
}
static struct { int driver_id; } vk_caps;

// the runtime around it
#define RT_TRACE_PERF 1
static int rt_trace;
static int rt_ab(void) { return 0; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static const char *cfg_get(const char *k) { return getenv(k); }
static const char *cfg_value(const char *k) { const char *v = getenv(k); return v ? v : "auto"; }
static int rt_knob(const char *name, const char *def) {
    char k[64];
    snprintf(k, sizeof k, "MKW_%s", name);
    const char *v = getenv(k);
    return atoi(v && *v ? v : def);
}
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    printf("log: ");
    vprintf(f, ap);
    printf("\n");
    va_end(ap);
}
static int64_t plat_xchg64(volatile int64_t *p, int64_t v) { int64_t o = *p; *p = v; return o; }
static void plat_add64(volatile int64_t *p, int64_t v) { *p += v; }
typedef struct { void *p; } PlatMutex;
static PlatMutex pool_lock;
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }

// the memory layer's state and its other logs, printed when called
enum { VK_MCLS_NONE, VK_MCLS_HOST_NOACC, VK_MCLS_HOST_UNC, VK_MCLS_HOST_CACHED, VK_MCLS_DEVICE, VK_MCLS_SCRATCH, VK_MCLS_N };
enum { VK_MUSE_VERTEX, VK_MUSE_INDEX, VK_MUSE_UNIFORM, VK_MUSE_STORAGE, VK_MUSE_INDIRECT, VK_MUSE_COPY_SRC, VK_MUSE_GPU_WRITE,
       VK_MUSE_CPU_READ, VK_MUSE_N };
enum { POOL_IMPORT = 1, POOL_PHYS, POOL_VIRT };
typedef struct PoolRec { int kind; uint32_t flags; uint64_t size; } PoolRec;
typedef struct { void *buf; } pidx_ent;
static struct { pidx_ent *e; int n; } pool_index;
static int32_t n_import_failures;
int vk_mirror_on, mirror_verify, mirror_gap, presnap_period_mode, mirror_cpu_gen, shadow_cpu_gen, freeze_idle;
int ww_vol_mode, ww_vol_run, ww_vol_reset, shadow_on, shadow_live, vk_dirty_census, read_traps, wb_defer;
static void mem_early_log(uint64_t f) { (void)f; }
static void vk_pool_diag_log(uint64_t f) { (void)f; }
static void vram_log(uint64_t f) { printf("vram %llu\n", (unsigned long long)f); }
static void dirty_frame(uint64_t f) { (void)f; }
static void mirror_log(uint64_t f) { (void)f; }
static int ahead = -1;
static void rt_ahead_fits(int yes) { ahead = yes; }   // core/base/ahead.c
static void shadow_log(uint64_t f) { (void)f; }
static void zc_log(uint64_t f) { (void)f; }

#include "log.inc"

static void heap(uint32_t i, uint64_t mib, uint32_t flags) {
    ctx.mem_props.memoryHeaps[i].size = mib << 20, ctx.mem_props.memoryHeaps[i].flags = flags;
    if (i + 1 > ctx.mem_props.memoryHeapCount) ctx.mem_props.memoryHeapCount = i + 1;
}
static void quiet_mode(void) {
    printf("mirror %d verify %d shadow %d live %d gap %d freeze %d ahead %d\n", vk_mirror_on, mirror_verify, shadow_on,
           shadow_live, mirror_gap, freeze_idle, ahead);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    if (!strcmp(s, "class")) {   // argv[2]: discrete, discrete-small, integrated, all-local, virtual; argv[3] driver id
        VkPhysicalDeviceProperties p = {VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU, "GPU"};
        const char *w = argv[2];
        heap(0, !strcmp(w, "discrete-small") ? 512 : 8192, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT);
        heap(1, 16384, !strcmp(w, "all-local") ? VK_MEMORY_HEAP_DEVICE_LOCAL_BIT : 0);
        if (!strcmp(w, "integrated")) p.deviceType = VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
        if (!strcmp(w, "virtual")) p.deviceType = VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU;
        vk_caps.driver_id = atoi(argv[3]);
        vk_mem_class_log(&p, &ctx.mem_props);
        quiet_mode();
    }
    if (!strcmp(s, "census")) {   // frames 1 to argv[2]; argv[3]: a frame where a vram report is asked for
        int upto = atoi(argv[2]), ask = argc > 3 ? atoi(argv[3]) : -1;
        static PoolRec r[3] = {{POOL_IMPORT, 0x6, 3 << 20}, {POOL_IMPORT, 0x6, 1 << 20}, {POOL_PHYS, 0x100, 8 << 20}};
        static pidx_ent e[3] = {{&r[0]}, {&r[1]}, {&r[2]}};
        pool_index.e = e, pool_index.n = 3;
        for (int f = 1; f <= upto; f++) {
            if (f == ask) vram_log_later();
            if (f > 1200) vk_mem_count(VK_MCLS_DEVICE, VK_MUSE_UNIFORM, 1 << 20), vk_mem_count_flush();
            vk_mem_census((uint64_t)f);
        }
    }
    if (!strcmp(s, "vram")) {   // device-local heap 0 (8 GiB), host heap 1; argv[2] discrete or uma; argv[3] budget ext
        heap(0, 8192, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT), heap(1, 16384, 0);
        g_discrete = !strcmp(argv[2], "discrete");
        ctx.has_memory_budget = atoi(argv[3]);
        usage[0] = 7000ull << 20, budget[0] = 7500ull << 20, vma_blocks[0] = 3300ull << 20;
        usage[1] = 999ull << 20, budget[1] = 999ull << 20, vma_blocks[1] = 999ull << 20;
        uint64_t used, b;
        int exact;
        int ok = vk_mem_vram(&used, &b, &exact);
        printf("ok %d used %llu budget %llu exact %d\n", ok, (unsigned long long)(used >> 20), (unsigned long long)(b >> 20), exact);
    }
    if (!strcmp(s, "flags")) {
        char b[160];
        flag_names((uint32_t)strtoul(argv[2], NULL, 0), b, sizeof b);
        printf("%s\n", b);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "log.inc": srccut.between(
            SOURCE,
            "// ---------------------------------------------------------------- census",
            "// With MKW_TRACE=perf every 600",
        )
        + srccut.function(SOURCE, "static void mirror_mode(")
        + srccut.function(SOURCE, "void vk_mem_class_log(")
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("vk_mem_log"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str, env: dict[str, str] | None = None) -> list[str]:
    keys = ("MKW_MEMORY", "MKW_SHADOW", "MKW_VRAM_LOG", "MKW_VRAM_USED", "MKW_COUNT_LOCAL")
    old = {k: os.environ.pop(k, None) for k in keys}
    os.environ.update(env or {})
    try:
        r = srccut.run(exe, *args)
    finally:
        for k in keys:
            os.environ.pop(k, None)
            if old[k] is not None:
                os.environ[k] = old[k]
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def mode_line(exe: Path, kind: str, driver: str = "3", **env: str) -> tuple[str, str]:
    lines = out(exe, "class", kind, driver, env=env)
    return lines[0].split(" (", 1)[0].removeprefix("log: mem: class "), lines[-1]


@pytest.mark.parametrize(
    ("kind", "cls"),
    [
        ("discrete", "discrete"),
        ("discrete-small", "uma"),
        ("integrated", "uma"),
        ("all-local", "uma"),
        ("virtual", "uma"),
    ],
)
def test_device_class(exe: Path, kind: str, cls: str) -> None:
    assert mode_line(exe, kind)[0] == cls


def test_discrete_defaults_to_mirror_and_uma_to_import(exe: Path) -> None:
    shadow = "0 live 0" if WINDOWS else "1 live 1"
    assert mode_line(exe, "discrete")[1] == f"mirror 1 verify 0 shadow {shadow} gap 2 freeze 60 ahead {int(WINDOWS)}"
    assert mode_line(exe, "integrated")[1] == f"mirror 0 verify 0 shadow {shadow} gap 2 freeze 60 ahead 0"


@pytest.mark.parametrize(
    ("value", "mirror", "verify"), [("import", 0, 0), ("mirror", 1, 0), ("verify", 1, 1), ("bogus", 1, 0)]
)
def test_mkw_memory_picks_the_mode(exe: Path, value: str, mirror: int, verify: int) -> None:
    line = mode_line(exe, "discrete", MKW_MEMORY=value)[1]
    assert line.startswith(f"mirror {mirror} verify {verify} ")


def test_shadow_defaults_and_its_live_flag(exe: Path) -> None:
    # #641: NVIDIA's own driver on a discrete GPU imports; Windows only with MKW_SHADOW. shadow_live follows (#438)
    nv = mode_line(exe, "discrete", "4")[1]
    assert " shadow 0 live 0 " in nv
    assert " shadow 1 live 1 " in mode_line(exe, "discrete", "4", MKW_SHADOW="1")[1]
    assert " shadow 0 live 0 " in mode_line(exe, "integrated", "3", MKW_SHADOW="0")[1]
    if not WINDOWS:
        assert " shadow 1 live 1 " in mode_line(exe, "integrated", "4")[1]  # NVIDIA's driver but not discrete


def test_the_game_a_frame_ahead_needs_mirrors_and_no_shadow(exe: Path) -> None:  # MKW_GAME_AHEAD
    assert mode_line(exe, "discrete", "4")[1].endswith(" ahead 1")  # NVIDIA's own driver, also on Linux
    assert mode_line(exe, "discrete", "4", MKW_SHADOW="1")[1].endswith(" ahead 0")
    assert mode_line(exe, "discrete", "4", MKW_MEMORY="import")[1].endswith(" ahead 0")
    assert mode_line(exe, "integrated", "3", MKW_SHADOW="0")[1].endswith(" ahead 0")
    assert mode_line(exe, "integrated", "3", MKW_SHADOW="0", MKW_MEMORY="mirror")[1].endswith(" ahead 1")


def test_a_vram_report_asked_under_the_pool_lock_comes_at_the_next_census(exe: Path) -> None:
    # 7fd358ec: asked at frame 5, logged by frame 5's census and not again
    assert out(exe, "census", "10", "5") == ["vram 5"]
    assert out(exe, "census", "10") == []


def test_mkw_vram_log_period(exe: Path) -> None:
    assert [ln for ln in out(exe, "census", "10", env={"MKW_VRAM_LOG": "4"}) if ln.startswith("vram")] == [
        "vram 4",
        "vram 8",
    ]


def test_census_groups_pools_and_counts_traffic_since_frame_1200(exe: Path) -> None:
    lines = out(exe, "census", "1800")
    assert lines[0] == (
        "log: mem: census at frame 600: import 2 pools 4.0 MiB (0 backing failures so far), physical 1 pools 8.0 MiB, "
        "virtual 0 pools 0.0 MiB of address space"
    )
    assert lines[1] == "log: mem:   import 0x6 CPU_UNCACHED|CPU_CACHED: 2 pools, 4.0 MiB"
    assert lines[2] == "log: mem:   physical 0x100 PHYSICAL: 1 pools, 8.0 MiB"
    # 1 MiB of uniform ranges a frame on device memory, frames 1201-1800
    at = lines.index("log: mem: census at frame 1800: import 2 pools 4.0 MiB (0 backing failures so far), physical 1 "
                     "pools 8.0 MiB, virtual 0 pools 0.0 MiB of address space")  # fmt: skip
    assert lines[at + 3].startswith("log: mem: traffic per frame over 600 frames")
    assert lines[at + 7] == "log: mem:   device: 0.00 0.00 1.00 0.00 0.000 0.00 0.00 0.000"


def test_shared_counts_without_count_local(exe: Path) -> None:
    lines = out(exe, "census", "1800", env={"MKW_COUNT_LOCAL": "0"})
    assert "log: mem:   device: 0.00 0.00 1.00 0.00 0.000 0.00 0.00 0.000" in lines


@pytest.mark.parametrize(
    ("args", "line", "env"),
    [
        # discrete: VMA's own device-local blocks, not the driver's usage (which counts imported host memory)
        (("discrete", "1"), "ok 1 used 3300 budget 7500 exact 1", {}),
        (("uma", "1"), "ok 1 used 7000 budget 7500 exact 1", {}),
        (("discrete", "1"), "ok 1 used 7000 budget 7500 exact 1", {"MKW_VRAM_USED": "driver"}),
        # no budget extension: VMA's blocks against the heap's size, not exact
        (("uma", "0"), "ok 1 used 3300 budget 8192 exact 0", {}),
    ],
)
def test_vram_in_use(exe: Path, args: tuple[str, str], line: str, env: dict[str, str]) -> None:
    assert out(exe, "vram", *args, env=env)[-1] == line


def test_flag_names(exe: Path) -> None:
    assert out(exe, "flags", "0x26") == ["CPU_UNCACHED|CPU_CACHED|GPU_CACHED"]
    assert out(exe, "flags", "0") == ["none"]
