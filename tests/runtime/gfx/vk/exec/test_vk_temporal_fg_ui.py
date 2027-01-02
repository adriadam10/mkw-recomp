"""Which game frames frame generation takes for a menu (runtime/gfx/vk/exec/vk_temporal.c vk_tmp_fg_ui_frame), cut from the real source: with an upscaler on, a frame without a picture without the HUD is a menu, except a split-screen race, which never has one (2-player races ran with frame generation paused from start to end, 0.1.26).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_temporal_fg_ui.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_temporal.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>

typedef uint64_t VkImage;
typedef int VkFormat;
enum { VK_TMP_OFF, VK_TMP_FSR4 = 3 };
static int engine = VK_TMP_FSR4, wanted = 1;
static VkImage hl_img;
static uint64_t hl_frame;
static int vk_tmp_engine(void) { return engine; }
static int hl_wanted(void) { return wanted; }
static int hlp_read(VkImage *img, VkFormat *fmt, uint32_t *w, uint32_t *h, uint64_t *frame) {
    *img = hl_img, *fmt = 0, *w = *h = 1, *frame = hl_frame;
    return 1;
}

#include "ui.inc"

static void show(const char *what, uint64_t frame) {
    int ui = vk_tmp_fg_ui_frame(frame);
    printf("%s %d\n", what, ui);
}

int main(void) {
    split_frame_note(1, 1);
    show("no picture yet", 1);
    hl_img = 1, hl_frame = 2, split_frame_note(2, 1);
    show("one player", 2);
    split_frame_note(3, 0);
    show("menu", 3);
    split_frame_note(4, 1);
    show("one view without the picture", 4);
    for (uint64_t f = 5; f <= 8; f++) split_frame_note(f, f == 8 ? 4 : 2);
    show("two views, the replay 3 frames ahead", 5);
    show("four views", 8);
    split_frame_note(13, 0);   // the slot of frame 5
    show("menu after the race", 13);
    engine = VK_TMP_OFF;
    show("upscaler off", 13);
    return 0;
}
"""


def test_a_split_screen_race_is_no_menu(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "static uint64_t split_frames[", "static int retarget_wanted(")
    exe = srccut.build(tmp_path, HARNESS, {"ui.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    assert srccut.output(exe).splitlines() == [
        "no picture yet 0",
        "one player 0",
        "menu 1",
        "one view without the picture 1",
        "two views, the replay 3 frames ahead 0",
        "four views 0",
        "menu after the race 1",
        "upscaler off 0",
    ]
