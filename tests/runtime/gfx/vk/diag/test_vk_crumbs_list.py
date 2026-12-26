"""MKW_GPU_CRUMBS_DRAW=list (runtime/gfx/vk/diag/vk_crumbs.c crumb_list), cut from the source: every mark but the upload
batches goes to the log when listing is on, and none when it is off.

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_crumbs_list.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/diag/vk_crumbs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>

enum { VK_CRUMB_UPLOAD, VK_CRUMB_PASS, VK_CRUMB_DISPATCH, VK_CRUMB_DRAW, VK_CRUMB_OP };
static int listing;
static void describe(uint32_t id, char *o, size_t size) { snprintf(o, size, "%u", id); }
#define rt_log(...) (printf(__VA_ARGS__), printf("\n"))
#include "list.inc"

int main(void) {
    crumb_list(VK_CRUMB_DRAW, 1);
    listing = 1;
    crumb_list(VK_CRUMB_DRAW, 2);
    crumb_list(VK_CRUMB_UPLOAD, 3);
    crumb_list(VK_CRUMB_PASS, 0);
    crumb_list(VK_CRUMB_DISPATCH, 4);
    return 0;
}
"""


def test_marks_listed_only_when_asked(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"list.inc": srccut.function(SOURCE, "static void crumb_list(")})
    assert srccut.run(exe).stdout.splitlines() == ["vk: crumb 2", "vk: crumb 4"]
