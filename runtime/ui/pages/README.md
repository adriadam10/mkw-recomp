# runtime/ui/pages

The native start screen's core pages (owner 0 of the UI registry), drawn through [ui/kit](../kit/README.md) inside the
[shell](../shell/README.md)'s content area. The contract is `pages.h` (`ShellCtx`, `PageRect`, one function per page,
`pages::title`). A page reads and changes state only through the runtime's UI-free logic, never with ImGui windows.

The smaller pages (setup, update, profiles, whats_new, about, tools) are each two files: `<page>_view.cpp` draws from a
plain snapshot struct and answers with what the player asked for, and never calls the runtime, so `tests/ui/pages`
rasterises it with fake states; `<page>.cpp` is the glue that fills the snapshot every frame and makes the calls
(`setup_start`, `update_fetch_start`, `players_list`, `tool_start`, `lastrun_state`... the same as ui/launcher does).

| File | What it is |
|---|---|
| `pages.h` | The contract: what a page gets from the shell and the page functions |
| `home.cpp` | `pages::home` (declared in the shell's `shell_view.h`): the player's chip and the mods' side entries at the top, the tiles (Play, the mods' cards, Get Mods, Game files, What's new, the update when one is offered) with the focused one's title above, the state line (the game files, the GPU, the last run's end), and the dock (Play, the mods' icons, Mods, Settings, Profiles, What's new, Tools, Fullscreen, Quit). The mods' items come from the UI registry (`mkw_ui.h` home items); nothing about any mod is written in it. Test: `tests/ui/shell` |
| `pages_titles.cpp` | `pages::title`: the translated header title of every page id (NULL for a mod's own page and unknown ids) |
| `pages_layout.h` | What the pages above share: the content column, scroll helpers, cards in a tone, wrapped text measured before it is drawn, a progress bar, a state line |
| `pages_env.h` | What their glue asks the machine: the program's folder, the releases' repository, opening a link |
| `settings_rows.h`, `settings_rows.cpp` | The settings rows without drawing: a row of the settings recorder (`ui/menu/option_rows.h` `OptSink`, `MkwSettingRow`) copied into strings of its own, the value a press sends (toggle, choice, slider with or without an automatic value, binding), and which rows a page shows (a row that depends on another setting is hidden until it applies, a locked one stays greyed with its reason, a heading with nothing left under it goes) |
| `settings_view.h`, `settings_view.cpp` | The Settings frame, `[sidebar \| rows]`, over a `SettingsSource`: the tabs in the sidebar (the focus selects, LB / RB step), the shown tab's rows with the kit's row widgets, the dot of a changed value, "after restart" in the game, the reset's question, a binding's capture |
| `settings.cpp` | `pages::settings`: the source over the runtime (`settings_tab_record` replays each tab and applies a change as the menu's row does; `opt_save_tick` writes mkw.ini), plus the mods' tabs of the in-game menu (`MkwPluginApi.settings_tab`), which draw through Dear ImGui in a window over the pane |
| `mods_view.h`, `mods_view.cpp` | The Mods page over a `ModsSource`: import a zip or a folder (pick, name, the risk to accept, progress, result, an archive's variants), "Installed" with the All / On / Off / Updates filters, a line a mod (A: its details in a drawer; Update, Options and the switch as stops; X on / off, Y all off and back on), the conflicts' question, the drawer (switch, warnings, Options, contents, Delete behind a question) |
| `mods.cpp` | `pages::mods`: the source over the runtime's mods logic (`ui/launcher/mods.h`); Options opens `mod:<folder>/options` when the mod registered that page through `mkw_ui.h`, else the older `MkwPage` options (`ui/launcher/mod_page.h`) in a Dear ImGui window over the page; tells the shell when the set of enabled mods changed (`shell_mods_changed`) |
| `get_mods_parse.h`, `get_mods_parse.cpp` | The Get Mods page's data (a card, a mod's page and files, the list, an install's state) and the reading of `tools/mod/gamebanana.py`'s event lines, a 1-Click link, the categories of a page and a size's text; no window, process or file |
| `get_mods_view.h`, `get_mods_view.cpp` | The Get Mods page over a `GetModsSource`: search with the on-screen keyboard, the orders (most downloaded, newest, most liked) and the page's categories as chips, a grid of cards with the mod's picture (the kit's tile), pages (buttons, LB / RB), the NSFW choice (Y; the pictures of a mature mod are asked blurred), a mod's page in a drawer (author, license, rating, screenshots enlarged with A, files with Install behind a question and the risk to accept, GameBanana's page, the description), the install's progress card and its result as a toast, a failed list with Try again |
| `get_mods_gb.h`, `get_mods_gb.cpp` | The page's network side: `tools/mod/gamebanana.py` as one child process at a time with a queue (list, a mod's page, a download into `<game>/mods/.downloads`) read by a thread of ours, and the preview pictures (a second process fetches them into `<game>/mods/.gamebanana/img`; they are decoded here, blurred as a dozen pixels when asked, and made textures by the shell's texture service) |
| `get_mods.cpp` | `pages::get_mods` (id `get_mods`, `get_mods/<GameBanana mod id>`): the source over `get_mods_gb.cpp`; an install hands the downloaded file to the Mods page's own import (`mods_pick`, `mods_import_start`) and tells the shell when it is done (`shell_mods_changed`); an archive of several mods goes on in the Mods page; NSFW mods are `MKW_GB_MATURE`; `shell_gb_install` keeps a 1-Click link (`--gb-install`) for the page to open |
| `setup_view.h`, `setup_view.cpp`, `setup.cpp` | `pages::setup`: first run and "set up again": the copy (folder, .nup, .nx, the copies found), how the RomFS is kept, the setup's steps with progress, its failure and end |
| `update_view.h`, `update_view.cpp`, `update_hooks.h`, `update.cpp` | `pages::update`: the update offered, downloaded, set up beside, Restart with it, Check now, Undo update; `update_hooks.h` is what the shell asks (relaunch after the window is gone, the release just installed) |
| `profiles_view.h`, `profiles_view.cpp`, `profiles.cpp` | `pages::profiles`: players, play as, rename and new with the on-screen keyboard, remove behind a question |
| `whats_new_view.h`, `whats_new_view.cpp`, `whats_new.cpp` | `pages::whats_new` (the home's bell): the releases' notes as MKWMP's What's New page, one card a release (version, date or Not released, This version, Pre-release, the notes through `kit::Doc`, each block a stop), under the update on offer (its button and the new release's highlights); the notes come from `tools/prepare/update.py releases` (GitHub's releases of the fork, asked when the page opens) through the cache `<game>/release-notes.txt`, so the page opens at once and offline |
| `whats_new_notes.h`, `whats_new_notes.cpp`, `whats_new_changelog.cpp` | The page's releases without a window, process or file: the cache's reading, `CHANGELOG.md`'s sections (built in with `#embed`: the notes before the first answer and those of a build that is no release), a release's own part (without the template's Install, Updating, Reporting and the tests), its highlights (the bold lead-ins of its items), the release in use (git describe's version too) and the list shown |
| `about_view.h`, `about_view.cpp`, `about.cpp` | `pages::about`: version, licences (Nunito OFL, Dear ImGui MIT, ...), credits ("UI ported from MKWMP") |
| `tools_view.h`, `tools_view.cpp`, `tools.cpp` | `pages::tools`: back up and open saves, desktop shortcut, the last run's notice, report a problem, open the logs |

Settings and Mods are split the same way, with a source class instead of a snapshot (`SettingsSource`, `ModsSource`):
the view asks it for the rows and tells it what the player did. Their only Dear ImGui windows are the ones a mod's
older pages need (a mod's tab of the in-game menu's settings, a mod's `MkwPage` options), which the runtime draws with
Dear ImGui's own widgets. Get Mods is split the same way (`GetModsSource`), with the network side in its own file. Not in
the Mods page yet: updates of a mod (the runtime's logic knows none).

Not carried over from the start screen's pages yet: choosing another game folder (it restarts the start screen), Add to
Steam (it draws the library images with the start screen's renderer), the file browser for a window with no system
dialog, and the GPU warning card; see the TODOs in each file's header.

Tests: `tests/ui/pages/`.
