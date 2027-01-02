# tests/_lib/ui

Golden-image test harness for Dear ImGui drawings, with no window, GPU or back end: a draw function runs in a headless context, its `ImDrawData` is rasterised on the CPU into an RGBA8 image and compared with a PNG in the `golden/` folder beside each test. Test-only code; nothing here is linked into `mkw`.

| File | What it is |
|---|---|
| `raster.h`, `raster.cpp` | `uitest::raster_draw_data`: triangles with per-vertex colour, bilinear samples of the font atlas, per-command clip rects (as the Vulkan back end sets its scissor), top-left fill rule and the back ends' "source alpha, one minus source alpha" blend, rounded to 8 bits per draw. Single thread, plain float math (build with `-ffp-contract=off`), no SIMD: the same bytes on every compiler. `uitest::render_frame` makes a context with no back end, builds the default font atlas, runs the draw function for two frames (the first lets windows size themselves) and returns the second one's image |
| `golden.h`, `golden.cpp` | `uitest::golden_check(golden_dir, out_dir, name, image, options)`: PNG writer (stored deflate, no library) and reader (`runtime/third_party/stb/stb_image.h`), a per-channel tolerance (default 2) and a ratio of differing pixels (default 0.004: the C library's sinf/cosf moves a few anti-aliased edge pixels between compilers). On failure it writes `<name>.actual.png` and `<name>.diff.png` (differing pixels in red) to `out_dir`. With `UPDATE_GOLDEN=1` in the environment it rewrites the golden and passes |
| `page_bench.h` | `PageBench`: a core page on a headless context driven frame by frame through the kit's input (presses, keys, focus, settling frames), shared by the pages' tests |
| `uibuild.py` | Builds a UI test's program: one object per source, compiled in parallel and kept in `build/test-cache/ui` while the compiler, its flags and every file its `-MMD` list names are the same bytes (warnings kept with the object); `base()` for ImGui, the harness and the kit shared by every test, `run_golden()` for the comparison every test makes, `menu_text_stub()` for the menu texts from `mkw.pot`, `no_sdl()` for the `#error` that stands in SDL's place on their include path (what these tests build needs no SDL, and a PC that has it fails as CI does) |
| `ui_sources.py` | `tree(top)` and `src(top, name)`: the include folders of `runtime/ui/kit`, `pages` and `shell` (split into subfolders) and a source found by its name in them, for the tests' Python that builds them |

The rasteriser's own test is `test_raster.cpp`, run by `test_raster.py`, against the images of `golden/` (compiler from `$CXX`, else `clang++`, `g++`, `zig c++`). Regenerate goldens with `UPDATE_GOLDEN=1 uv run pytest tests/_lib/ui/test_raster.py` and look at the PNGs before committing them.

