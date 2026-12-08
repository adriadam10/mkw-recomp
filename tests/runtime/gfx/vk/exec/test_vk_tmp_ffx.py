"""The FSR glue of runtime/gfx/vk/exec/vk_tmp_ffx.cpp (context_for, versions_of, ffx_pick_version, vram_of, message,
surface), cut from the real source and built as C++ over stand-ins for the FidelityFX API and Vulkan types, with a fake
provider that counts the contexts it makes and lists the versions it is given:

- up to three upscaling contexts are kept, one per output size, HDR state and provider version: a frame reuses one
  whose output matches and whose maximum render size holds its own (the game's dynamic resolution renders smaller), says
  when the context changed (the dispatch then resets the history), and a fourth size sends the least recently used one
  to the completion thread (vk_tmp_defer) instead of destroying it under a submission still recording. A version is
  pinned with ffxOverrideVersion after the backend description, and the log names the provider each context got.
- the version pick, one test per row of the spec's table: the greatest (minor, patch) of the wanted major, as numbers,
  the first of equals; a name without N.N.N at its start is never picked. The library is asked for its list once per
  major (count, then ids and names); a refused or empty list, or the older single library, pins nothing.
- a context the provider refuses is no context (no dispatch on it), logged 4 times at most; the older single library
  (amd_fidelityfx_vk.dll) gets the deprecated backend descriptor, the loader the current one.
- the VRAM a context takes is logged in MiB, rounded (#880); the provider's messages become ASCII, 40 at most.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_tmp_ffx.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_tmp_ffx.cpp"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

// ---- stand-ins: Vulkan
typedef void *VkDevice, *VkPhysicalDevice, *VkImage, *VkCommandBuffer;
typedef void (*PFN_vkVoidFunction)(void);
enum VkFormat {
    VK_FORMAT_UNDEFINED, VK_FORMAT_B10G11R11_UFLOAT_PACK32, VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
    VK_FORMAT_R32_SFLOAT, VK_FORMAT_D32_SFLOAT, VK_FORMAT_D32_SFLOAT_S8_UINT, VK_FORMAT_R8G8B8A8_UNORM,
    VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_A2B10G10R10_UNORM_PACK32, VK_FORMAT_R8_UNORM
};
static PFN_vkVoidFunction vkGetDeviceProcAddr(VkDevice d, const char *n) { (void)d, (void)n; return nullptr; }
static void vkDeviceWaitIdle(VkDevice d) { (void)d; }
struct VkCtx { VkDevice device; VkPhysicalDevice phys; };
static VkCtx the_ctx = {(VkDevice)1, (VkPhysicalDevice)2};
static const VkCtx *vk_ctx() { return &the_ctx; }
struct VkTmpRes { VkImage image; VkFormat format; uint32_t w, h; };

// ---- stand-ins: the FidelityFX API
typedef void *ffxContext;
typedef uint32_t ffxReturnCode_t;
enum { FFX_API_RETURN_OK, FFX_API_RETURN_ERROR };
struct ffxApiHeader { uint64_t type; ffxApiHeader *pNext; };
typedef ffxApiHeader ffxQueryDescHeader;
typedef ffxReturnCode_t (*PfnFfxCreateContext)(ffxContext *, ffxApiHeader *, const void *);
typedef ffxReturnCode_t (*PfnFfxDestroyContext)(ffxContext *, const void *);
typedef ffxReturnCode_t (*PfnFfxConfigure)(ffxContext *, const ffxApiHeader *);
typedef ffxReturnCode_t (*PfnFfxQuery)(ffxContext *, ffxApiHeader *);
typedef ffxReturnCode_t (*PfnFfxDispatch)(ffxContext *, const ffxApiHeader *);
struct FfxApiEffectMemoryUsage { uint64_t totalUsageInBytes, aliasableUsageInBytes; };
struct FfxApiDimensions2D { uint32_t width, height; };
enum {
    FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE = 1, FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK,
    FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_VK_DEPRECATED, FFX_API_QUERY_DESC_TYPE_UPSCALE_GPU_MEMORY_USAGE,
    FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION = 1 << 4, FFX_UPSCALE_ENABLE_HIGH_DYNAMIC_RANGE = 1 << 5,
    FFX_API_MESSAGE_TYPE_ERROR = 0, FFX_API_MESSAGE_TYPE_WARNING = 1,
};
enum {
    FFX_API_SURFACE_FORMAT_UNKNOWN, FFX_API_SURFACE_FORMAT_R11G11B10_FLOAT, FFX_API_SURFACE_FORMAT_R16G16B16A16_FLOAT,
    FFX_API_SURFACE_FORMAT_R16G16_FLOAT, FFX_API_SURFACE_FORMAT_R32_FLOAT, FFX_API_SURFACE_FORMAT_R8G8B8A8_UNORM,
    FFX_API_SURFACE_FORMAT_R8G8B8A8_SRGB, FFX_API_SURFACE_FORMAT_R10G10B10A2_UNORM
};
struct ffxCreateContextDescUpscale {
    ffxApiHeader header;
    uint32_t flags;
    FfxApiDimensions2D maxRenderSize, maxUpscaleSize;
    void (*fpMessage)(uint32_t, const wchar_t *);
};
struct ffxCreateBackendVKDesc {
    ffxApiHeader header;
    struct { VkDevice vkDevice; VkPhysicalDevice vkPhysicalDevice; PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *); } deviceContext;
};
struct ffxCreateBackendVKDesc_DEPRECATED {
    ffxApiHeader header;
    VkDevice vkDevice;
    VkPhysicalDevice vkPhysicalDevice;
    PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *);
};
struct ffxQueryDescUpscaleGetGPUMemoryUsage { ffxApiHeader header; FfxApiEffectMemoryUsage *gpuMemoryUsageUpscaler; };
// the version list, the pin and the provider's name (values of the harness's own, apart from the ones above)
enum { FFX_API_QUERY_DESC_TYPE_GET_VERSIONS = 10, FFX_API_DESC_TYPE_OVERRIDE_VERSION,
       FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION };
struct VkDeviceContext {
    VkDevice vkDevice;
    VkPhysicalDevice vkPhysicalDevice;
    PFN_vkVoidFunction (*vkDeviceProcAddr)(VkDevice, const char *);
};
struct ffxQueryDescGetVersions {
    ffxApiHeader header;
    uint64_t createDescType;
    void *device;
    uint64_t *outputCount, *versionIds;
    const char **versionNames;
};
struct ffxOverrideVersion { ffxApiHeader header; uint64_t versionId; };
struct ffxQueryGetProviderVersion { ffxApiHeader header; uint64_t versionId; const char *versionName; };
struct FfxApiResourceDescription { uint32_t type, format, width, height, depth, mipCount, flags, usage; };
struct FfxApiResource { void *resource; FfxApiResourceDescription description; uint32_t state; };
enum { FFX_API_RESOURCE_TYPE_TEXTURE2D, FFX_API_RESOURCE_FLAGS_NONE, FFX_API_RESOURCE_USAGE_UAV,
       FFX_API_RESOURCE_USAGE_READ_ONLY, FFX_API_RESOURCE_STATE_COMMON };
static FfxApiResource ffxApiGetResourceVK(void *image, FfxApiResourceDescription d, uint32_t state) {
    return {image, d, state};
}

// ---- the runtime around it
static char logbuf[256];
static int nlogs;
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(logbuf, sizeof logbuf, fmt, ap);
    va_end(ap);
    nlogs++;
    printf("log %s\n", logbuf);
}
static void (*deferred_fn)(void *);
static void *deferred_arg;
static int ndeferred;
static void vk_tmp_defer(void (*fn)(void *), void *arg) { deferred_fn = fn, deferred_arg = arg, ndeferred++; }

namespace {
#include "ffx.inc"
}

// ---- a fake provider
static intptr_t next_ctx = 0x100;
static int refuse, created, destroyed;
static uint64_t last_backend, last_override, vram_bytes;
// the versions it lists (ids 1000, 1001...), whether that list fails, how often it was asked and with which device
static const char *listed[8];
static uint64_t nlisted;
static int list_fails, list_queries;
static VkDevice list_device;
static ffxReturnCode_t fake_create(ffxContext *c, ffxApiHeader *h, const void *a) {
    (void)a;
    last_backend = h->pNext ? h->pNext->type : 0;
    last_override = 0;
    for (ffxApiHeader *p = h->pNext; p; p = p->pNext)
        if (p->type == FFX_API_DESC_TYPE_OVERRIDE_VERSION) last_override = ((ffxOverrideVersion *)p)->versionId;
    if (refuse) return FFX_API_RETURN_ERROR;
    *c = (ffxContext)next_ctx++;
    created++;
    return FFX_API_RETURN_OK;
}
static ffxReturnCode_t fake_destroy(ffxContext *c, const void *a) { (void)c, (void)a; destroyed++; return 0; }
static ffxReturnCode_t fake_query(ffxContext *c, ffxApiHeader *h) {
    if (h->type == FFX_API_QUERY_DESC_TYPE_GET_VERSIONS) {
        ffxQueryDescGetVersions *q = (ffxQueryDescGetVersions *)h;
        list_queries++;
        list_device = q->device ? ((VkDeviceContext *)q->device)->vkDevice : nullptr;
        if (c || list_fails) return FFX_API_RETURN_ERROR;   // a global query: no context
        uint64_t n = nlisted;
        if (q->versionIds || q->versionNames) {
            if (n > *q->outputCount) n = *q->outputCount;
            for (uint64_t i = 0; i < n; i++) {
                if (q->versionIds) q->versionIds[i] = 1000 + i;
                if (q->versionNames) q->versionNames[i] = listed[i];
            }
        }
        *q->outputCount = n;
        return FFX_API_RETURN_OK;
    }
    if (h->type == FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION) {
        ffxQueryGetProviderVersion *q = (ffxQueryGetProviderVersion *)h;
        q->versionId = 3010006, q->versionName = "fake 3.1.6";
        return FFX_API_RETURN_OK;
    }
    ((ffxQueryDescUpscaleGetGPUMemoryUsage *)h)->gpuMemoryUsageUpscaler->totalUsageInBytes = vram_bytes;
    return FFX_API_RETURN_OK;
}

static uint64_t want_version;   // the provider version the frame asks for (0: the library's choice)
static void frame(uint32_t mw, uint32_t mh, uint32_t ow, uint32_t oh, int hdr) {
    int changed = -1;
    int ok = context_for(mw, mh, ow, oh, hdr, want_version, &changed);
    printf("%ux%u->%ux%u%s: ok %d changed %d slot %d ctx %llx made %d\n", mw, mh, ow, oh, hdr ? " hdr" : "", ok,
           changed, U.cur, (unsigned long long)(intptr_t)U.ctx, created);
}

int main(int argc, char **argv) {
    (void)argc;
    A.create = fake_create, A.destroy = fake_destroy, A.query = fake_query;
    if (!strcmp(argv[1], "cache")) {
        frame(1280, 720, 1920, 1080, 0);   // made
        frame(1280, 720, 1920, 1080, 0);   // the same
        frame(960, 540, 1920, 1080, 0);    // dynamic resolution, smaller: the same
        frame(1600, 900, 1920, 1080, 0);   // larger than it was made for: another
        frame(1280, 720, 1920, 1080, 0);   // the first again (fits 1600x900 too: the first match)
        frame(1280, 720, 1920, 1080, 1);   // HDR: another
        printf("deferred %d\n", ndeferred);
        frame(640, 360, 1280, 720, 0);     // a fourth: the least used goes (slot 1, the 1600x900 one)
        printf("deferred %d arg %llx\n", ndeferred, (unsigned long long)(intptr_t)deferred_arg);
        deferred_fn(deferred_arg);
        printf("destroyed %d\n", destroyed);
    } else if (!strcmp(argv[1], "refuse")) {
        frame(1280, 720, 1280, 720, 0);   // a good one first: a refused one must not leave it current
        refuse = 1;
        for (int i = 0; i < 6; i++) frame(1280, 720, 1920, 1080, 0);
        refuse = 0;
        frame(1280, 720, 1920, 1080, 0);
    } else if (!strcmp(argv[1], "backend")) {
        frame(1280, 720, 1920, 1080, 0);
        printf("backend %llu\n", (unsigned long long)last_backend);
        A.legacy = 1;
        frame(1280, 720, 2560, 1440, 0);
        printf("backend %llu\n", (unsigned long long)last_backend);
    } else if (!strcmp(argv[1], "vram")) {
        vram_bytes = (uint64_t)atoll(argv[2]);
        frame(1280, 720, 1920, 1080, 0);
    } else if (!strcmp(argv[1], "message")) {
        message(FFX_API_MESSAGE_TYPE_ERROR, L"bad \x00e9t\x00e9");
        message(FFX_API_MESSAGE_TYPE_WARNING, L"slow");
        for (int i = 0; i < 50; i++) message(FFX_API_MESSAGE_TYPE_WARNING, L"again");
        printf("logs %d\n", nlogs);
    } else if (!strcmp(argv[1], "pick")) {   // pick MAJOR NAME...: "-" stands for a null name
        const char *names[16];
        int n = 0;
        for (int i = 3; i < argc && n < 16; i++) names[n++] = strcmp(argv[i], "-") ? argv[i] : nullptr;
        printf("%d\n", ffx_pick_version(n ? names : nullptr, (uint64_t)n, (unsigned)atoi(argv[2])));
    } else if (!strcmp(argv[1], "version")) {   // the same sizes asked for by two provider versions
        const uint64_t v[] = {0, 7, 0, 7, 7};
        for (uint64_t x : v) {
            want_version = x;
            int made = created;
            frame(1280, 720, 1920, 1080, 0);
            if (created != made) printf("backend %llu override %llu\n", (unsigned long long)last_backend,
                                        (unsigned long long)last_override);
        }
    } else if (!strcmp(argv[1], "provider")) {
        frame(1280, 720, 1920, 1080, 0);
        frame(1280, 720, 1920, 1080, 0);   // the same context: not logged again
    } else if (!strcmp(argv[1], "versions")) {   // versions MAJOR ok|fail|legacy NAME...
        list_fails = !strcmp(argv[3], "fail");
        A.legacy = !strcmp(argv[3], "legacy");
        for (int i = 4; i < argc && nlisted < 8; i++) listed[nlisted++] = argv[i];
        unsigned major = (unsigned)atoi(argv[2]);
        uint64_t first = versions_of(A, major);
        uint64_t again = versions_of(A, major);   // the answer is kept: one list per major
        printf("id %llu %llu queries %d device %d\n", (unsigned long long)first, (unsigned long long)again,
               list_queries, list_device == the_ctx.device);
    } else if (!strcmp(argv[1], "surface")) {
        const VkFormat f[] = {VK_FORMAT_B10G11R11_UFLOAT_PACK32, VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
                              VK_FORMAT_R32_SFLOAT, VK_FORMAT_D32_SFLOAT, VK_FORMAT_D32_SFLOAT_S8_UINT,
                              VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R8G8B8A8_SRGB, VK_FORMAT_A2B10G10R10_UNORM_PACK32,
                              VK_FORMAT_R8_UNORM};
        for (VkFormat x : f) printf("%u ", surface(x));
        printf("\n");
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # from the provider's table to the end of context_for: the Windows-only shader substitution starts after it
    cut = srccut.between(SOURCE, "struct FfxApi {", "#ifdef _WIN32\n// Diagnostic source-shader")
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("ffx"), HARNESS, {"ffx.inc": cut}, flags=flags)


def run(exe: Path, *args: str) -> list[str]:
    """The program's lines without the two a made context always logs (its sizes, its provider)."""
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    made = ("log ffx: FSR upscaling context", "log ffx[sr]: selected provider")
    return [line for line in r.stdout.splitlines() if not line.startswith(made)]


def test_contexts_kept_per_output_and_hdr(exe: Path) -> None:
    assert run(exe, "cache") == [
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 1",
        "1280x720->1920x1080: ok 1 changed 0 slot 0 ctx 100 made 1",
        "960x540->1920x1080: ok 1 changed 0 slot 0 ctx 100 made 1",
        "1600x900->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 2",
        "1280x720->1920x1080 hdr: ok 1 changed 1 slot 2 ctx 102 made 3",
        "deferred 0",
        "640x360->1280x720: ok 1 changed 1 slot 1 ctx 103 made 4",
        "deferred 1 arg 101",  # to the completion thread, not destroyed under the recording
        "destroyed 1",
    ]


def test_a_refused_context_is_no_context(exe: Path) -> None:
    out = run(exe, "refuse")
    assert out[:3] == [
        "1280x720->1280x720: ok 1 changed 1 slot 0 ctx 100 made 1",
        "log ffx: upscaling context 1280x720 -> 1920x1080 could not be created (1)",
        "1280x720->1920x1080: ok 0 changed 1 slot 1 ctx 0 made 1",
    ]
    assert sum(line.startswith("log ffx: upscaling context") for line in out) == 4
    assert out[-1] == "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2"


def test_the_older_library_gets_the_deprecated_backend(exe: Path) -> None:
    out = run(exe, "backend")
    assert out[1] == "backend 2" and out[3] == "backend 3"  # BACKEND_VK, then BACKEND_VK_DEPRECATED


# The spec's version table, one row each: the entry of the wanted major with the greatest (minor, patch) as numbers,
# the first of equals; a name that does not start with N.N.N has no version ("-" is a null name).
@pytest.mark.parametrize(
    ("major", "names", "picked"),
    [
        (4, ["4.1.2", "3.1.6"], 0),
        (3, ["4.1.2", "3.1.6"], 1),
        (4, ["4.0.2", "4.1.2", "4.1.0"], 1),
        (4, ["4.1.1 Vulkan Auto", "4.1.1 Vulkan FP8", "4.1.1 Vulkan INT8"], 0),
        (4, ["4.1.1 Vulkan INT8", "4.1.1 Vulkan Auto"], 0),
        (4, ["3.1.6", "3.1.4"], -1),
        (3, ["4.1.2"], -1),
        (4, [], -1),
        (3, [], -1),
        (4, ["", "FSR", "4", "4.x.1", "-"], -1),
        (4, ["4.10.0", "4.9.9"], 0),
        (4, ["4.9.9", "4.10.0"], 1),
        (4, ["-", "4.1.2"], 1),
        (4, ["14.1.2", "40.1.2"], -1),
        (4, ["4.1.2beta", "4.1.2"], 0),
    ],
)
def test_version_pick(exe: Path, major: int, names: list[str], picked: int) -> None:
    assert run(exe, "pick", str(major), *names) == [str(picked)]


def test_another_provider_version_is_another_context(exe: Path) -> None:
    # fsr3 and fsr4 at the same sizes: two contexts, the pin chained after the backend; a live change back and forth
    # reuses each and says the context changed, so the dispatch resets the history (Review Focus 2)
    assert run(exe, "version") == [
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 1",
        "backend 2 override 0",
        "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "backend 2 override 7",
        "1280x720->1920x1080: ok 1 changed 1 slot 0 ctx 100 made 2",
        "1280x720->1920x1080: ok 1 changed 1 slot 1 ctx 101 made 2",
        "1280x720->1920x1080: ok 1 changed 0 slot 1 ctx 101 made 2",
    ]


def test_the_log_names_the_provider(exe: Path) -> None:
    r = srccut.run(exe, "provider")  # one context made, then reused: one line
    assert [line for line in r.stdout.splitlines() if "selected provider" in line] == [
        "log ffx[sr]: selected provider fake 3.1.6 (id 3010006)"
    ]


@pytest.mark.parametrize(
    ("args", "lines"),
    [
        # the 3.x of a list with both, asked once (count, then ids and names) with the device of vk_ctx()
        (
            ("3", "ok", "4.1.2", "3.1.6"),
            ["log ffx[sr]: the library offers 4.1.2, 3.1.6: 3.x is 3.1.6 (id 1001)", "id 1001 1001 queries 2 device 1"],
        ),
        (
            ("4", "ok", "4.1.2", "3.1.6"),
            [
                "log ffx[fsr4]: the library offers 4.1.2, 3.1.6: 4.x is 4.1.2 (id 1000)",
                "id 1000 1000 queries 2 device 1",
            ],
        ),
        # none of that major, nothing listed, or the list refused: 0, the library's own choice (fsr3 as before)
        (("4", "ok", "3.1.6"), ["log ffx[fsr4]: the library offers 3.1.6: no 4.x", "id 0 0 queries 2 device 1"]),
        (("3", "ok"), ["log ffx[sr]: the library lists no upscaler version", "id 0 0 queries 1 device 1"]),
        (("3", "fail", "3.1.6"), ["log ffx[sr]: the library lists no upscaler version", "id 0 0 queries 1 device 1"]),
        # amd_fidelityfx_vk.dll, the older single library: not asked
        (("3", "legacy", "3.1.6"), ["id 0 0 queries 0 device 0"]),
    ],
)
def test_versions_of_a_library(exe: Path, args: tuple[str, ...], lines: list[str]) -> None:
    assert run(exe, "versions", *args) == lines


@pytest.mark.parametrize(
    ("used", "said"),
    [(0, ""), (3 << 20, ", 3 MiB of VRAM"), ((3 << 20) + (1 << 19), ", 4 MiB of VRAM"), (700 << 10, ", 1 MiB of VRAM")],
)
def test_vram_in_mib(exe: Path, used: int, said: str) -> None:
    r = srccut.run(exe, "vram", str(used))
    assert f"log ffx: FSR upscaling context 1280x720 -> 1920x1080{said}\n" in r.stdout


def test_messages_ascii_and_capped(exe: Path) -> None:
    out = run(exe, "message")
    assert out[:2] == ["log ffx: error: bad ?t?", "log ffx: warning: slow"]
    assert out[-1] == "logs 40"


def test_surface_formats(exe: Path) -> None:
    # R11G11B10F, RGBA16F, RG16F, R32F three times (the depth as R32F, D32, D32S8), RGBA8, sRGB, RGB10A2, unknown
    assert run(exe, "surface") == ["1 2 3 4 4 4 5 6 7 0 "]
