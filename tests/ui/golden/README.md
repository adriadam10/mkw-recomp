# tests/ui/golden

Golden images of the UI tests, made by the tests themselves with `UPDATE_GOLDEN=1` and checked by eye before they are
committed. No game picture is ever stored here.

| File | Drawn by |
|---|---|
| `raster_shapes.png`, `raster_text.png`, `raster_clip.png`, `raster_fill_rule.png` | `../raster/t_ui_raster.cpp` |
| `kit_*.png` | `../kit/t_ui_kit.cpp`: a page of the UI kit's gallery each (`runtime/ui/kit/kit_gallery.cpp`) at 960 x 540; `_dark` in the dark theme, `_higher` at the highest contrast |