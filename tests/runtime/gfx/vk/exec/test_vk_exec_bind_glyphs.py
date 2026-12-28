"""The button icon sheet each split-screen player's draws sample (runtime/gfx/vk/exec/vk_exec_bind.c tex_info, #1400),
cut from the real source with the lookups stood in:

- a draw in the part of a player with icons of their own gets that player's sheet; player 1's part, a shared screen,
  another texture, a storage binding and players who all have the same icons keep the game's descriptor.
- the texture lock is taken for the first draw with a view only, once per recording thread: taken at every binding it
  made the chunks of MKW_REPLAY_PAR wait for each other (review of #1426). A sheet's image that came or went is looked
  up again.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_bind_glyphs.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
BIND = ROOT / "runtime/gfx/vk/exec/vk_exec_bind.c"
GLYPH = ROOT / "runtime/gfx/vk/tex/vk_tex_glyph.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>

typedef uintptr_t VkImage, VkImageView;
enum { VK_IMAGE_LAYOUT_GENERAL = 1, SHEET = 50, OTHER = 60 };
typedef struct { VkImageView imageView; int imageLayout; } VkDescriptorImageInfo;
typedef struct { uint32_t width, height; } VkTexImage;
typedef struct { int type; } GfxShaderRes;
typedef struct { int has_vp; float vp[1][4]; struct { const VkTexImage *img; } color[1]; } VkExec;
static uint32_t vk_glyph_seats, vk_glyph_gen = 1;
static int vk_glyph_is_sheet(VkImage i) { return i == SHEET; }
static int locks, own_version;
static void tex_lock_once(int *locked) { if (*locked != 2) locks++, *locked = 2; }
// The game's descriptor: handle 1 and 2 are two views of the sheet, 3 another texture
static VkImage tex_info_any(VkExec *ex, const GfxShaderRes *r, uint64_t h, int storage, int separate,
                            VkDescriptorImageInfo *out, int *locked) {
    (void)ex, (void)r, (void)storage, (void)separate, (void)locked;
    *out = (VkDescriptorImageInfo){(VkImageView)h, 0};
    return h == 3 ? OTHER : SHEET;
}
static int tex_info_seat(VkExec *ex, const GfxShaderRes *r, uint64_t h, int seat, VkDescriptorImageInfo *out) {
    (void)ex, (void)r;
    *out = (VkDescriptorImageInfo){(VkImageView)(h * 100 + (uint64_t)seat * 10 + (uint64_t)own_version), VK_IMAGE_LAYOUT_GENERAL};
    return 1;
}
#include "seat.inc"
#include "bind.inc"

static const VkTexImage target = {1280, 720};
static void bind(uint64_t h, int storage, float x, float y, float w, float ht) {
    VkExec ex = {1, {{x, y, w, ht}}, {{&target}}};
    GfxShaderRes r = {0};
    VkDescriptorImageInfo out;
    int locked = 0, before = locks;
    tex_info(&ex, &r, h, storage, 0, &out, &locked);
    printf("%d%s ", (int)out.imageView, locks != before ? "L" : "");
}

int main(void) {
    bind(1, 0, 640, 0, 640, 360);       // the players all have player 1's icons
    vk_glyph_seats = 1u << 1 | 1u << 3;
    bind(1, 0, 0, 0, 640, 360);         // player 1's part
    bind(1, 0, 0, 0, 1280, 720);        // a shared screen
    bind(1, 0, 0, 360, 640, 360);       // player 3 has player 1's icons
    bind(3, 0, 640, 0, 640, 360);       // another texture
    bind(1, 1, 640, 0, 640, 360);       // a storage binding
    puts("");
    for (int i = 0; i < 2; i++) {       // players 2 and 4, two views of the sheet: a lock the first time only
        bind(1, 0, 640, 0, 640, 360), bind(2, 0, 640, 0, 640, 360);
        bind(1, 0, 640, 360, 640, 360), bind(2, 0, 640, 360, 640, 360);
    }
    puts("");
    own_version = 5, vk_glyph_gen++;    // an image came or went: looked up again, once
    bind(1, 0, 640, 0, 640, 360), bind(1, 0, 640, 0, 640, 360);
    vk_glyph_seats = 0;                 // everybody as player 1 again
    bind(1, 0, 640, 0, 640, 360);
    puts("");
    return 0;
}
"""


def test_a_players_draws_sample_their_own_sheet(tmp_path: Path) -> None:
    cuts = {
        "seat.inc": srccut.function(GLYPH, "int vk_glyph_seat("),
        "bind.inc": srccut.function(BIND, "static int glyph_seat(")
        + srccut.between(BIND, "// The view of seat's own sheet", "// What support_fill reads"),
    }
    out = srccut.run(srccut.build(tmp_path, HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))).stdout
    assert out.splitlines() == [
        "1 1 1 1 3 1 ",
        "110L 210L 130L 230L 110 210 130 230 ",
        "115L 115 1 ",
    ]
