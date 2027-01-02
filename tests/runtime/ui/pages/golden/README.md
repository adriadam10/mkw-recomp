# tests/runtime/ui/pages/golden

The core pages' images.

| File | Drawn by |
|---|---|
| `pages_settings*.png`, `pages_mods*.png` | `../test_pages_settings_mods.cpp`: the Settings page over a fake recorder (the Graphics tab, `_dark` in the dark theme, `_controls` the binding rows with a cell being captured) and the Mods page over fake mods (the list, `_dark`, `_drawer` a mod's details, `_drawer_gb` those of a mod installed from GameBanana with its picture, author and version, `_drawer_gb_dark` scrolled to its counts, its page and its description), at 960 x 540 |
| `pages_explorer*.png` | `../explorer/test_explorer.cpp`: the file explorer over a fake disk, a file to pick (the places, the list, Open in file manager), `_dark` a folder to pick (Use this folder), `_browse` a mod's files (no places, Up at its floor), at 960 x 540 |
| `pages_get_mods*.png` | `../get_mods/test_get_mods.cpp`: the Get Mods page over a fake GameBanana source (the grid of cards, `_dark`, `_drawer` a mod's page with its files, `_confirm` the install's question, `_risk` the same with the risk still to accept, `_progress` the download's card, `_failed` a list that did not come), at 960 x 540; the cards' pictures are the kit's plain art (the test hands out no texture) |
| `pages_misc_*.png` | `../test_pages_misc.cpp`: a page of the smaller core pages each (setup, update, profiles, what's new, about, tools) with a fake state, at 960 x 540; `_dark` in the dark theme |
| `pages_hdrumble_light.png`, `pages_hdrumble_dark.png`, `pages_hdrumble_advanced.png`, `pages_hdrumble_xbox.png`, `pages_hdrumble_none.png` | `../test_pages_hdrumble.cpp`: the HDrumble page over a fake source (a DualSense in both themes, its Advanced page, an Xbox pad, no controller), at 960 x 540; the controller picture is a plain box there |
