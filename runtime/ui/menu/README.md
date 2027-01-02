# runtime/ui/menu

The in-game menu (F1) and what it shares with the start screen: look, settings tabs and rows, control remapping.

| File | What it is |
|---|---|
| `menu.cpp`, `menu.h` | Menu core: ImGui state, event queue, controller navigation, Vulkan back end and pages; no window system |
| `menu_notice.cpp`, `menu_notice.h` | `menu_notice`: a timed line at the top of the picture, menu open or not (missing controllers) |
| `text_entry.cpp`, `text_entry.h` | The text entry of a software keyboard request (`sdk/swkbd/swkbd_sdl.c`): the request the game's thread waits on, taken and answered by the native overlay (`ui/overlay`: the UI kit's number pad, or its keyboard for a request for text), and the classic number pad drawn in the menu's frame when that overlay does not draw (`MKW_UI=classic`); worked with a controller, the mouse or the keys; `MKW_KEYPAD_TEST=<frame>` opens one to try it |
| `menu_sdl.cpp` | Event adapter for the SDL3 window |
| `settings_tabs.cpp`, `settings_tabs.h` | The settings tabs (bar and rows of each tab, including the [HDR controls](../../../tools/shaders/README.md#hdr-curves)), shared by the menu and the start screen; the Controls tab starts with each player's controller and its battery while the game runs |
| `menu_look.cpp`, `menu_look.h` | Colours and sizes of the menu, and the fonts it shares with the start screen (embedded Roboto, Noto Sans Arabic for the Arabic letters and the Hindi syllables' font) |
| `ui_bidi.cpp`, `ui_bidi.h` | Right-to-left lines (the Arabic catalog) drawn in visual order: ImGui's text renderer calls it per wrapped line (`imgui_draw.cpp`, marked `mkw-recomp:`) |
| `option_rows.cpp`, `option_rows.h` | Two-pane settings pages: rows of the `cfg.h` table on the left, description on the right (from SavageWindRecomp, MIT); their colours are the menu's unless a caller passes its own (`opt_look`) |
| `binds_page.cpp`, `binds_page.h` | Remapping rows of the controls tab (`input_map.h`, `MKW_BIND_*` lines) |
| `wheel_page.cpp`, `wheel_page.h` | Racing wheel rows of the controls tab, shown while a wheel is connected (`input/wheel.h`): what it reads now, the calibration of the pedals and paddles (each pedal's axis found as the one that moved furthest from rest, its full travel the furthest value), steering, pedal and force feedback settings (`MKW_WHEEL_*`) |
| `perf_lows.c`, `perf_lows.h` | The 1 % and 0.1 % lows of the last 1000 game frames on the performance overlay's FPS line (idea from MKW-THWOMP, MIT) |
| `menu_look.cpp`, `menu_look.h` | Colours and sizes of the menu, and the fonts it shares with the start screen (embedded Roboto) |
| `option_rows.cpp`, `option_rows.h` | Two-pane settings pages: rows of the `cfg.h` table on the left, description on the right (from SavageWindRecomp, MIT); their colours are the menu's unless a caller passes its own (`opt_look`). The recorder (`opt_sink_begin`): the same rows reported as `MkwSettingRow` instead of drawn, a change injected through the row's own write, for a plugin's page (plugin API 6, `settings_tab_record`) |
| `binds_page.cpp`, `binds_page.h` | Remapping rows of the controls tab (`input_map.h`, `MKW_BIND_*` lines); a capture a plugin's page started goes on with the menu shut (`binds_capture_tick`) |
| `hdrumble_rows.c`, `hdrumble_rows.h` | The HDrumble page's rows, in C without ImGui: which ones each kind of controller gets, in order. Test: `tests/runtime/ui/menu/test_hdrumble_rows.py` |
| `hd_pad_art.inc` | Layered controller artwork for the HDrumble page (RGBA8 zstd frames, drawn for RenHDrum, no third-party artwork) |
| `hdrumble_page.cpp`, `hdrumble_page.h` | HDrumble settings subpage, Advanced view and Controls entry row (`hd_pad_tex` over `plugin_texture_create`, `OptRowLook` layout, `hdrumble_record` for the `OptSink` recorder, `hdrumble_reset_all`, `hdrumble_row_part`, `hdrumble_status_info`, live RenHDrum toggle when loaded, `MKW_MENU_TEST_HD=<page>:<pad>:<code>,...` capture hook for both classic and native overlays) |
| `id_check.cpp`, `id_check.h` | ImGui ID conflicts written to `mkw.log` (window and page) instead of ImGui's red popup, for the menu and the start screen |
