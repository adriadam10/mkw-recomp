# tools/shaders

| Script | What it does | Usage |
|---|---|---|
| `extract.py` | Extracts every distinct stage of the `.bfsha` (BNSH) and `.sharcb` (agl) files of `romfs/Shader` to `build/shaders/<sha1>.{ctl,code}` with `index.csv` (stage, size, origin). Size from `control+0x44`; cuts at the first null word or at the next program's SPH. It also looks for BNSH in the rest of the romfs (effects, layouts), agl packages inside `.sarc` (`Lib/agl/agl_resource...sarc`) and the decompressed image of the NSOs (two BNSH in `main`): 11 492 stages; `--shader-dir` only looks at `romfs/Shader` (4 196). `pairs.csv`: every vertex and fragment stage one program can draw together (an agl program: every vertex variation with every fragment one), 15 200 in 1.0.0 | `uv run tools/shaders/extract.py [--shader-dir] [--everything]` (~10 s: only `Effect`, `Layout` and `Lib` outside `Shader`, where 1.0.0 keeps every stage; `--everything` reads all 21.7 GiB, ~46 s warm) |
| `embed_spv.py` | Compiles one of the runtime's own shaders (`runtime/shaders/X.comp`) with `glslc` and writes it as an array in `runtime/gfx/vk/X_spv.h`; a variant of its `#ifdef` blocks with `--define NAME --suffix S` (`X<S>_spv.h`) | `uv run tools/shaders/embed_spv.py runtime/shaders/texture/bc7_encode.comp [--define IMAGE_OUT --suffix _img]` |
| `decode_check.py` | Compares the `sm86/decode` decoder with `nvdisasm` on every instruction of every program | `uv run tools/shaders/decode_check.py` (~25 s; needs `census.py` and `sm86/spec/spec.py` done) |
| `mma_check.py` | Off-GPU test of the translator's matrix functions (`LDSM`, `HMMA`, `MOVM`) thread by thread, against `A·B` and the transpose | `uv run tools/shaders/mma_check.py` (seconds) |
| `alu_diff.py` | Differential test of the translator's arithmetic: every form of the 46 arithmetic opcodes the game's programs use (1,783, 4.8 million uses), its GLSL run as C++ on edge and random inputs against a model written from Mesa NAK and the PTX ISA over `nvdisasm`'s text. Found ULOP3 writing the wrong predicate (the sky's options always off, 26/12/2026) | `uv run tools/shaders/alu_diff.py [--op REGEX]` (~40 s; needs `extract.py`, `census.py` and a C++ compiler) |
| `operand_check.py` | The same for operands: registers, predicates, constant banks (offset modulo 64 KiB) and `-`/`\|x\|` signs of the decoded fields against `nvdisasm`'s text | `uv run tools/shaders/operand_check.py` (~75 s; needs `census.py`) |
| `shaderc_lib.py` | GLSL → SPIR-V inside the calling process through libshaderc (ctypes): the one beside the package's `glslc` (`lib/libshaderc.so.1`, `shaderc.dll`) or the system's `libshaderc_shared`. `translate.py` uses it when found: 240 programs in 11.7 s against 40.3 s with one `glslc` each, the same SPIR-V (11/11/2026) | imported by `translate.py` |
| `translate.py` | Translates every program to SPIR-V ahead of time (`sm86/translate` → libshaderc in the worker, `shaderc_lib.py`, else `glslc --target-env=vulkan1.3` → `spirv-val`) and counts the failures per instruction: the translator's work list. `--dumped DIR` adds the programs a run did not find (`MKW_SPIRV_DUMP=DIR`): the ones the game generates at run time from templates in `main`. Writes `build/spirv/<key>.{glsl,spv,res.json}`, with key = sha256 of the control section (0xd8 bytes) and the trimmed code: the name the runtime looks up (`nvn2_program_key` in `runtime/gfx/nvn/procs/nvn2.c`) | `uv run tools/shaders/translate.py [--stage ps] [--full]`: only compiles with `glslc` the programs whose GLSL changed since the previous pass (`<key>.result` keeps the verdict; `<key>.done`, with a hash of the translator, skips unchanged programs entirely); `--sample N` checks a change that touches them all on N spread programs; `--glslc`, `--spec`, `--no-validate` and `--progress`, for the player's setup; `--base DIR` links each program's outputs from an earlier pass's folder (an update beside the played `spirv/`) |
| `renodx.py` | HDR tone mapping after RenoDX (`MKW_HDR_TONEMAP=psychov`): finds the game's final tone curve programs (the HDR expansion varies with the display settings), optimizes them with `spirv-opt` (the setup's SPIR-V is O0) and decompiles them with `spirv-cross`, adds RenoDX to their HDR mode (the LUT grade stays in place), compiles with `glslangValidator`, checks with `spirv-val`, into `<spirv>-renodx/<key>.spv`, beside `spirv/` so its `shaders.pack` stays current (`.none`: a variant it could not edit, logged by the runtime). The headroom is a specialization constant the runtime sets at load (`gfx_rdx.c`) | run by the setup before warm, under its own key (`tools/prepare/shaderstep.py` `tonemap`), with the package's tools; by hand: `python -I tools/shaders/renodx.py --spirv "<game>/spirv" --tools <folder with spirv-cross, glslangValidator, spirv-val>` (seconds) |
| `track_audit.py` | Audit of the translator's per-register tracking (`ur_ssbo`, `ur_derived`, `reg_ssbo`, `fold`) over every program: uses of a value whose register was rewritten afterwards (stale) and uses that cross a branch, at risk if another instruction writes the register. After the fix of 08/11/2026, 0 stale | `uv run tools/shaders/track_audit.py [--examples N]` (~1 min) |
| `glsl_hash.py` | Fingerprint (sha256) of the GLSL and reflection `sm86/translate` gives for each program: a refactor of the translator must not change it | `uv run tools/shaders/glsl_hash.py before.tsv`, the change, again to `after.tsv` and `cmp` (~1 min) |
| `native_check.py` | The C translator (`sm86/native`) against the Python one: the same GLSL, compute form and reflection for every program; a change to either is not finished until none differs | `uv run tools/shaders/native_check.py` (~1.5 min; `--sample 600` in 12 s) |
| `flow_why.py` | One program's branch graph, whether `flow._structure` builds it and where `flow_sim` sees it run other instructions (seed, step, the instructions of each) | `uv run tools/shaders/flow_why.py SHA1 [--stage ps]` |
| `flow_check.py` | Runs `flow_sim` on every program with the unverified structured flow (`flow._structure`) and lists those that would execute other instructions (57 of 7 643 on 31/10/2026; `flow.structure` keeps them as a `switch`). Checked to catch a `flow.py` broken on purpose (11 of 12 programs) | `uv run tools/shaders/flow_check.py [--sample N] [--only SHA1...]` (~3 min) |
| `census.py` | Disassembles each stage with `nvdisasm -b SM86` (local reference, CUDA 12.8 in `scratchpad/nvidia/cuda`) and counts opcodes by instructions and by programs (06/11/2026: 11 561 programs, 5 552 888 instructions, 99 opcodes, none rejected: if `nvdisasm` rejects a program over an illegal word, it cuts it there and retries); leaves each one's `.sass` and `opcodes.csv` in `build/shader_census/` | `uv run tools/shaders/census.py` (~6 min) |
| `glsl_cpu.py` | Runs a translated loop-free FS on the CPU for one pixel, with the UBOs of a pass of an `MKW_DUMP_UBO` dump or of a draw of an `MKW_TRACE_UBO=<FS hash>` trace (compiled as C): the same output as the GPU points at the translator or the data, a different one at the runtime | `python3 tools/shaders/glsl_cpu.py KEY passes.txt|trace PASS|FRAME-N X Y` |
| `fs_bands.py` | Diagnostic FS: each texture sample of a translated FS in its own vertical band of the screen (the last one, the shader's colour); keeps the original in `<key>.spv.orig` | `uv run tools/shaders/fs_bands.py KEY [--restore]` |
| `spec_ceiling.py` | Ceiling of specialization without the GPU: fixes in the SPIR-V the bank words a run's census (`MKW_CB_CENSUS`) saw stable, freezes and optimizes with `spirv-opt`, and counts instructions and branches against the generic one | `uv run tools/shaders/spec_ceiling.py CENSUS.tsv [--keys KEY...] [--top N]` |
| `spec_stats.py` | RADV statistics (instructions, VGPRs) of each specialized pipeline next to its generic one, from the log of a run with `MKW_SPEC_STATS=1` | `uv run tools/shaders/spec_stats.py build/run/NAME.log [--stat Instructions]` |
| `pack.py` | A `spirv/` folder's `.spv`, `.res.json` and `.cs.spv` as one `shaders.pack` (index by key, then each file as a zstd frame: 238 MiB instead of 858), which the boot prewarm reads instead of the 23 000 loose files (`runtime/gfx/nvn/host/gfx_shader_pack.c`): with the file cache cold the Windows PC took 24 s for those and 0.7 s for one file (18/11/2026). The runtime uses it only while the folder was not written after it; the setup's warm step writes it again then (`tools/prepare/shaderstep.py` `ensure_pack`) | `python3 tools/shaders/pack.py [--dir build/spirv]` (seconds) |
| `pipeline_pairs.py` | `pairs.csv` as `pipeline-pairs.bin` (format 3: program keys, sha256 of control and code, and per record the alpha-test and compute flags), which the boot prewarm builds the shader libraries and every compute program's pipeline of (`runtime/gfx/vk/pipe/vk_pipe_pairs.c`); the setup's shaders step writes it into the player's folder, and its warm step writes it again when it has another format (`tools/prepare/shaderstep.py` `ensure_pairs`) | `python3 tools/shaders/pipeline_pairs.py [--shaders build/shaders] [--out build/pipeline-pairs.bin]` (seconds) |
| `pipeline_keys.py` | Census of a `pipeline-keys.bin`: distinct programs, pairs and states, how often a program pair keeps one value of each state field, and how many pairs are one program of the game's shader archives (needs `extract.py`) | `python3 tools/shaders/pipeline_keys.py [build/pipeline-keys.bin]` (seconds) |
| `spv_fnv.py` | Program key from the SPIR-V hashes a dump gives (`sh_<hash>.spv`), from an index that hashes each program once (`build/spirv.fnv.tsv`) | `uv run tools/shaders/spv_fnv.py HASH...` |
| `retry_shas.py` | Translates specific programs of the census again, or with `--reason` the failed ones with a given reason, and updates `build/spirv/failed.tsv` | see its header |
| `classify_missing.py` | Programs dumped by `MKW_SPIRV_DUMP`: whether they are in the census | `python3 tools/shaders/classify_missing.py DIR` |

`nvdisasm` is neither versioned nor distributed. `sm86/spec/spec.py` (the SM86 spec) fetches what it needs; `census.py` and the checks also want
`cuda_cudart` 12.8 from `developer.download.nvidia.com/compute/cuda/redist/`, unpacked in `scratchpad/nvidia/cuda/`.

## HDR curves

The game uses its own curve by default. Choose **RenoDX** under HDR tone mapper and restart to enable the
prepared shaders. The switch keeps its existing ini name and value, `hdr_tonemap = psychov`. Peak and paper
white changes also require a restart. The following settings in `[display]` change during play.

| Setting | Values | Effect |
|---|---|---|
| `hdr_curve` | `psychov` (default), `matched`, `neutwo` | Classic PsychoV35, PsychoV35 with the game's contrast near gray, or experimental Neutwo highlight extension |
| `hdr_saturation` | 0–150, default 100 | Scene color about linear P3 luminance, limited to keep added chroma in gamut |
| `hdr_highlights` | 50–150, default 100 | Shape the bright range while keeping reference white and peak fixed |
| `hdr_hud` | 25–100, default 100 | Brightness of recognized game overlays before blending, as a percentage of their original linear RGB. Leaves alpha and the F1 menu alone |
| `hdr_compare` | 0–100, default 0 | Percent of the viewport on the left with the game's curve. 50 splits it in half. 100 shows the original everywhere with the same nits. The diagnostic `MKW_RDX_SPLIT` sets a minimum width in pixels. |

The HUD control covers four programs seen on 1.9.0 (digits, icons, map and panels). The menu checks
`<spirv>-renodx/hud.ready`, written only when setup prepares at least one of them. Other overlays using
those programs on the same target also dim. Unknown programs keep the game's brightness. Without a known
upscale destination, only targets matching the presented size qualify. In a 1500/300 HDR10 race, the
coin digits reached about 468 nits at 100% and 291 at 63%. The percentage sets a relative gain. The resulting nits depend on the game and the display settings.

Matched computes the log slope of the native HDR expansion at scene input 0.18 using the draw's constants.
It retains native chromaticity in dark colors, blending into PsychoV35 as channels approach the shoulder.
Neutwo keeps the game's result through scene white when the display has extra headroom. It uses the exposed
scene to extend highlights with a single gain across RGB. Where the game already lost hue, the extension
can recover brightness variation alone. When the display peak is lower than the native peak it compresses
the top of the native curve. Both work in linear light before the game's HDR10 encoding.

For passes that filter several samples, each HDR sample uses its own exposed color before the
game applies scale and filtering. Bypassed samples retain their original contribution.

The peak setting targets the scene curve. Measure the final PQ image separately when evaluating an
upscaler. Temporal reconstruction can change small bright details after this shader runs.
