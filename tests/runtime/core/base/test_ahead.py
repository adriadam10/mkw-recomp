"""The game a frame ahead of the GPU as one switch (MKW_GAME_AHEAD, runtime/core/base/ahead.c): the default its parts take is
the switch's value, off when it is unset, only where the memory mode allows it, and off before the device is known; and every part takes its default from it.

Usage: uv run pytest tests/runtime/core/base/test_ahead.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/base/ahead.c"
PARTS = {
    "runtime/gfx/nvn/api/nvn_api_core.c": 'rt_knob("FENCE_LATE", rt_ahead())',
    "runtime/gfx/vk/device/vk_sync.c": 'rt_knob("FENCE_LATE", rt_ahead())',
    "runtime/core/memory/memory_early_sub.c": 'rt_knob("EARLY_PART", rt_ahead())',
    "runtime/gfx/vk/mem/vk_mem_mstage.c": 'rt_knob("MIRROR_STAGE", rt_ahead())',
    "runtime/core/memory/memory_early.c": "strcmp(rt_ahead()",
}

HARNESS = r"""
#include <stdio.h>
#include <string.h>
#define rt_log(...) ((void)0)
static const char *set;
static const char *cfg_get(const char *n) { return !strcmp(n, "MKW_GAME_AHEAD") ? set : NULL; }
const char *rt_ahead(void);
#include "ahead.inc"
int main(int argc, char **argv) {
    set = argc > 1 ? argv[1] : NULL;
    printf("%s ", rt_ahead());
    rt_ahead_fits(0);
    printf("%s ", rt_ahead());
    rt_ahead_fits(1);
    printf("%s", rt_ahead());
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    return srccut.build(tmp_path_factory.mktemp("ahead"), HARNESS, {"ahead.inc": text[text.index("static int fits;") :]})


@pytest.mark.parametrize(
    ("value", "says"), [((), "0 0 0"), (("",), "0 0 0"), (("0",), "0 0 0"), (("1",), "0 0 1"), (("ab",), "0 0 ab")]
)
def test_the_parts_default(exe: Path, value: tuple[str, ...], says: str) -> None:
    assert srccut.run(exe, *value).stdout == says


@pytest.mark.parametrize("part", PARTS)
def test_every_part_takes_it(part: str) -> None:
    assert PARTS[part] in (srccut.ROOT / part).read_text(encoding="utf-8")
