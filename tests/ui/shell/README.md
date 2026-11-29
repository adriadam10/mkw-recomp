# tests/ui/shell

The native start screen's shell (`runtime/ui/shell`) and its home (`runtime/ui/pages/home.cpp`) on a headless ImGui
context, with the real UI registry and a fake mod in it; no window, SDL or runtime.

| File | What it checks |
|---|---|
| `test_ui_shell.py` | Builds `t_ui_shell.cpp` with `shell_stack.cpp`, `shell_view.cpp`, `shell_modpage.cpp`, `home.cpp`, `pages_titles.cpp`, `registry.c` (as C, its own object), the kit and `../harness/` (`menu_text` is the English of `i18n/ui/mkw.pot`, written into a stub), requires the shell's files to build without a warning under `-Wall -Wextra`, and runs it against `../golden/`; `UPDATE_GOLDEN=1` rewrites the `shell_*.png` goldens (and compresses them) |
| `t_ui_shell.cpp` | The page ids' routes (core pages with and without an argument, `mod:<folder>/<page>`, what names no page); the stack (push, back, replace, the depth limit, the slide and fade of the page on top); the view with stub pages: a page opened with its argument and `entered` once, the focus given back on Back, Back taken by a page, `home` from anywhere, Play (the setup first, or the game), Quit, the fullscreen button, a start on another page, `shell_mods_changed`; a fake mod: its home items (card, side entry, dock icon) activated, its `[sidebar \| content]` page built with `opened` once per opening, a toggle, a range, an action row, a button and a card answered by the next build, Back from the content to the sidebar, a list item's actions in a modal, a page it asks to open, its toast, and its page and items gone when it is closed, with one notice; then the home with the mod's items (light, dark), the home without a mod and without game files, the mod's page and a core page's frame at 960 x 540 against their goldens; `t_ui_shell GOLDEN_DIR OUT_DIR` |
