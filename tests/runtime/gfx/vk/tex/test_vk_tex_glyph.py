"""Each player's button icons in split screen (runtime/gfx/vk/tex/vk_tex_glyph.c, #1400), cut from the real source:

- vk_glyph_seat: a viewport on exactly a half or a quarter of the target is that player's part; the whole target, any
  other rectangle and a player whose icons are player 1's keep the game's sheet.
- vk_glyph_poll: only a player whose icons differ from player 1's gets a sheet; one is drawn at a time, and it counts
  once it is up; the last one stays until the next is drawn.
- a sheet that finds no memory (vk_glyph_upload) waits seconds for its next try and does not keep the others from
  theirs, and an image made earlier is kept: the first player's failed ten times a second, and players 3 and 4 never got one (review of #1426).

- MKW_PLAYER_ICONS=0 leaves everybody the game's sheet.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_glyph.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_glyph.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkImage, VmaAllocation;
enum { SEATS = 4, GLYPHS_SHEET_BYTES = 16 };
volatile uint32_t vk_glyph_seats, vk_glyph_gen;
static int knob = 1;
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return knob; }
#define RT_KNOB_ON(mode) (mode)
static struct { VkImage image; VmaAllocation alloc; uint32_t gen; uint64_t retry_ns; } own[SEATS];
enum { IDLE, DRAWING, DRAWN };
static struct { volatile int32_t state; int seat; uint32_t gen; uint8_t *px; } job;
static uint32_t players, gens[SEATS];
static uint32_t input_player_mask(void) { return players; }
static uint32_t glyphs_player_generation(int p) { return gens[p]; }
static uint32_t glyphs_generation(void) { return gens[0]; }
static int spawned;
static void draw_main(void *arg) { (void)arg; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)fn, (void)arg, (void)name, (void)stack;
    return ++spawned;
}
static uint64_t now;
static uint64_t plat_now_ns(void) { return now; }

// What vk_glyph_upload needs of Vulkan
enum { VK_NULL_HANDLE, GLYPHS_SHEET = 2, VK_IMAGE_LAYOUT_UNDEFINED = 0, VK_IMAGE_LAYOUT_GENERAL, VK_IMAGE_ASPECT_COLOR_BIT = 1 };
typedef int VkCommandBuffer, VkBuffer;
typedef struct { struct { int aspect, level, layer, count; } imageSubresource; struct { int w, h, d; } imageExtent; } VkBufferImageCopy;
static struct { VkImage image; int levels, layers; } shape = {1, 1, 1};
static char staging[GLYPHS_SHEET_BYTES];
static int no_memory, tries[SEATS];
static int make_image(int p) { tries[p]++; if (p == no_memory) return 0; own[p].image = 7; return 1; }
static VkCommandBuffer vk_upload_begin_staging(size_t n, VkBuffer *b, void **m) { (void)n, *b = 0, *m = staging; return 0; }
static void vk_upload_end(void) {}
static void to_layout(VkCommandBuffer cb, VkImage im, int from, int before) { (void)cb, (void)im, (void)from, (void)before; }
#define vkCmdCopyBufferToImage(cb, sb, im, l, n, rg) ((void)(cb), (void)(sb), (void)(rg))
#define rt_log(...) ((void)0)
#include "seat.inc"
#include "poll.inc"
#include "upload.inc"

static void drawn(void) { job.gen = gens[job.seat], job.state = DRAWN; }
static void uploaded(void) { own[job.seat].image = 7, own[job.seat].gen = job.gen, job.state = IDLE; }
static void show(void) { int r = vk_glyph_poll(); printf("%d:%x:%d:%d ", r, vk_glyph_seats, spawned, job.state == IDLE ? 0 : job.seat); }

// Ten polls a second for s seconds, each sheet drawn at once
static void play(int s) {
    for (int i = 0; i < s * 10; i++, now += 100000000) {
        if (vk_glyph_poll()) vk_glyph_upload();
        if (job.state == DRAWING) drawn();
    }
    printf("%d,%d,%d:%x ", tries[1], tries[2], tries[3], vk_glyph_seats);
}

int main(int argc, char **argv) {
    if (argc == 3) {   // MKW_PLAYER_ICONS=0
        players = 15, gens[0] = 10, gens[1] = 20, gens[2] = 30, gens[3] = 40, knob = 0;
        play(4);
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "shape")) {   // player 2 has a sheet when the game's changes shape
        players = 3, gens[0] = 10, gens[1] = 20, play(2);
        shape.levels = 2, gens[1] = 30, play(2);
        printf("%d", (int)own[1].image);
        return 0;
    }
    if (argc == 2) {
        players = 15, gens[0] = 10, gens[1] = 20, gens[2] = 30, gens[3] = 40, no_memory = atoi(argv[1]);
        play(4), play(8);
        no_memory = 0, play(6);
        return 0;
    }
    if (argc == 8) {
        float vp[4];
        for (int i = 0; i < 4; i++) vp[i] = (float)atof(argv[1 + i]);
        printf("%d", vk_glyph_seat(vp, (uint32_t)atoi(argv[5]), (uint32_t)atoi(argv[6]), (uint32_t)atoi(argv[7])));
        return 0;
    }
    players = 1, gens[0] = 10, gens[1] = 20, gens[2] = 10, gens[3] = 30;
    show();                             // one controller: nothing
    players = 7, gens[1] = 10, show();  // three of one kind: nothing
    players = 15, gens[1] = 20, show(); // players 2 and 4 differ: 2's is sent to be drawn
    show();                             // still being drawn
    drawn(), show();                    // ready: to be uploaded, not shown yet
    uploaded(), show();                 // 2's is shown, 4's is sent
    drawn(), uploaded(), show();        // both
    gens[1] = 40, show();               // another controller: the old icons until the new are drawn
    gens[1] = 10, drawn(), uploaded(), show();   // now as player 1's: the game's own sheet again
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "seat.inc": srccut.function(SOURCE, "int vk_glyph_seat("),
        "poll.inc": srccut.between(SOURCE, "#define RETRY_NS", "\n") + "\n"
        + srccut.function(SOURCE, "int vk_glyph_poll("),
        "upload.inc": srccut.function(SOURCE, "void vk_glyph_upload("),
    }
    return srccut.build(tmp_path_factory.mktemp("glyph"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("vp", "size", "seats", "seat"),
    [
        ((0, 0, 1280, 720), (1280, 720), 14, 0),  # a shared screen
        ((0, 0, 640, 720), (1280, 720), 14, 0),  # two players
        ((640, 0, 640, 720), (1280, 720), 14, 1),
        ((640, 0, 640, 360), (1280, 720), 14, 1),  # three or four
        ((0, 360, 640, 360), (1280, 720), 14, 2),
        ((640, 360, 640, 360), (1280, 720), 14, 3),
        ((1260, 0, 1260, 1080), (2520, 1080), 14, 1),  # 21:9
        ((683, 0, 683, 769), (1367, 769), 14, 1),  # an odd size
        ((0, 360, 640, 360), (1280, 720), 2, 0),  # player 3 has player 1's icons
        ((320, 0, 640, 720), (1280, 720), 14, 0),  # a window in the middle is nobody's
        ((900, 500, 236, 236), (1280, 720), 14, 0),
        ((640, 100, 640, 360), (1280, 720), 14, 0),
        ((0, 0, 0, 0), (0, 0), 14, 0),
    ],
)
def test_whose_part_a_viewport_is(exe: Path, vp, size, seats, seat) -> None:
    assert srccut.run(exe, *map(str, (*vp, *size, seats))).stdout == str(seat)


def test_a_sheet_only_for_those_who_need_one(exe: Path) -> None:
    # vk_glyph_poll's answer : seats shown : sheets sent to be drawn so far : the seat being drawn
    assert srccut.run(exe).stdout.split() == [
        "0:0:0:0", "0:0:0:0", "0:0:1:1", "0:0:1:1", "1:0:1:1", "0:2:2:3", "0:a:2:0", "0:a:3:1", "0:8:3:0",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("seat", "want"),
    [
        # images tried for players 2, 3 and 4 : seats shown, after 4 s, 12 s, and 6 s more with memory again
        (1, ["1,1,1:c", "3,1,1:c", "4,1,1:e"]),
        (2, ["1,1,1:a", "1,3,1:a", "1,4,1:e"]),
        (3, ["1,1,1:6", "1,1,3:6", "1,1,4:e"]),
    ],
)
def test_a_failed_sheet_does_not_hold_up_the_others(exe: Path, seat, want) -> None:
    assert srccut.run(exe, str(seat)).stdout.split() == want


def test_an_image_made_earlier_is_kept_when_an_upload_fails(exe: Path) -> None:
    assert srccut.run(exe, "shape").stdout.split() == ["1,0,0:2", "1,0,0:2", "7"]


def test_the_switch_leaves_everybody_player_1s_icons(exe: Path) -> None:
    assert srccut.run(exe, "switch", "off").stdout.strip() == "0,0,0:0"
