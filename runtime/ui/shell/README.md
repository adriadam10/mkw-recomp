# runtime/ui/shell

The native UI's shell: what is on screen and who put it there. The registry of what the runtime and the mods
registered, and the native start screen that draws it with [ui/kit](../kit/README.md): the window, the page stack
with the launcher's transitions, the header and the hint bar, the routing of page ids to the core pages
([ui/pages](../pages/README.md)) and to the mods' pages, and the one Play sequence. The in-game overlay
([ui/overlay](../overlay/README.md)) draws the same registry with the same renderer of a mod's page.

Which start screen runs: `MKW_UI=native|classic` in the environment, else `shell` under `[ui]` in `mkw.ini`
(`MKW_SHELL`), `native` by default in this fork. `classic` is upstream's (`ui/launcher/launcher.cpp`), whose files
stay as upstream wrote them; `core/boot/main.c` picks one. The look is `ui_theme` (`light`, `dark`) and `ui_contrast`
(`low`, `normal`, `high`, `higher`) in the same section.

Page ids (`pages.h` `ShellCtx.open`): `home`, `settings[/<tab>]`, `mods[/<mod folder>]`, `setup`, `update`,
`profiles`, `whats_new`, `about`, `tools`, and `mod:<mod folder>/<page>` for a page a mod registered through
`plugin/mkw_ui.h` (Mods > a mod > Options opens `mod:<folder>/options`). The home is always the bottom of the stack:
opening `home` goes back to it.

| File | What it is |
|---|---|
| `registry.c`, `registry.h` | The UI registry and its build pass, plain C without any UI library. Pages (`[content]` or `[sidebar \| content]`), sidebar entries, overlay tabs, home items (dock icon, card, side panel entry, with a badge and an icon) and toasts, each owned by the runtime (owner 0) or by one plugin, set and removed at any time from any thread; `ui_reg_list` gives the renderer a sorted copy and `ui_reg_version` says when to take a new one. A page's content is a build callback that appends descriptors through `mkw_ui.h`'s `MkwUiBuilder`; `ui_reg_build` runs it into a `UiPass` (512 descriptors and a 64 KiB arena, allocated once) and the renderer walks the flat `UiItem` array. What the player did goes back with `ui_reg_event` and is reported by the next build, by id. `ui_reg_canvas` runs a canvas's draw callback and returns its triangles checked (every index and command inside its list, clips cut to the box). Every limit and every string is checked where it enters. A plugin's callbacks run under `plat_guard_run`: a fault empties the pass, closes that owner (its registrations go, later ones are refused), queues a `UiNotice` and calls its fault callback; the lock is never held while a plugin's code runs or its memory is read. `ui_reg_owner_name` gives the mod an owner was opened for. The plugins' way in is `plugin/ui_ext.c`. Test: `tests/runtime/test_ui_registry.py` |
| `shell.h` | The shell's interface: for `main.c` (`shell_native`, `shell_hooks`, `shell_run`, the game's paths, a page to start on) and for the pages beyond `pages.h` (`shell_exe_dir`, `shell_has_tools`, `shell_mods_changed`, `shell_back_used`, `shell_hints`, `shell_window`, `shell_fullscreen`, `shell_restart`, `shell_relaunch_update`, `shell_gpu_bad`, `shell_files_gone`) |
| `shell_host.cpp` | The start screen's window: SDL3 window and renderer as upstream opens them (size, Steam and Wayland cases, hidden until the first frame), Dear ImGui as the drawing layer with its SDL_Renderer back end, the kit and the view driven every frame, the theme from the settings, the fonts (Nunito, the Arabic and Devanagari glyphs the catalogs are written with, the system's font for a CJK or Thai menu language) rebuilt when the window's height or the language changes, the GPU check, the settings saved 400 ms after a change, upstream's file browser where the system's dialogs cannot open, and the `MKW_LAUNCHER_SHOT=<frame>[:<page id>]` test hook |
| `shell_view.h`, `shell_view.cpp` | A frame between the kit's `BeginFrame` and `EndFrame`, without SDL: the page on top with its transition, the header (`pages::title`), the hint bar, Back (a page may take it, a running setup and the settings' own questions hold it), the pages' `ShellCtx`, the routing to `pages::*` and to the mods' pages, and what the registry sends up: pages a mod asks to open, toasts as the kit's, one notice for a mod that faulted |
| `shell_stack.h`, `shell_stack.cpp` | Page ids parsed into routes, the stack of open pages with each one's remembered focus and scroll, and the transition of the page on top (56 units from the right going forward, from the left going back, 220 ms cubic out, opaque in 180 ms) |
| `shell_modpage.h`, `shell_modpage.cpp` | A mod's page drawn from its descriptors with the kit's widgets: `[content]` in one scrolling column or `[sidebar \| content]` with the page's entries; rows (toggle, choice, range, text with a password shown as dots, action), buttons, cards, lists (an item's actions asked in a modal), text, images and a canvas (the mod's triangles added to the draw list, cut to its box); what the player did goes back as registry events, the new value shown until the next build answers. Finds a mod's page by the mod's folder (`FindModPage`) |
| `shell_launch.h`, `shell_launch.cpp` | The start screen's decisions that are not drawing, each once: the Play sequence (a code mod changed: the setup builds the game code first, then the game; else the mods merged and the save copied when the mods changed), the start skipped from Steam's Big Picture or Gaming Mode, the start without a window, the first page, the work started after the window opens (the links' registration, the setup again after an update, the update check, the last run, the search for copies) and the game files that went missing. The checks are upstream's `launcher.cpp`'s, which has the Play sequence three times |
| `shell_look.h`, `shell_look.cpp` | The look both hosts take from the settings: the theme (`ui_theme`, `ui_contrast`) and the kit's fonts for the menu language (Nunito, the Arabic and Devanagari glyphs, a CJK or Thai menu's glyphs from the system's font) |
| `shell_feed.h`, `shell_feed.cpp` | What the registry sends up to whichever host draws: the mods' toasts as the kit's cards, one notice for a mod that faulted. The start screen's view and the in-game overlay both call it |
| `shell_input.h`, `shell_input.cpp` | SDL's events and gamepads as one `kit::Input` a frame: every connected controller by the game's layout (`MKW_PAD_LAYOUT`: a pad that labels its east button A confirms with it), the keyboard (arrows, Enter or Space, Esc or Backspace, X, F, Q, E, F1, F2; typed keys for the on-screen keyboard while it is up), the mouse, and one finger as the pointer |
| `shell_textures.h`, `shell_textures.cpp` | The mods' images in the start screen: RGBA8 handed over from any thread (`MkwUiApi.texture_create`), made SDL textures on the UI thread, resolved by handle for a descriptor or a canvas's command |

Tests: `tests/ui/shell/` (the routes, the stack, the view and a fake mod on a headless context, golden images of the
home and a mod's page), `tests/runtime/test_ui_registry.py` (the registry).

Not here yet: a toast's own action (the kit's toasts are not pressed), a first-run
welcome of a mod's, the desktop shortcut's card of upstream's main page (the Tools page has the button).
