# runtime/ui/pages/hdrumble

The native HDrumble page (`hdrumble` and `hdrumble/advanced`) over the menu's HDrumble recorder.

| File | What it is |
|---|---|
| `hdrumble_view.h`, `hdrumble_view.cpp` | Pure two-column drawing over an `HdRumbleSource`: rows on the left (sliders clamp the drawn bar at 2x default while arrows still reach the real max), optional in-game heading (`HDrumble` / `HDrumble › Advanced`), controller status, artwork, active row title, description and default value on the right, and the `hdrumble.reset` confirmation modal |
| `hdrumble_art.h`, `hdrumble_art.cpp` | Decodes `hd_pad_art.inc` layers through `hd_pad_art_decode`, tints highlight layers to the active theme's accent colour, caches textures through `ui_reg_textures()`, and resets on theme/contrast changes or device release |
| `hdrumble.cpp` | `pages::hdrumble`: connects `hdrumble_view` to `hdrumble_record`, `hdrumble_reset_all`, `hdrumble_row_part`, `hdrumble_status_info`, and `hdrumble_art_tex`, applies start-screen row rules, and ticks `opt_save_tick` |
