"""Which form task/mesh draws take (runtime/gfx/vk/exec/vk_mesh_cs.c vk_mesh_cs_on), cut from the source with the
device's driver and features given on the command line:

- AMD's own driver and RADV draw them as compute passes by default, though they have mesh shaders: the native form
  lost the device at the title (dba98687, #88 on Windows 26.10.x; f2895b96, #4 #43 #50 #225 on Mesa 25.2.8 to
  26.2.6); so do Intel's, on Windows and ANV: the native form drew black "explosions" and stripes (#640, #1235);
  NVIDIA keeps them, and a device without takes the compute passes.
- Intel's frozen Windows driver (HD and UHD 520 to 630, Vulkan 1.3.215 or older) draws neither form by default: its GPU
  stops in the compute passes (#1537 #1278 #1193 #1002).
- MKW_MESH_COMPUTE=0/1 picks either way, and without buffer device addresses the compute form is off.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_mesh_cs.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_mesh_cs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Vulkan's driver ids (VkDriverId)
enum { VK_DRIVER_ID_AMD_PROPRIETARY = 1, VK_DRIVER_ID_MESA_RADV = 3, VK_DRIVER_ID_NVIDIA_PROPRIETARY = 4,
       VK_DRIVER_ID_INTEL_PROPRIETARY_WINDOWS = 5, VK_DRIVER_ID_INTEL_OPEN_SOURCE_MESA = 6 };
static struct { int driver_id; } vk_caps;
typedef struct { uint32_t apiVersion, vendorID; } VkPhysicalDeviceProperties;
#define VK_MAKE_API_VERSION(v, a, b, c) ((uint32_t)(v) << 29 | (uint32_t)(a) << 22 | (uint32_t)(b) << 12 | (uint32_t)(c))
static struct { int has_mesh, has_buffer_device_address; VkPhysicalDeviceProperties props; } ctx;
static const char *mesh_env;
#define vk_ctx() (&ctx)
static const char *cfg_get(const char *k) { (void)k; return mesh_env; }
static void rt_log(const char *f, ...) { (void)f; }

#include "frozen.inc"
#include "on.inc"

int main(int argc, char **argv) {   // DRIVER HAS_MESH HAS_BDA 1.3.API [MKW_MESH_COMPUTE]
    ctx.props.vendorID = atoi(argv[1]) == 5 || atoi(argv[1]) == 6 ? 0x8086 : 0x1002;
    ctx.props.apiVersion = VK_MAKE_API_VERSION(0, 1, 3, atoi(argv[4]));
    vk_caps.driver_id = atoi(argv[1]), ctx.has_mesh = atoi(argv[2]), ctx.has_buffer_device_address = atoi(argv[3]);
    mesh_env = argc > 5 ? argv[5] : NULL;
    int on = vk_mesh_cs_on();
    printf("%d\n", on);
    return 0;
}
"""

AMD, RADV, NVIDIA, INTEL_WIN, ANV = 1, 3, 4, 5, 6


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "int vk_mesh_cs_on(void)")
    frozen = srccut.function(ROOT / "runtime/gfx/vk/device/vk.h", "static inline int vk_intel_frozen(")
    return srccut.build(tmp_path_factory.mktemp("mesh"), HARNESS, {"on.inc": cut, "frozen.inc": frozen})


@pytest.mark.parametrize(
    ("driver", "mesh", "bda", "env", "compute"),
    [
        (AMD, 1, 1, None, 1),  # dba98687, #88
        (RADV, 1, 1, None, 1),  # f2895b96, #4 #43 #50 #225
        (NVIDIA, 1, 1, None, 0),
        (INTEL_WIN, 1, 1, None, 1),  # #640
        (ANV, 1, 1, None, 1),  # #1235
        (ANV, 0, 1, None, 1),  # no mesh shaders
        (INTEL_WIN, 1, 1, "0", 0),
        (RADV, 1, 1, "0", 0),
        (NVIDIA, 1, 1, "1", 1),
        (RADV, 1, 0, None, 0),  # no buffer addresses: no compute form
    ],
)
def test_the_form_of_a_task_mesh_draw(exe: Path, driver: int, mesh: int, bda: int, env: str | None, compute: int) -> None:
    r = srccut.run(exe, str(driver), str(mesh), str(bda), "300", *([env] if env else []))
    assert r.returncode == 0 and int(r.stdout) == compute, r.stderr


@pytest.mark.parametrize(
    ("driver", "api", "env", "compute"),
    [
        (INTEL_WIN, 215, None, 0),  # UHD 630, driver 101.2145
        (INTEL_WIN, 215, "1", 1),  # asked for
        (INTEL_WIN, 250, None, 1),  # a newer Intel driver without mesh shaders
        (AMD, 215, None, 1),
    ],
)
def test_intels_frozen_driver_draws_none(exe: Path, driver: int, api: int, env: str | None, compute: int) -> None:
    r = srccut.run(exe, str(driver), "0", "1", str(api), *([env] if env else []))
    assert r.returncode == 0 and int(r.stdout) == compute, r.stderr
