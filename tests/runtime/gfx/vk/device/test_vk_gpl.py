"""When the graphics pipeline library is used (runtime/gfx/vk/device/vk_caps.c vk_caps_gpl) and how it is taken out of
the device's lists when it is not (vk_device.c gpl_drop), both cut from the source:

- AMD's own driver at 2.0.373 crashes linking the libraries on GPUs with mesh shaders (#588, #1153, #1157, #1379): off
  by default there, on in every other driver, and the player's MKW_GPL wins either way.
- declined, only its feature and its two extensions go: the last two names and the rest of the chain went instead, which
  were Anti-Lag's or the present wait's, with their flags still set.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_gpl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
DEVICE = ROOT / "runtime/gfx/vk/device"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t VkBool32;
typedef int VkDriverId;
#define VK_DRIVER_ID_AMD_PROPRIETARY 1
#define VK_MAKE_API_VERSION(v, ma, mi, p) ((uint32_t)(v) << 29 | (uint32_t)(ma) << 22 | (uint32_t)(mi) << 12 | (uint32_t)(p))
#define VK_KHR_PIPELINE_LIBRARY_EXTENSION_NAME "VK_KHR_pipeline_library"
#define VK_EXT_GRAPHICS_PIPELINE_LIBRARY_EXTENSION_NAME "VK_EXT_graphics_pipeline_library"
typedef struct { int sType; void *pNext; VkBool32 graphicsPipelineLibrary; } VkPhysicalDeviceGraphicsPipelineLibraryFeaturesEXT;
typedef struct { VkBool32 graphicsPipelineLibraryFastLinking; } VkPhysicalDeviceGraphicsPipelineLibraryPropertiesEXT;
static struct { int gpl; VkDriverId driver_id; } vk_caps;
static VkBool32 gpl_lib, gpl_fast;
static int gpl_bad;
static const char *set;
static const char *cfg_get(const char *k) { return strcmp(k, "MKW_GPL") ? NULL : set; }
static int cfg_bool(const char *k) { const char *v = cfg_get(k); return !v || !*v || *v != '0'; }
#include "caps.inc"
#include "drop.inc"

typedef struct { int sType; void *pNext; } Node;

// caps DRIVER_ID VERSION MESH [MKW_GPL]: vk_caps.gpl and gpl_bad
// drop LAST: the chain a -> gpl -> b (LAST=1: gpl at its end) and the names left, then what a later CHAIN links to
int main(int argc, char **argv) {
    VkPhysicalDeviceGraphicsPipelineLibraryFeaturesEXT f = {0, NULL, 1};
    if (!strcmp(argv[1], "caps")) {
        VkPhysicalDeviceGraphicsPipelineLibraryPropertiesEXT p = {1};
        vk_caps.driver_id = atoi(argv[2]);
        set = argc > 5 ? argv[5] : NULL;
        vk_caps_gpl(&f, &p, (uint32_t)strtoul(argv[3], NULL, 0), atoi(argv[4]));
        printf("%d %d\n", vk_caps.gpl, gpl_bad);
        return 0;
    }
    const int last = atoi(argv[2]);
    Node a = {1, &f}, b = {2, NULL}, late = {3, NULL};
    void **tail = &f.pNext;
    if (!last) f.pNext = &b, tail = &b.pNext;
    const char *ext[8] = {"A", VK_KHR_PIPELINE_LIBRARY_EXTENSION_NAME, VK_EXT_GRAPHICS_PIPELINE_LIBRARY_EXTENSION_NAME,
                          "VK_AMD_anti_lag", "VK_KHR_present_wait"};
    uint32_t n = last ? 3 : 5;
    gpl_drop(&a.pNext, &f, ext, &n, &tail);
    *tail = &late;
    for (uint32_t i = 0; i < n; i++) printf("%s ", ext[i]);
    for (Node *x = &a; x; x = x->pNext) printf("%d", x->sType);
    printf("\n");
    return 0;
}
"""

AMD_2025, AMD_2026 = "0x800175", "0x800184"  # 2.0.373 and 2.0.388, as vk caps: logs them raw


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    caps = DEVICE / "vk_caps.c"
    cuts = {
        "caps.inc": srccut.function(caps, "static int gpl_driver_bad(") + srccut.function(caps, "int vk_caps_gpl("),
        "drop.inc": srccut.function(DEVICE / "vk_device.c", "static void gpl_drop("),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_gpl"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def run(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_off_by_default_on_the_amd_driver_that_crashes(exe: Path) -> None:
    assert run(exe, "caps", "1", AMD_2025, "1") == ["0", "1"]
    assert run(exe, "caps", "1", AMD_2025, "1", "") == ["0", "1"]  # an empty value counts as unset
    assert run(exe, "caps", "1", AMD_2025, "0") == ["1", "0"]  # #678: a Vega APU of that version races with them


def test_on_everywhere_else(exe: Path) -> None:
    assert run(exe, "caps", "1", AMD_2026, "1") == ["1", "0"]
    assert run(exe, "caps", "3", AMD_2025, "1") == ["1", "0"]  # RADV
    assert run(exe, "caps", "4", AMD_2025, "1") == ["1", "0"]  # NVIDIA


def test_the_players_value_wins(exe: Path) -> None:
    assert run(exe, "caps", "1", AMD_2025, "1", "1") == ["1", "0"]
    assert run(exe, "caps", "1", AMD_2026, "1", "0") == ["0", "0"]


def test_declined_only_its_own_extensions_and_feature_go(exe: Path) -> None:
    assert run(exe, "drop", "0") == ["A", "VK_AMD_anti_lag", "VK_KHR_present_wait", "123"]
    assert run(exe, "drop", "1") == ["A", "13"]
