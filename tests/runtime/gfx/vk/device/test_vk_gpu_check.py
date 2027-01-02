"""The pipeline caches' device and driver key (runtime/gfx/vk/device/vk_gpu_check.c key_of, vk_gpu_key_of), cut from
the source: "vendor:device:" and the driver's 32-hex-digit pipelineCacheUUID, so a driver update changes the key and
the setup warms the pipelines again (e88abb3f, #1034, #1051: 133 s of compiling with nothing on screen), and the
prewarm's stuck list keys on the same text (ae411b08, #1031).

- the key's text for a device's properties, and a new UUID gives another key.
- a buffer smaller than VK_GPU_CACHE_KEY_MAX gets an empty key, not a cut one.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_gpu_check.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_gpu_check.c"
HEADER = ROOT / "runtime/gfx/vk/device/vk_gpu_check.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define VK_UUID_SIZE 16
typedef struct { uint32_t vendorID, deviceID; uint8_t pipelineCacheUUID[VK_UUID_SIZE]; } VkPhysicalDeviceProperties;
#include "max.inc"
#include "key.inc"

int main(int argc, char **argv) {
    VkPhysicalDeviceProperties p = {0x10de, 0x2882, {0}};
    for (int i = 0; i < VK_UUID_SIZE; i++) p.pipelineCacheUUID[i] = (uint8_t)(i * 17 + (argc > 2));
    char key[VK_GPU_CACHE_KEY_MAX], small[VK_GPU_CACHE_KEY_MAX - 1] = "x";
    vk_gpu_key_of(&p, key, sizeof key);
    vk_gpu_key_of(&p, small, sizeof small);
    printf("%s [%s]\n", key, small);
    (void)argv;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "max.inc": srccut.between(HEADER, "enum { VK_GPU_CACHE_KEY_MAX", "\n") + "\n",
        "key.inc": srccut.function(SOURCE, "static void key_of(") + srccut.function(SOURCE, "void vk_gpu_key_of("),
    }
    return srccut.build(tmp_path_factory.mktemp("gpukey"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[str]:
    return srccut.output(exe, "k", *args).split()


def test_the_key_names_the_device_and_its_driver(exe: Path) -> None:
    key, small = out(exe)
    assert key == "10de:2882:" + "".join(f"{i * 17:02x}" for i in range(16))
    assert small == "[]"  # too small: empty, not cut
    assert out(exe, "new-driver")[0] != key  # a driver update: another key, the pipelines warmed again
