# tests/ui/golden

Golden images of the UI tests, made by the tests themselves with `UPDATE_GOLDEN=1` and checked by eye before they are
committed. No game picture is ever stored here.

| File | Drawn by |
|---|---|
| `raster_shapes.png`, `raster_text.png`, `raster_clip.png`, `raster_fill_rule.png` | `../raster/t_ui_raster.cpp` |
| `kit_*.png` | `../kit/t_ui_kit.cpp`: a page of the UI kit's gallery each (`runtime/ui/kit/kit_gallery.cpp`) at 960 x 540; `_dark` in the dark theme, `_higher` at the highest contrast, `_bind_ps` and `_bind_switch` the binding rows as a PlayStation and a Switch controller draw them |
| `pages_settings*.png`, `pages_mods*.png` | `../pages/t_ui_pages_settings_mods.cpp`: the Settings page over a fake recorder (the Graphics tab, `_dark` in the dark theme, `_controls` the binding rows with a cell being captured) and the Mods page over fake mods (the list, `_dark`, `_drawer` a mod's details), at 960 x 540 |
| `pages_get_mods*.png` | `../pages/t_pages_get_mods.cpp`: the Get Mods page over a fake GameBanana source (the grid of cards, `_dark`, `_drawer` a mod's page with its files, `_confirm` the install's question, `_risk` the same with the risk still to accept, `_progress` the download's card, `_failed` a list that did not come), at 960 x 540; the cards' pictures are the kit's plain art (the test hands out no texture) |
| `shell_*.png` | `../shell/t_ui_shell.cpp`: the start screen's home with a fake mod's items (`shell_home`, `_dark` in the dark theme with the mod's dock icon focused), without a mod and without game files (`_plain`), the mod's `[sidebar \| content]` page (`shell_mod_page`) and a core page's header and hint bar around a stub (`shell_page`), a page with people (avatars, a state, a second line), a name's field, bars and a document (`shell_mod_extras`), the home with a count on a dock icon, pictures as icons and a toast that can be pressed (`shell_home_badges`; the font atlas stands in for the mod's picture), and a mod's welcome step as the start screen opens it (`shell_welcome`), at 960 x 540 |
| `overlay_*.png` | `../overlay/t_ui_overlay.cpp`: the in-game overlay with a fake mod's Online tab: the Game tab without a picture (`overlay_game`, `_dark` with Quit game focused), the mod's tab (`overlay_mod_tab`), the Mods tab (`overlay_mods`), a tab with a person as its icon, people and a bar (`overlay_mod_people`), and the picture half way into its tile, the font atlas standing in for the game's picture (`overlay_opening`) |
| `pages_misc_*.png` | `../pages/t_pages_misc.cpp`: a page of the smaller core pages each (setup, update, profiles, what's new, about, tools) with a fake state, at 960 x 540; `_dark` in the dark theme |
