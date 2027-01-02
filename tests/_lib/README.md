# tests/_lib

Helpers the tests share. `pyproject.toml` puts this folder and `ui/` on pytest's path, so a test imports them by name
(`import srccut`) from any folder of the mirror.

| File | What it is |
|---|---|
| `srccut.py` | Cut a function or section of `runtime/` out of its real source and build it alone with a harness and stubs: the C test that answers a runtime question in seconds instead of a game run. `output(exe, ...)` is what it prints, once it exits with 0. Also `compiler()` and `clang()`, which skip the test without one, and `clean_env()`, the environment without `MKW_*` |
| `audiofake.py` | The audio output (`runtime/audio/audio_output.c`) built whole against a fake SDL device, with the clock, the device's requests and its reopening thread run by the test |
| `winenv.py` | The environment of a Windows program run under Wine: the shared prefix in `build/test-cache/wine`, created when missing |
| `test_srccut.py` | `srccut.py`'s own test: braces inside strings, characters and comments do not end a cut, and a program that fails shows all it said |
| `tracked_guard.py` | The pytest plugin every run loads (`-p tracked_guard` in `pyproject.toml`): the run names any tracked file that changed during it, and fails in the CI (09/12/2026: a fixture emptied `docs/project/performance.tsv`); on a PC it may be somebody's edit |
| `test_tracked_guard.py` | `tracked_guard.py`'s own test, in a throwaway git repository: a write to a tracked file is named, and fails the run in the CI; one under `tmp_path` passes |
| `buildcache.py` | What the tests compile, kept in `build/test-cache` between runs: `srccut.build`, `ui/uibuild.py` and a test's own command (`buildcache.build([cc, ..., "main.c"], exe)`) take an equal build instead of compiling it, and as a pytest plugin it deletes what no run used for a week |
| `test_buildcache.py` | `buildcache.py`'s own test: a changed header, flag, cut or harness compiles again, also in a command of several sources, and a file the test wrote on its own is never taken from the cache |
| `ci_summary.py` | The pytest plugin every run loads (`-p ci_summary` in `pyproject.toml`): in the CI, the failed tests and the end of each one's error go to the job's summary page, with the command that runs them on a PC |
| `test_ci_summary.py` | `ci_summary.py`'s own test: a failed test is named with its error, also from pytest-xdist's workers; nothing is written when all pass or on a PC |
| `toolmod.py` | `load(path)`: a tool loaded by its path as a test's subject, under a name of its own; `SerialPool`, in place of a tool's process pool |
| `spirvkit.py` | A rewrite of `runtime/gfx/vk/pipe/vk_spirv_*.c` built whole and run on GLSL, with the disassembly before and after |
| `arm64.py` | ARM64 words by hand (`ldr_x`, `mov`, `bl`...), for the model modules of the analysis tools' tests |
| `modkit.py` | `run_import`: a mod's folder through the real `tools/mod/import.py` |
| `probe_build.py` | A compile command with a hang guard (the Windows probe builds could hang in the linker) |
| `nupkit.py` | `layered_nup`: a `.nup` of several titles written as `runtime/sdk/fs/nup.c` reads it |
| `synthgame.py` | A game of our own, a small AArch64 program written by hand, as a dump `prepare.py` accepts: the whole setup runs on it without the real one (`test_prepare_synthetic.py`) |
| `sass_insn.py` | `ins("IABS", Rd=1, Rb=2)`: SM86 instructions built by hand with the decoder's fields, for the translator's tests (no SASS assembler in the repo) |
| `fake_mkw.py` | A fake `mkw` that writes a scripted run log and `frames.tsv`, for the run layer's tests (`tests/tools/runner`) |
| `runenv.py` | The `runenv` fixture of the run layer's tests: a run folder of its own, a job runner that just runs the command and `fake_mkw.py` as the binary |
| [ui/](ui/README.md) | The native UI's golden-image harness: a CPU rasteriser of ImGui draw data and the PNG comparison |
