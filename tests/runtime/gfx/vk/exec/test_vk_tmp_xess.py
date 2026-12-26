"""Intel XeSS's side of the upscalers, runtime/gfx/vk/exec/vk_tmp_xess.c, cut from the real source and built over
stand-ins for the Vulkan types and a fake library that writes down what it is asked (xess.h is the real header):

- names_add: the extensions the library asks for go into the device's list once each; a full list refuses.
- features_merge: of the feature structures it asks for, those Vulkan 1.1 to 1.3 took in and those the device's chain
  already has are left out (naming one twice is an error), the others go at the chain's end.
- range_pick: the quality setting whose range holds the scene's size; the one in use stays while it still holds it (the
  game's dynamic resolution moves the size), and with none the nearest.
- context_for: one context per output size, setting and HDR state, three for each eye. One found again keeps its
  history; another one starts fresh; a fourth sends the least used to the completion thread; a refused one is freed.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_tmp_xess.py
"""

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_tmp_xess.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "xess.h"

typedef enum {
    CORE_TYPES(NAME)
    VK_STRUCTURE_TYPE_MESH, VK_STRUCTURE_TYPE_MUTABLE, VK_STRUCTURE_TYPE_OTHER
} VkStructureType;
typedef struct VkBaseOutStructure { VkStructureType sType; struct VkBaseOutStructure *pNext; } VkBaseOutStructure;
typedef struct { void *instance, *phys, *device; } VkCtx;
static const VkCtx *vk_ctx(void) { static const VkCtx c; return &c; }
typedef struct { xess_2d_t outputResolution; xess_quality_settings_t qualitySetting; uint32_t initFlags; } xess_vk_init_params_t;
static void rt_log(const char *f, ...) { (void)f; }
static uint64_t plat_now_ns(void) { return 0; }
static void vk_queue_lock(void) {}
static void vk_queue_unlock(void) {}
static void vk_tmp_defer(void (*fn)(void *), void *arg) { printf("later: "); fn(arg); }

static uintptr_t made;
static int refuse;
static xess_result_t fake_create(void *i, void *p, void *d, xess_context_handle_t *out) {
    (void)i, (void)p, (void)d;
    *out = (xess_context_handle_t)++made;
    return XESS_RESULT_SUCCESS;
}
static xess_result_t fake_init(xess_context_handle_t c, const xess_vk_init_params_t *p) {
    printf("init %d: %ux%u setting %d flags %u\n", (int)(uintptr_t)c, p->outputResolution.x, p->outputResolution.y,
           (int)p->qualitySetting, p->initFlags);
    return refuse ? XESS_RESULT_ERROR_DEVICE_OUT_OF_MEMORY : XESS_RESULT_SUCCESS;
}
static xess_result_t fake_destroy(xess_context_handle_t c) { printf("destroy %d\n", (int)(uintptr_t)c); return 0; }
// each setting takes from its own share of the output down to the next one's
static xess_result_t fake_optimal(xess_context_handle_t c, const xess_2d_t *o, xess_quality_settings_t q, xess_2d_t *best,
                                  xess_2d_t *lo, xess_2d_t *hi) {
    (void)c;
    int share = q == XESS_QUALITY_SETTING_AA ? 100 : q == XESS_QUALITY_SETTING_QUALITY ? 60
                : q == XESS_QUALITY_SETTING_PERFORMANCE ? 45 : 0;
    if (!share) return XESS_RESULT_ERROR_INVALID_ARGUMENT;
    int low = share == 100 ? 100 : share - 20;
    *best = *hi = (xess_2d_t){o->x * (uint32_t)share / 100, o->y * (uint32_t)share / 100};
    *lo = (xess_2d_t){o->x * (uint32_t)low / 100, o->y * (uint32_t)low / 100};
    return XESS_RESULT_SUCCESS;
}
#define XESS_CTXS 3
#include "types.inc"
static struct {
    xess_result_t (*create)(void *, void *, void *, xess_context_handle_t *);
    xess_result_t (*init)(xess_context_handle_t, const xess_vk_init_params_t *);
    __typeof__(&xessDestroyContext) destroy;
    __typeof__(&xessGetOptimalInputResolution) optimal;
    __typeof__(&xessSetLoggingCallback) set_log;
    __typeof__(&xessGetIntelXeFXVersion) xefx;
    XessCtx c[2 * XESS_CTXS];
    int cur[2];
    uint64_t tick;
} X = {.create = fake_create, .init = fake_init, .destroy = fake_destroy, .optimal = fake_optimal};
static void xess_said(const char *m, xess_logging_level_t l) { (void)m, (void)l; }
#include "fns.inc"

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "names")) {
        const char *ext[4] = {"VK_A", "VK_B"}, *want[] = {"VK_B", "VK_C", "VK_C", "VK_D", "VK_E"};
        uint32_t n = 2;
        int ok = names_add(want, (uint32_t)atoi(argv[2]), ext, &n, 4);
        printf("%d:", ok);
        for (uint32_t i = 0; i < n; i++) printf(" %s", ext[i]);
        printf("\n");
    } else if (!strcmp(argv[1], "features")) {
        VkBaseOutStructure mesh = {VK_STRUCTURE_TYPE_MESH, NULL};
        VkBaseOutStructure f2 = {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, &mesh};
        VkBaseOutStructure m[] = {{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, m + 1},
                                  {VK_STRUCTURE_TYPE_MUTABLE, m + 2},
                                  {VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_FLOAT16_INT8_FEATURES, m + 3},
                                  {VK_STRUCTURE_TYPE_MESH, m + 4},
                                  {VK_STRUCTURE_TYPE_OTHER, m + 5},
                                  {VK_STRUCTURE_TYPE_MUTABLE, NULL}};
        void **tail = (void **)&mesh.pNext;
        int added = features_merge(&f2, m, &tail);
        printf("%d:", added);
        for (VkBaseOutStructure *f = &f2; f; f = f->pNext)
            printf(" %s", f->sType == VK_STRUCTURE_TYPE_MESH ? "mesh" : f->sType == VK_STRUCTURE_TYPE_MUTABLE ? "mutable"
                          : f->sType == VK_STRUCTURE_TYPE_OTHER ? "other" : "core");
        printf(" tail %d\n", *tail == NULL && tail == (void **)&m[4].pNext);
    } else if (!strcmp(argv[1], "pick")) {
        XessCtx x = {0};
        ranges_ask(&x, NULL, 1000, 1000);
        uint32_t s = (uint32_t)atoi(argv[2]);
        printf("%d\n", range_pick(x.range, x.nrange, s, s, atoi(argv[3])));
    } else {   // contexts: W:OW:HDR:EYE each, "refuse"
        for (int i = 2; i < argc; i++) {
            uint32_t w, ow;
            int hdr, eye, fresh = 0;
            if (!strcmp(argv[i], "refuse")) { refuse = 1; continue; }
            sscanf(argv[i], "%u:%u:%d:%d", &w, &ow, &hdr, &eye);
            XessCtx *x = context_for(w, w, ow, ow, hdr, eye, &fresh);
            if (x) printf("context %d%s\n", (int)(uintptr_t)x->ctx, fresh ? " fresh" : "");
            else printf("none\n");
        }
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    core = srccut.function(SOURCE, "static int in_core(")
    names = [w.rstrip(":") for w in core.split() if w.startswith("VK_STRUCTURE_TYPE_")]
    fns = (
        "static const char *xess_why(",
        "static int names_add(",
        "static int features_merge(",
        "static int range_pick(",
    )
    fns += ("static void ranges_ask(", "static void ctx_destroy(", "static void ctx_drop(")
    fns += ("static XessCtx *context_for(",)
    cuts = {
        "types.inc": srccut.between(
            SOURCE, "typedef struct {\n    xess_quality_settings_t quality;", "static struct {"
        ),
        "fns.inc": core + "".join(srccut.function(SOURCE, f) for f in fns),
    }
    harness = HARNESS.replace("CORE_TYPES(NAME)", ", ".join(names) + ",")
    flags = ("-std=gnu11", "-Wall", "-Werror", f"-I{ROOT / 'runtime/third_party/xess'}")
    return srccut.build(tmp_path_factory.mktemp("vk_tmp_xess"), harness, cuts, flags=flags)


def out(exe: Path, *args: object) -> list[str]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize(
    ("count", "line"),
    [(0, "1: VK_A VK_B"), (1, "1: VK_A VK_B"), (4, "1: VK_A VK_B VK_C VK_D"), (5, "0: VK_A VK_B VK_C VK_D")],
)
def test_extensions_are_added_once_and_a_full_list_refuses(exe: Path, count: int, line: str) -> None:
    assert out(exe, "names", count) == [line]


def test_only_the_feature_structures_the_device_lacks_are_added(exe: Path) -> None:
    assert out(exe, "features") == ["2: core mesh mutable other tail 1"]


@pytest.mark.parametrize(
    ("size", "current", "picked"),
    [
        (1000, -1, 0),  # the output's own size: the anti-aliasing setting
        (600, -1, 1),
        (420, -1, 1),  # in both ranges: the better one
        (420, 2, 2),  # and the one in use while it holds the size
        (420, 0, 1),
        (300, 1, 2),  # the one in use no longer does
        (800, -1, 0),  # in none: the nearest
        (700, -1, 1),
        (100, 1, 2),
    ],
)
def test_the_quality_setting_for_a_size(exe: Path, size: int, current: int, picked: int) -> None:
    assert out(exe, "pick", size, current) == [str(picked)]


LDR = 1 << 6  # XESS_INIT_FLAG_LDR_INPUT_COLOR


def test_a_context_keeps_its_history_while_the_picture_is_the_same(exe: Path) -> None:
    # 600 -> 420 -> 600 is the game's dynamic resolution in one setting's range
    assert out(exe, "contexts", "600:1000:0:0", "420:1000:0:0", "600:1000:0:0") == [
        f"init 1: 1000x1000 setting 103 flags {LDR}",
        "context 1 fresh",
        "context 1",
        "context 1",
    ]


def test_another_setting_or_hdr_makes_another_context_and_going_back_starts_fresh(exe: Path) -> None:
    assert out(exe, "contexts", "600:1000:0:0", "300:1000:0:0", "300:1000:1:0", "300:1000:0:0") == [
        f"init 1: 1000x1000 setting 103 flags {LDR}",
        "context 1 fresh",
        f"init 2: 1000x1000 setting 101 flags {LDR}",
        "context 2 fresh",
        "init 3: 1000x1000 setting 101 flags 0",
        "context 3 fresh",
        "context 2 fresh",
    ]


def test_each_eye_has_its_own_history(exe: Path) -> None:
    lines = out(exe, "contexts", "600:1000:0:0", "600:1000:0:1", "600:1000:0:0", "600:1000:0:1")
    assert [x for x in lines if x.startswith("context")] == [
        "context 1 fresh",
        "context 2 fresh",
        "context 1",
        "context 2",
    ]


def test_a_fourth_context_takes_the_least_used_ones_place(exe: Path) -> None:
    lines = out(exe, "contexts", "600:1000:0:0", "600:1010:0:0", "600:1020:0:0", "600:1000:0:0", "600:1030:0:0")
    assert "later: destroy 2" in lines
    assert lines[-1] == "context 4 fresh"


def test_a_refused_context_is_freed(exe: Path) -> None:
    assert out(exe, "contexts", "refuse", "600:1000:0:0") == [
        f"init 1: 1000x1000 setting 103 flags {LDR}",
        "destroy 1",
        "none",
    ]
