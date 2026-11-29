# tests/ui

The native UI's headless tests: its drawings are rasterised on the CPU and compared with golden images, with no
window, GPU or back end.

| Folder | What it holds |
|---|---|
| [harness/](harness/README.md) | The CPU rasteriser of Dear ImGui draw data and the golden-image comparison the tests share |
| [raster/](raster/README.md) | The rasteriser's own test: shapes, text, clip rects and the fill rule |
| [kit/](kit/README.md) | The UI kit's test: its logic (focus, navigation, pointer, modals, keyboard, theme) and its gallery against golden images |
| [golden/](golden/README.md) | The golden PNGs the tests compare with |