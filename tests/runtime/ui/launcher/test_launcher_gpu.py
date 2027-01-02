"""The start screens' GPU check (runtime/ui/launcher/launcher_gpu.cpp), cut from the source over scripted devices:

- a GPU will not do when the game would take none, or only a CPU renderer, and the devices are listed again only when
  the GPU settings change;
- the notice names each device with its reason, and says what to install only when a driver is at fault, not when the
  GPU setting alone rules them out.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_gpu.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/launcher_gpu.cpp"
HEADER = ROOT / "runtime/ui/launcher/launcher_gpu.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <string>
#include <vector>

// the pieces of vk_gpu_check.h and vulkan.h the check reads
enum { VK_MAX_DRIVER_NAME_SIZE = 256, VK_MAX_DRIVER_INFO_SIZE = 256 };
#define VK_API_VERSION_MAJOR(v) (((uint32_t)(v) >> 22) & 0x7f)
#define VK_API_VERSION_MINOR(v) (((uint32_t)(v) >> 12) & 0x3ff)
enum { VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2, VK_PHYSICAL_DEVICE_TYPE_CPU = 4 };
typedef enum { VK_GPU_OK, VK_GPU_OLD, VK_GPU_EXT, VK_GPU_QUEUE, VK_GPU_SKIPPED } VkGpuWhy;
typedef struct { char name[256]; char driver[514]; uint32_t api; int type; VkGpuWhy why; char ext[160]; } VkGpuInfo;
typedef struct { int n, best; VkGpuInfo gpu[8]; } VkGpuReport;

// the menu's words: enough of each to tell them apart
typedef enum { UI_LAUNCH_GPU_NONE, UI_LAUNCH_GPU_NO_DRIVER, UI_LAUNCH_GPU_SOFTWARE, UI_LAUNCH_GPU_OLD, UI_LAUNCH_GPU_EXT,
               UI_LAUNCH_GPU_QUEUE, UI_LAUNCH_GPU_SKIPPED, UI_LAUNCH_GPU_HELP, UI_LAUNCH_GPU_HELP_WIN } UiTextId;
static const char *menu_text(UiTextId id) {
    static const char *const t[] = {"none", "no driver", "%s: software", "%s: old, %s", "%s (%s): lacks %s",
                                    "%s: no queue", "%s: not chosen", "help", "help"};
    return t[id];
}

static const char *set_index, *set_name;
static const char *cfg_get(const char *k) { return !strcmp(k, "MKW_GPU_INDEX") ? set_index : set_name; }

static VkGpuReport g_gpu, machine;
static char g_key[96] = "\x01";
static int listed;
static void gpu_key(char *out, size_t cap);
static void launcher_gpu_list(void) { gpu_key(g_key, sizeof g_key), g_gpu = machine, listed++; }

#include "notice.inc"
#include "cut.inc"

static void add(const char *name, int type, VkGpuWhy why, int minor, const char *driver, const char *ext) {
    VkGpuInfo &g = machine.gpu[machine.n++];
    snprintf(g.name, sizeof g.name, "%s", name), snprintf(g.driver, sizeof g.driver, "%s", driver);
    snprintf(g.ext, sizeof g.ext, "%s", ext);
    g.type = type, g.why = why, g.api = 1u << 22 | (uint32_t)minor << 12;
}

static void twice(void) {
    const bool first = launcher_gpu_bad(), second = launcher_gpu_bad();
    printf("bad %d%d listed %d\n", first, second, listed);
}

static void show(void) {
    launcher_gpu_list();
    printf("bad %d", launcher_gpu_bad());
    const GpuNotice n = launcher_gpu_notice();
    printf("|%s|%s", n.title.c_str(), n.no_driver.c_str());
    for (const std::string &c : n.cards) printf("|%s", c.c_str());
    printf("|%s\n", n.help.c_str());
    memset(&machine, 0, sizeof machine), machine.best = -1;
}

int main(void) {
    machine.best = -1;
    const int gpu = VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU, cpu = VK_PHYSICAL_DEVICE_TYPE_CPU;
    show();   // no Vulkan driver
    add("RX 580", gpu, VK_GPU_OLD, 2, "radv Mesa 20.3.5", ""), add("Old", gpu, VK_GPU_OLD, 1, "", ""), show();
    add("GTX", gpu, VK_GPU_EXT, 3, "NVIDIA 470", "a, b"), add("Odd", gpu, VK_GPU_QUEUE, 3, "odd", ""), show();
    add("RTX", gpu, VK_GPU_SKIPPED, 3, "NVIDIA", ""), show();
    add("llvmpipe", cpu, VK_GPU_OK, 3, "llvmpipe", ""), machine.best = 0, show();
    add("RTX", gpu, VK_GPU_OK, 3, "NVIDIA", ""), machine.best = 0;
    launcher_gpu_list(), listed = 0, twice();
    set_name = "other", machine.best = -1, twice();
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    heads = ("static void gpu_key(", "bool launcher_gpu_bad(", "GpuNotice launcher_gpu_notice(")
    cuts = {
        "notice.inc": srccut.function(HEADER, "struct GpuNotice").rstrip() + ";\n",
        "cut.inc": "\n".join(srccut.function(SOURCE, h) for h in heads),
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Wno-format-security")
    r = srccut.run(srccut.build(tmp_path_factory.mktemp("gpu"), HARNESS, cuts, flags=flags))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_each_device_has_its_reason(out: list[str]) -> None:
    assert out[:3] == [
        "bad 1|none|no driver|help",
        "bad 1|none||RX 580: old, Vulkan 1.2, radv Mesa 20.3.5|Old: old, Vulkan 1.1|help",
        "bad 1|none||GTX (Vulkan 1.3, NVIDIA 470): lacks a, b|Odd: no queue|help",
    ]


def test_the_setting_alone_asks_for_no_driver(out: list[str]) -> None:
    assert out[3] == "bad 1|none||RTX: not chosen|"


def test_a_cpu_renderer_will_not_do(out: list[str]) -> None:
    assert out[4] == "bad 1|none||llvmpipe: software|help"


def test_listed_again_only_when_the_settings_change(out: list[str]) -> None:
    assert out[5:] == ["bad 00 listed 0", "bad 11 listed 1"]
