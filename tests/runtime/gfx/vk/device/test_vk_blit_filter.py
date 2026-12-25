"""The filter of the present's blit (runtime/gfx/vk/device/vk_fsr.c vk_blit_filter), cut from the source: nearest only
when the player asks for it (MKW_UPSCALER=nearest) and the picture does not shrink on either axis; bilinear otherwise,
as a picture made smaller without filtering loses thin lines.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_blit_filter.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/device/vk_fsr.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef enum { VK_FILTER_NEAREST = 0, VK_FILTER_LINEAR = 1 } VkFilter;
static const char *setting;
static const char *cfg_value(const char *k) { return strcmp(k, "MKW_UPSCALER") ? "" : setting; }
#include "filter.inc"
int main(int argc, char **argv) {   // SETTING CROP_W CROP_H PICTURE_W PICTURE_H
    (void)argc;
    setting = argv[1];
    puts(vk_blit_filter(atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), atoi(argv[5])) == VK_FILTER_NEAREST ? "nearest" : "linear");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = {"filter.inc": srccut.function(SOURCE, "VkFilter vk_blit_filter(")}
    return srccut.build(tmp_path_factory.mktemp("blit_filter"), HARNESS, cut, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("setting", "crop", "picture", "want"),
    [
        ("nearest", (1280, 720), (2560, 1440), "nearest"),
        ("nearest", (1280, 720), (1280, 720), "nearest"),  # 1:1: the same texels either way
        ("nearest", (2560, 1440), (1920, 1080), "linear"),  # made smaller
        ("nearest", (1920, 1080), (2560, 1000), "linear"),  # smaller on one axis
        ("bilinear", (1280, 720), (2560, 1440), "linear"),
        ("fsr", (1280, 720), (2560, 1440), "linear"),  # FSR not available: the blit it falls back to
    ],
)
def test_the_blit_filter(exe: Path, setting: str, crop: tuple[int, int], picture: tuple[int, int], want: str) -> None:
    r = srccut.run(exe, setting, *map(str, crop + picture))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == want
