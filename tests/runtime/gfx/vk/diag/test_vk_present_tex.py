"""runtime/gfx/vk/diag/vk_present_tex.c, compiled whole with stubs: MKW_TRACE=present says which display texture each
present shows, and marks one shown again with nothing drawn into it since (#1165).

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_present_tex.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_present_tex.c"
HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
typedef struct { struct { int width, height; } d; uint8_t *mem; } tex_t;
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f), vprintf(f, a), va_end(a);
    putchar('\n');
}
#include "present_tex.inc"
int main(void) {
    static uint8_t mem[16];
    tex_t t[12];
    for (int i = 0; i < 12; i++) t[i] = (tex_t){{1920, 1080}, mem + i};
    uint64_t f = 0;
    for (int i = 0; i < 3; i++) vk_present_tex_shown(&t[i], ++f);
    vk_present_tex_write(&t[0]), vk_present_tex_draw(&t[0], 0), vk_present_tex_draw(&t[0], 1);
    vk_present_tex_shown(&t[0], ++f);   // 4: drawn
    vk_present_tex_shown(&t[1], ++f);   // 5: not drawn since frame 2
    vk_present_tex_write(&t[2]);        // while frame 6 is recorded
    vk_present_tex_shown(&t[0], ++f);   // 6
    vk_present_tex_shown(&t[2], ++f);   // 7: drawn during 6
    vk_present_tex_draw(NULL, 0), vk_present_tex_write(&t[9]);   // no target; one never shown
    for (int i = 3; i < 12; i++) vk_present_tex_shown(&t[i], ++f);   // more than the table holds
    vk_present_tex_shown(&t[11], ++f);
    return 0;
}
"""


def test_a_texture_shown_again_without_a_draw_is_named(tmp_path: Path) -> None:
    body = "\n".join(line for line in SOURCE.read_text(encoding="utf-8").splitlines()
                     if line not in ('#include "host.h"', '#include "vk.h"'))  # fmt: skip
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"present_tex.inc": body})).stdout.splitlines()
    assert "first time" in out[0] and "first time" in out[2]
    assert out[3] == ("present: frame 4 shows texture 0, last shown at frame 1: 1 passes and copies into it since, "
                      "1 draws, 1 draws skipped")  # fmt: skip
    assert out[4].startswith("present: frame 5 shows texture 1, last shown at frame 2: 0 passes")
    assert out[4].endswith("OLD PICTURE: nothing was drawn into it")
    assert "OLD PICTURE" in out[5]
    assert out[6].endswith("drawn in an earlier frame")
    assert "last shown at frame 16" in out[-1]
