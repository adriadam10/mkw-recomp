"""The game's water textures of runtime/gfx/vk/tex/vk_tex_water.c, which keep the game's own filtering when MKW_ANISO
raises the rest (#1314): each is recognized by the hash of its first bytes and its size, never without the setting,
and a texture of another size, without mip levels or with less storage than is hashed is never read.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_water.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_water.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define WATER_HASHED 16384u
typedef struct { uint32_t width, height, levels; } nvn_texdesc;
typedef struct { const void *mem; nvn_texdesc d; struct { uint64_t size; } L; } tex_t;
static const char *aniso;
static uint64_t hash;
static int hashed;
static const char *cfg_value(const char *k) { (void)k; return aniso; }
static uint64_t vk_texpre_hash(const void *p, uint64_t n) { (void)p; hashed += n == WATER_HASHED; return hash; }

#include "water.inc"

// aniso hash width height levels size
int main(int argc, char **argv) {
    (void)argc;
    aniso = argv[1], hash = strtoull(argv[2], NULL, 16);
    tex_t t = {argv, {(uint32_t)atoi(argv[3]), (uint32_t)atoi(argv[4]), (uint32_t)atoi(argv[5])}, {(uint64_t)atoi(argv[6])}};
    int r = vk_tex_water(&t);
    printf("%d %d\n", r, hashed);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(SOURCE, "static const struct { uint64_t hash;", "};")
        + "};\n"
        + srccut.function(SOURCE, "float vk_tex_aniso_min(void)")
        + srccut.function(SOURCE, "int vk_tex_water(")
    )
    return srccut.build(tmp_path_factory.mktemp("water"), HARNESS, {"water.inc": cut})


def water(exe: Path, aniso: str, hsh: str, w: int, h: int, levels: int = 10, size: int = 90112) -> str:
    return srccut.output(exe, aniso, hsh, str(w), str(h), str(levels), str(size)).strip()


WAVES = "9c66ebccd1679e92"  # CmnTex_Special_Water_Nrm


def test_every_water_texture(exe: Path) -> None:
    rows = re.findall(r"\{0x([0-9a-f]{16})ull, (\d+)\}", SOURCE.read_text(encoding="utf-8"))
    assert len(rows) == 11 and len({h for h, _ in rows}) == 11
    for hsh, w in rows:
        assert water(exe, "16", hsh, int(w), int(w)) == "1 1"


def test_others_keep_the_setting(exe: Path) -> None:
    assert water(exe, "16", "123", 512, 512) == "0 1"
    assert water(exe, "16", WAVES, 1024, 1024) == "0 1"  # its bytes, another size


def test_not_read_when_it_cannot_matter(exe: Path) -> None:
    assert water(exe, "game", WAVES, 512, 512) == "0 0"
    assert water(exe, "16", WAVES, 512, 256) == "0 0"
    assert water(exe, "16", WAVES, 512, 512, levels=1) == "0 0"
    assert water(exe, "16", WAVES, 512, 512, size=8192) == "0 0"
