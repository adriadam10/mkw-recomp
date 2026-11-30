# runtime/ui/kit

The native UI's widget kit: the MKWMP launcher's look (tokens, Nunito, line icons, focus ring, rows, tiles, dock,
modals, toasts, on-screen keyboard and number pad) drawn on a Dear ImGui draw list, with its state in one instance (`kit::Ui`). Dear
ImGui is the drawing layer only: no ImGui windows, widgets or input. The start screen (SDL_Renderer) and the in-game
overlay (Vulkan) are meant to share it; nothing draws with it yet (phase 0 of the native UI).

Pure by rule: no SDL, no Vulkan, no files, no `cfg`, no plugin API, no globals. A host gives it a draw list, the
target's size, the time and a `kit::Input` every frame. Sizes are stage units (1080 high whatever the window).

Ported from [MKWMP](https://github.com/anarqz/mkwmp) (`native/probe/src/ingame`, `launcher/src/Mkwmp.App/Themes` and
`Controls`, commit 77bbef6), released under MIT in this repo by its author; each file's header names what it came from.

| File | What it is |
|---|---|
| `kit.h` | The public interface: `kit::Ui` (frame, focus, layers and groups, painting, scroll viewer, widgets, modal stack, keyboard, toasts) and the specs and replies of its widgets |
| `kit_ui.cpp` | The core: frame begin / end, input (buttons with repeat, pointer tap-on-release and drag, sticks), stops, layers, groups, spatial navigation, painting in stage units, focus ring, scroll viewer with its spring |
| `kit_widgets.cpp` | Button, rows (plain, value, toggle, choice, range, text, binding), section and page header, tile, dock, sidebar list, hint bar (a hint may carry a count or a dot, and one without a button answers `HintPressed` by its id), a drawer from the right (`BeginDrawer`: the dim, its layer, the sheet and its header with an icon, a title and a muted text at the right); a controller's picture and a button's glyph in stage units |
| `kit_layers.cpp` | What `EndFrame` draws over the page: the modal stack, the on-screen keyboard (for `Charset::Digits` the number pad: 1 to 9, then Backspace, 0 and OK, under the same title, field and hint bar; `KeyboardSpec.password` shows dots), the toasts (one that can be pressed names its button and answers through `TakeToastPress`: a click on its card, or Select) |
| `kit_theme.h`, `kit_theme.cpp` | `kit::Theme`: palettes (light, dark), contrast steps 0.6 / 1.0 / 1.5 / 2.0 with text held at 4.5:1, metrics, type scale, motion; `FitStage` (scale = height / 1080); tile gradients |
| `kit_text.h`, `kit_text.cpp` | Fonts (`BuildFonts`: Nunito in four weights baked per size, into an atlas of its own or the host's; `FontSpec.fallbacks` merges other fonts) and measure / wrap / trim |
| `kit_fonts_data.cpp` | Nunito embedded with `#embed` from `../fonts/` (SIL OFL 1.1, `../fonts/LICENSE-Nunito.txt`) |
| `kit_doc.h`, `kit_doc.cpp` | `kit::Doc`: Markdown-ish text (headings, paragraphs, list items with levels and numbers, bold, code, links) read into blocks, wrapped once for a width with its bold spans in their own weight, drawn a block at a time (a mod's document, the What's new page's release notes) |
| `kit_icons.h`, `kit_icons.cpp` | The icons: 24 x 24 path data, stroked with round caps or filled; `ParseIconPath` flattens such path data for other drawings |
| `kit_pads.h`, `kit_pads.cpp` | Controllers: `PadFamily` (generic, Xbox, Xbox 360, PS3, PS4, PS5, Switch Pro, Joy-Con left / right / pair, keyboard), its picture (`DrawPadPicture`: a line drawing or solid, with optional connected dot, player badge and battery) and the glyphs of its buttons (`DrawButtonGlyph`: `Glyph` names a button by its place, each family labels it its own way); `GlyphFor` gives the button of a role for a `FaceLayout` (the game's `pad_layout`), `PadFamilyFromSdlType` the family of an SDL3 gamepad type given as its number. Our own drawings: generic shapes, no maker's logo |
| `kit_anim.h` | Easings, a timed tween and the scroll spring; the clock is the host's (`Input.now_ms`) |
| `kit_input.h` | `kit::Input`: buttons by role, sticks, one pointer (mouse or touch), typed keys |
| `kit_toast.h` | The toast stack's timing (in 240 ms, out 220 ms), no drawing; a toast's picture or person in its disc's place, and whether it can be pressed |
| `kit_gallery.h`, `kit_gallery.cpp` | `kit_gallery_draw`: every widget in a few states, a page at a time (`keypad`: the number pad; `pads`: every controller's picture; `glyphs`: every family's buttons); the golden-image test and a test window draw it |

The hint bar and a binding's controller cell draw the glyphs of the controller in use: the host calls
`Ui::SetPadFamily(family, layout)` from the device used last, as `MKW_BUTTON_ICONS` = auto and `MKW_PAD_LAYOUT` decide
(`PadFamily::Keyboard` for key caps whatever is held; after a key or the mouse the kit shows key caps by itself). The
default is `Generic` with the bottom button accepting: Xbox letters.

Tests: `tests/ui/kit/` (logic checks and the gallery against golden images, no window or GPU).

Not here yet (later phases): layout containers, page stack and transitions, a text field with caret / IME / clipboard,
CJK and Arabic fallback fonts (the hook is `FontSpec.fallbacks`), images and thumbnails beyond a tile's picture,
virtualised lists, drop-downs, tooltips, flick scrolling.
