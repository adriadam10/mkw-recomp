"""What the runtime decides by the GPU's driver (runtime/gfx/vk/device/vk.h), cut from the source:

- vk_intel_frozen: Intel's Vulkan 1.3.215 and before, where FSR 3.1 (tests/runtime/gfx/vk/exec/
  test_vk_tmp_ffx_load.py) and dynamic vertex input stay off (#1371).
- vk_amd_polaris: every Polaris card, whose driver stipples the UI with dynamic alpha to coverage (#1045: the RX 580
  2048SP has another device number than the RX 580), and not Vega or RDNA.
- vk_dyn_vertex_unstored: AMD's own driver stores no pipeline with dynamic vertex input, so every start on Windows built
  thousands again (0 of 614-5,293 in the cache, 0.1.27 to 0.1.30); the branch Vega and Polaris stay on does store them.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_old_drivers.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define VK_MAKE_API_VERSION(v, ma, mi, p) ((uint32_t)(v) << 29 | (uint32_t)(ma) << 22 | (uint32_t)(mi) << 12 | (uint32_t)(p))
typedef struct { uint32_t vendorID, deviceID, apiVersion; } VkPhysicalDeviceProperties;
typedef enum {
    VK_DRIVER_ID_AMD_PROPRIETARY = 1, VK_DRIVER_ID_AMD_OPEN_SOURCE, VK_DRIVER_ID_MESA_RADV, VK_DRIVER_ID_NVIDIA_PROPRIETARY
} VkDriverId;
#include "frozen.inc"
// VENDOR DEVICE MINOR PATCH: Intel's frozen driver, a Polaris card. DRIVER GPL MESH: vk_dyn_vertex_unstored
int main(int argc, char **argv) {
    if (argc == 4) {
        printf("%d\n", vk_dyn_vertex_unstored((VkDriverId)atoi(argv[1]), atoi(argv[2]), atoi(argv[3])));
        return 0;
    }
    VkPhysicalDeviceProperties p = {(uint32_t)strtoul(argv[1], 0, 16), (uint32_t)strtoul(argv[2], 0, 16),
                                    VK_MAKE_API_VERSION(0, 1, atoi(argv[3]), atoi(argv[4]))};
    printf("%d%d\n", vk_intel_frozen(&p), vk_amd_polaris(&p));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    vk_h = ROOT / "runtime/gfx/vk/device/vk.h"
    cut = "".join(srccut.function(vk_h, f"static inline int {name}(") for name in ("vk_intel_frozen", "vk_amd_polaris", "vk_dyn_vertex_unstored"))
    return srccut.build(tmp_path_factory.mktemp("drivers"), HARNESS, {"frozen.inc": cut})


@pytest.mark.parametrize(("gpu", "want"), [
    (("8086", "591b", "3", "215"), "10"),   # HD 630 (#1371)
    (("8086", "56a0", "3", "289"), "00"),   # Arc A770
    (("8086", "591b", "4", "309"), "00"),   # a newer Vulkan
    (("1002", "67df", "3", "260"), "01"),   # RX 470 to 590
    (("1002", "6fdf", "3", "260"), "01"),   # RX 580 2048SP (#1045)
    (("1002", "67ff", "3", "260"), "01"),   # RX 560
    (("1002", "699f", "3", "260"), "01"),   # RX 550
    (("1002", "687f", "3", "260"), "00"),   # Vega 56
    (("1002", "7550", "4", "309"), "00"),   # RX 9070
    (("10de", "67df", "3", "260"), "00"),
])  # fmt: skip
def test_which_gpus_are_on_a_frozen_driver(exe: Path, gpu: tuple[str, ...], want: str) -> None:
    assert srccut.run(exe, *gpu).stdout.strip() == want


@pytest.mark.parametrize(("driver", "want"), [
    (("1", "1", "1"), "1"),   # RX 6600, 7600, 9070 on Windows
    (("1", "1", "0"), "1"),   # RX 5700 XT (#1463): libraries, no mesh shaders
    (("1", "0", "1"), "1"),   # Radeon 890M on 25.10, the libraries off (#1548)
    (("2", "1", "1"), "1"),   # AMDVLK on Linux: the same code
    (("1", "0", "0"), "0"),   # Vega and Polaris on Windows: 3,999 of 4,000 in the cache
    (("3", "1", "1"), "0"),   # RADV
    (("4", "1", "1"), "0"),   # NVIDIA
])  # fmt: skip
def test_which_drivers_store_no_pipeline_with_dynamic_vertex_input(exe: Path, driver: tuple[str, ...], want: str) -> None:
    assert srccut.run(exe, *driver).stdout.strip() == want
