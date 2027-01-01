"""Which sparse images go without tiles in their top levels (vk_sparse_drop of runtime/gfx/vk/tex/vk_sparse.c), cut out
of the source: the 8192x8192 terrain arrays by MKW_SPARSE_DROP or, with it unset or wrong, by the tile cap; never the
512x512 depth array, and never the last level of an image.

Why: a tile past the cap reads as zero, whatever its level, and on 4 and 6 GB cards the road went dark or black.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_drop.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/tex/vk_sparse.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static const char *knob;
static uint64_t cap_mib;
static const char *cfg_get(const char *key) { (void)key; return knob; }
static uint64_t budget(void) { return cap_mib ? cap_mib << 20 : UINT64_MAX; }
static uint32_t vk_default_sparse_drop(uint64_t mib) { return mib && mib < 1792 ? 1 : 0; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
#include "drop.inc"
int main(int argc, char **argv) {
    (void)argc;
    knob = argv[1][0] ? argv[1] : NULL, cap_mib = strtoull(argv[2], 0, 10);
    printf("%u %u %u\n", vk_sparse_drop(8192, 8192, 5), vk_sparse_drop(512, 512, 2), vk_sparse_drop(8192, 8192, 1));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = srccut.between(SOURCE, "#define DROP_SIDE", "\n") + "\n"
    body += srccut.between(SOURCE, "#define DROP_MAX", "static uint32_t drop_levels(void) {")
    body += srccut.function(SOURCE, "static uint32_t drop_levels(void) {")
    body += srccut.function(SOURCE, "uint32_t vk_sparse_drop(uint32_t w, uint32_t h, uint32_t levels) {")
    return srccut.build(tmp_path_factory.mktemp("drop"), HARNESS, {"drop.inc": body})


@pytest.mark.parametrize(
    ("knob", "cap", "terrain"),
    [("", 768, 1), ("", 2816, 0), ("", 0, 0), ("0", 768, 0), ("2", 2816, 2), ("auto", 768, 1), ("9", 768, 1)],
)
def test_levels_without_tiles(exe: Path, knob: str, cap: int, terrain: int) -> None:
    r = srccut.run(exe, knob, str(cap))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [str(terrain), "0", "0"]
