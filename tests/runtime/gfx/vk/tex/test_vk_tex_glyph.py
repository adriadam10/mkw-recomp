"""Each player's button icons in split screen (runtime/gfx/vk/tex/vk_tex_glyph.c, #1400), cut from the real source:

- vk_glyph_seat: a viewport on exactly a half or a quarter of the target is that player's part; the whole target, any
  other rectangle and a player whose icons are player 1's keep the game's sheet.
- vk_glyph_poll: only a player whose icons differ from player 1's gets a sheet; one is drawn at a time, and it counts
  once it is up; the last one stays until the next is drawn.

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
volatile uint32_t vk_glyph_seats;
static struct { VkImage image; VmaAllocation alloc; uint32_t gen; } own[SEATS];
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
#include "seat.inc"
#include "poll.inc"

static void drawn(void) { job.gen = gens[job.seat], job.state = DRAWN; }
static void uploaded(void) { own[job.seat].image = 7, own[job.seat].gen = job.gen, job.state = IDLE; }
static void show(void) { int r = vk_glyph_poll(); printf("%d:%x:%d:%d ", r, vk_glyph_seats, spawned, job.state == IDLE ? 0 : job.seat); }

int main(int argc, char **argv) {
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
        "poll.inc": srccut.function(SOURCE, "int vk_glyph_poll("),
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
