// Button icons for the device in use (ui/glyphs/glyphs.c): MKW's button glyph sheet (PicFont), redrawn as it is uploaded.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// The texture's level 0, as uploaded: format (NVN), w x h texels, its linear rows `row` bytes apart in lin. When it is the
// button glyph sheet its texels are replaced by the icons for the device in use; returns 1 when it is the sheet (whether
// or not it changed it), so the caller can upload it again when glyphs_generation changes.
int glyphs_apply(uint64_t addr, int format, uint32_t w, uint32_t h, uint8_t *lin, uint32_t row, uint32_t *gen);

int glyphs_ready(uint32_t shown);

// The icons in effect: MKW_BUTTON_ICONS, or with "auto" the device used last (input_last_device) and the controller's
// labels. Any thread.
enum { GLYPHS_NINTENDO, GLYPHS_XBOX, GLYPHS_PLAYSTATION, GLYPHS_KEYBOARD };
int glyphs_kind(void);

// Changes whenever the icons to draw change (device, controller, bindings, setting); polled by the upload path.
uint32_t glyphs_generation(void);

// The same for player 0-7's own icons (0: glyphs_generation), and their sheet drawn into GLYPHS_SHEET_BYTES of tight RGBA8
// rows: returns the generation drawn, 0 when the game's sheet has not been seen yet. ~50 ms: not on the game's or the replay's
// threads (gfx/vk/tex/vk_tex_glyph.c, which binds it for the draws in that player's part of a split screen, #1400).
enum { GLYPHS_SHEET = 1024, GLYPHS_SHEET_BYTES = GLYPHS_SHEET * GLYPHS_SHEET * 4 };
uint32_t glyphs_player_generation(int player);
uint32_t glyphs_player_draw(int player, uint8_t *out);

#ifdef __cplusplus
}
#endif
