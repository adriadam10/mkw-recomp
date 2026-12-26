# runtime/shaders

The runtime's own shaders, by what they serve. Compiled into `gfx/vk/spv/*_spv.h`; a new or changed one is regenerated
with `uv run tools/shaders/embed_spv.py runtime/shaders/<folder>/<name>.comp` (a variant of its `#ifdef` blocks: `--define NAME --suffix S`).

| Folder | What it holds |
|---|---|
| [texture/](texture/README.md) | ASTC decoding and BC1/BC7 recompression on the GPU |
| [mesh/](mesh/README.md) | Task/mesh groups compacted as compute |
| [mem/](mem/README.md) | The VRAM mirror's write-back merged by bytes |
| [aa/](aa/README.md) | FXAA added to the game's anti-aliasing (`MKW_FXAA`) |
| [vrs/](vrs/README.md) | Variable rate shading: how coarsely each tile may be shaded (`MKW_VRS`) |
| [fsr/](fsr/README.md) | AMD FSR 1: scaling and sharpening |
| `ffx/` | AMD's FidelityFX headers that `fsr/` includes (MIT, `ffx/LICENSE.txt`) |
| [framegen/](framegen/README.md) | Frame generation |
| [temporal/](temporal/README.md) | The temporal upscalers' (DLSS, FSR 3.1) camera motion vectors and sharpening |
| [stereo/](stereo/README.md) | Stereoscopic 3D: the depth buffer counted by distance |
| [hdr/](hdr/README.md) | The F1 menu on an HDR10 display |
| [diag/](diag/README.md) | Diagnostics and probes |
