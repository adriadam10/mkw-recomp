# runtime/ui/glyphs

Button icons matching the controller: in the game's icon sheet and in the menu.

| File | What it is |
|---|---|
| `glyphs.c`, `glyphs.h` | Button icons matching the controller: the game's icon sheet (PicFont, 40 cells) is redrawn (the first time on upload, a change on a thread of its own, so the upload only copies it) with Xbox, PlayStation or keyboard and mouse buttons, following the bindings; `MKW_BUTTON_ICONS` (auto from the last device; in split screen each player's part shows their own controller's, `gfx/vk/tex/vk_tex_glyph.c`). `MKW_GLYPH_DUMP=<dir>` dumps the sheet |
| `glyph_draw.c`, `glyph_draw.h` | Drawing those icons: shapes by signed distance and text with stb_truetype (from SavageWindRecomp, MIT), composed in the game's style (white body, grey symbol, translucent border) |
| `pad_icons.cpp`, `pad_icons.h` | The same icons with ImGui primitives for the "Controller" column of Controls (F1 menu and start screen) |
