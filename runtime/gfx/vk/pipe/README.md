# runtime/gfx/vk/pipe

Pipelines: creation and cache, pipeline library, key file and prewarm, SPIR-V rewrites and specialized variants.

| File | What it is |
|---|---|
| `vk_pipeline.c`, `vk_pipe_internal.h` | Graphics and compute pipelines, descriptor layouts and their caches; the header, the state and types it shares with `vk_pipe_gpl.c` and `vk_pipe_keys.c` |
| `vk_pipe_layout.c` | Descriptor layouts: bindings of each stage, set layouts with their write templates, layouts shared by binding list and vertex outputs the fragment shader asks for |
| `vk_pipe_gpl.c` | Graphics pipeline library (`vk_caps.gpl`): the four libraries per stage, with their cache, and the fast link of a draw's pipeline |
| `vk_pipe_cache.c` | The pipeline cache files: `pipeline-cache.bin` (loaded, rewritten only if creations routed to it miss), `pipeline-cache-new.bin` (what later runs built, the only one normal autosaves write) and `pipeline-cache.idx` (which file holds each pipeline and library, by ids stable across runs); saves check content hashes when misses occur at unchanged size, a cache file most creations miss (the driver no longer reads its entries, nor replaces them) is given up and rebuilt from an empty cache (the old files stay until the new one has 2,048 entries), three times in a row at most until a run has read the new one, and the new file is merged into the cache in the background once it passes a tenth of it |
| `vk_pipe_keys.c` | Pipeline key file (`pipeline-keys.bin`), background build threads and prewarm at boot |
| `vk_pipe_pairs.c` | Prewarm of the shader libraries of every program pair of the game copy (`pipeline-pairs.bin`, written at setup by `tools/shaders/pipeline_pairs.py`); afterwards the SPIR-V only the prewarms read (its and the key records') is released (`pairs_release`); it stops, leaving the rest to the draws, when free RAM runs low (#733) |
| `vk_pipe_stuck.c` | The compute programs a prewarm found stuck in this GPU's driver at its stall (`pipeline-pairs.stuck`, under the device and driver key): later prewarms on that driver do not queue them, so AMD's Windows driver stops costing every start the 20 s cut |
| `vk_spirv_patch.c`, `vk_spirv_patch.h` | Rewrites of the translated SPIR-V before the module is created: bindings and set for the pipeline library, dual-source blending, missing outputs, fixes for every module |
| `vk_spirv_alpha.c` | NVN's alpha test as a rewrite of the fragment shader (declared in `vk_spirv_patch.h`) |
| `vk_spirv_depth.c` | NVN's -1..1 depth as a rewrite of the vertex or mesh shader, where the device has no `VK_EXT_depth_clip_control` (declared in `vk_spirv_patch.h`) |
| `vk_spirv_exact.c` | A position's math with one result in every program, for Intel's drivers: the depth pass and the EQUAL colour pass must agree to the last bit (declared in `vk_spirv_patch.h`) |
| `vk_spirv_gather.c` | A gather's coordinate rounded to 1/256 of a texel, for Intel's drivers: without it the ambient occlusion reads the neighbour's depth on whole rows and columns, dark lines in the shade (declared in `vk_spirv_patch.h`) |
| `vk_spec.c` | MKW's own: shader variants with the stable words of the constant bank fixed (`MKW_SPEC`, off); `MKW_CB_CENSUS` census |

On Windows with AMD's proprietary driver and a Polaris card (`vk_amd_polaris`, tested on RX 570), alpha-to-coverage
is part of the pipeline key instead of dynamic state. Dynamic coverage produced stippled UI even with coverage
disabled; static coverage preserves the requested on/off state and restores the character-select cards and fades.
`MKW_VK_DYN_A2C=0` selects static coverage, `1` selects dynamic coverage for driver comparisons. Other devices keep
the dynamic path when supported.

The feedback-loop flag of a draw that samples its own attachment is dynamic state too where the driver has
`VK_EXT_attachment_feedback_loop_dynamic_state`: in the pipeline it kept those draws from the prewarm's libraries, and a
new install left them out until each pipeline was compiled. `MKW_VK_DYN_FEEDBACK=0` puts it back in the pipeline.

On AMD's own driver (`vk_dyn_vertex_unstored`) the vertex input is part of the pipeline instead of dynamic state: that
driver stores no pipeline with `VK_DYNAMIC_STATE_VERTEX_INPUT_EXT`, in the cache file nor in its own, and every start on
Windows built thousands of them again. `MKW_VK_DYN_VERTEX=0/1` forces either on any device.
