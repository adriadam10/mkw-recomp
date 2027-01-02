"""The device decisions of runtime/gfx/vk/device/vk_caps.c vk_caps_init (subgroup pin, wide compute waves, the driver
id and RADV on GFX9), cut from the source between the properties it reads and its log lines, and fed the properties
of the GPUs that needed them:

- Qualcomm (Turnip) runs compute shaders at its widest subgroup, where the size control allows it; other vendors only
  with MKW_VK_CS_SUBGROUP (4a5fa6a1: Turnip's compiler ended the process at the first race load).
- the driver id is kept for the mesh-as-compute choice on AMD's own driver (dba98687, #88).
- RADV on GFX9 is a minimum subgroup size of 64 with the min/max component mapping, not RDNA or Polaris on RADV
  (a20e1c17, #708, #815: courses went dark on GPUs that never had the crash).
- the 32-lane pin needs the size control, MKW_VK_SUBGROUP_PIN and 32 within the driver's range.
- Intel's drivers, Windows and Mesa, get exact positions; the others only with MKW_VK_EXACT_POS=1 (#640, #1054).
- they round a gather's coordinate too; the others only with MKW_VK_GATHER_ROUND=1 (#640).

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_caps.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_caps.c"
GFX9 = ROOT / "runtime/gfx/vk/tex/vk_tex_gfx9.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t VkShaderStageFlags, VkBool32;
typedef int VkDriverId;
#define VK_SHADER_STAGE_COMPUTE_BIT 0x20u
#define VK_DRIVER_ID_AMD_PROPRIETARY 1
#define VK_DRIVER_ID_MESA_RADV 3
#define VK_DRIVER_ID_INTEL_PROPRIETARY_WINDOWS 5
#define VK_DRIVER_ID_INTEL_OPEN_SOURCE_MESA 6
typedef struct {
    int float64;
    uint32_t sbuf_align, sg_size;
    VkShaderStageFlags sg_pin_stages;
    uint32_t cs_wide;
    int gpl;
    VkDriverId driver_id;
    int exact_pos;
    int gather_round;
} VkCaps;
static VkCaps vk_caps = {.float64 = 1, .sg_size = 32};
static int vk_radv_gfx9;

static const char *env_cs, *env_pin = "1", *env_exact, *env_gather;
static const char *cfg_get(const char *k) {
    return !strcmp(k, "MKW_VK_CS_SUBGROUP") ? env_cs : !strcmp(k, "MKW_VK_EXACT_POS") ? env_exact :
           !strcmp(k, "MKW_VK_GATHER_ROUND") ? env_gather : NULL;
}
static int cfg_bool(const char *k) { return !strcmp(k, "MKW_VK_SUBGROUP_PIN") && *env_pin == '1'; }
__attribute__((format(printf, 1, 2))) static void rt_log(const char *fmt, ...) { (void)fmt; }
static uint32_t env_u32(const char *name, uint32_t def) {
    const char *e = cfg_get(name);
    return e && *e ? (uint32_t)strtoul(e, NULL, 0) : def;
}
#include "gfx9.inc"

// argv: vendor driver_id min max required_stages size_control minmax_mapping [MKW_VK_CS_SUBGROUP [PIN [EXACT_POS [GATHER_ROUND]]]]
int main(int argc, char **argv) {
    struct { struct { uint32_t vendorID; } props; } ctx = {{(uint32_t)strtoul(argv[1], NULL, 0)}}, *c = &ctx;
    struct { VkDriverId driverID; } drv = {atoi(argv[2])};
    struct { uint32_t minSubgroupSize, maxSubgroupSize; VkShaderStageFlags requiredSubgroupSizeStages; } p13 = {
        (uint32_t)atoi(argv[3]), (uint32_t)atoi(argv[4]), (uint32_t)strtoul(argv[5], NULL, 0)};
    struct { VkBool32 subgroupSizeControl; } f13 = {(VkBool32)atoi(argv[6])};
    struct { VkBool32 filterMinmaxImageComponentMapping; } mm = {(VkBool32)atoi(argv[7])};
    if (argc > 8) env_cs = argv[8];
    if (argc > 9) env_pin = argv[9];
    if (argc > 10) env_exact = argv[10];
    if (argc > 11) env_gather = argv[11];
#include "decide.inc"
    printf("%u %#x %u %d %d %d %d\n", vk_caps.sg_size, (unsigned)vk_caps.sg_pin_stages, vk_caps.cs_wide, (int)vk_caps.driver_id,
           vk_radv_gfx9, vk_caps.exact_pos, vk_caps.gather_round);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "decide.inc": srccut.between(SOURCE, '    uint32_t want = env_u32("MKW_VK_SUBGROUP", 32);', "    char dv[32];"),
        "gfx9.inc": srccut.function(GFX9, "int vk_tex_radv_gfx9("),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_caps"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def caps(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


# vendor, driver id, min and max subgroup, required stages, size control, min/max mapping
ADRENO = ("0x5143", "18", "64", "128", "0x20", "1", "0")
RX7600_WIN = ("0x1002", "1", "32", "64", "0xff", "1", "0")
VEGA_RADV = ("0x1002", "3", "64", "64", "0x20", "1", "1")
RDNA_RADV = ("0x1002", "3", "32", "64", "0x20", "1", "1")
POLARIS_RADV = ("0x1002", "3", "64", "64", "0x20", "1", "0")
GTX1050 = ("0x10de", "4", "32", "32", "0x20", "1", "1")
ARC_WIN = ("0x8086", "5", "16", "32", "0x20", "1", "1")
ARC_MESA = ("0x8086", "6", "8", "32", "0x20", "1", "1")


def test_adreno_runs_compute_at_its_widest_subgroup(exe: Path) -> None:
    assert caps(exe, *ADRENO)[2] == "128"  # 4a5fa6a1
    assert caps(exe, *ADRENO, "0")[2] == "0"  # MKW_VK_CS_SUBGROUP=0: never
    assert caps(exe, *ADRENO[:5], "0", "0")[2] == "0"  # without the size control
    assert caps(exe, *RX7600_WIN)[2] == "0"  # other vendors keep their size
    assert caps(exe, *RX7600_WIN, "64")[2] == "64"
    assert caps(exe, *RX7600_WIN, "16")[2] == "0"  # outside the driver's range


def test_the_driver_id_is_kept(exe: Path) -> None:
    assert caps(exe, *RX7600_WIN)[3] == "1"  # AMD's own driver: mesh draws as compute (#88)
    assert caps(exe, *VEGA_RADV)[3] == "3"


def test_radv_on_gfx9_is_vega_not_rdna_or_polaris(exe: Path) -> None:
    assert caps(exe, *VEGA_RADV)[4] == "1"
    assert caps(exe, *RDNA_RADV)[4] == "0"  # #708, #815
    assert caps(exe, *POLARIS_RADV)[4] == "0"
    assert caps(exe, *RX7600_WIN[:6], "1")[4] == "0"  # AMD's own driver


def test_exact_positions_are_for_intel(exe: Path) -> None:
    assert [caps(exe, *gpu)[5] for gpu in (ARC_WIN, ARC_MESA)] == ["1", "1"]  # #640, #1054
    assert [caps(exe, *gpu)[5] for gpu in (GTX1050, RX7600_WIN, RDNA_RADV, ADRENO)] == ["0"] * 4
    assert caps(exe, *ARC_WIN, "", "1", "0")[5] == "0"  # MKW_VK_EXACT_POS=0
    assert caps(exe, *RDNA_RADV, "", "1", "1")[5] == "1"


def test_gathers_are_rounded_for_intel(exe: Path) -> None:
    assert [caps(exe, *gpu)[6] for gpu in (ARC_WIN, ARC_MESA)] == ["1", "1"]  # #640
    assert [caps(exe, *gpu)[6] for gpu in (GTX1050, RX7600_WIN, RDNA_RADV, ADRENO)] == ["0"] * 4
    assert caps(exe, *ARC_WIN, "", "1", "", "0")[6] == "0"  # MKW_VK_GATHER_ROUND=0
    assert caps(exe, *RDNA_RADV, "", "1", "", "1")[6] == "1"


def test_the_32_lane_pin(exe: Path) -> None:
    assert caps(exe, *RX7600_WIN)[:2] == ["32", "0xff"]
    assert caps(exe, *VEGA_RADV)[1] == "0"  # 32 below the driver's minimum
    assert caps(exe, *RX7600_WIN, "", "0")[1] == "0"  # MKW_VK_SUBGROUP_PIN=0
    assert caps(exe, *GTX1050[:5], "0", "1")[1] == "0"  # no size control
