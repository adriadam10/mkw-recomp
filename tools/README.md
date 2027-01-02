# tools

Analysis and preparation tools. They run with `uv run` from the repo root; they read the game copy (`game/` by
default, or `MKW_GAME=<dir>`, with `exefs/` and `romfs/` inside) and write to `build/` (ignored by git).

| Folder | Contents |
|---|---|
| [analisis/](analisis/README.md) | Executable database (`bindb.py`) and short queries (`q.py`) |
| [build/](build/README.md) | Building the generated C with Ninja and assembling the player's folder |
| [cpu/](cpu/README.md) | Lifter coverage over the NSOs |
| [docs/](docs/README.md) | Docs checks at every commit and the README's generated progress bars |
| [ffx/](ffx/README.md) | Production StillTie game-field SPIR-V build and optional diagnostic FSR 3.1.6 provider |
| [git/](git/README.md) | Pre-commit hook that keeps generated code and game files out of the repo |
| [i18n/](i18n/README.md) | The menu's text catalogs: from `i18n/ui/*.po` to the C the runtime compiles |
| [github/](github/README.md) | Issue moderation: release and GPU labels, missing logs, known errors, replies that close |
| [gpu/](gpu/README.md) | NVN2 functions: which ones the game uses, their address in the driver and object sizes |
| [imagen/](imagen/README.md) | Flight recorder thumbnails, contact sheets and image comparison |
| [romfs/](romfs/README.md) | RomFS overlays: the game's internal resolutions |
| [sdl3-patches/](sdl3-patches/README.md) | RenHDrum's SDL3 HD Rumble patches for SDL 3.4.8 to 3.4.20 (`0001-hdrumble.patch`, `0002-hdrumble-idle-write.patch`), applied by `tools/build/windeps.py` |
| [prepare/](prepare/README.md) | Builds the game on the player's machine from their copy (started by the start screen) |
| [mod/](mod/README.md) | Mod import for the start screen's Mods page (started by it the same way) |
| [pgo/](pgo/README.md) | Trained profiles the release's runtime and the player's setup compile with |
| [plugin/](plugin/README.md) | The native plugin API's test and its example plugin |
| [run/](run/README.md) | Game runs (live with a control channel, to the race, under perf) and diagnostics: stacks, memory |
| [runner/](runner/README.md) | The run layer behind `run/`'s scripts, in Python with tests: `NAME.json`, per-frame rows, the A/B verdict with its interval |
| [tests/](tests/README.md) | The rules of `tests/` (a mirror of the source tree), the tests of a change, and the `No-test` check of a commit |
| [test/](test/README.md) | Runtime tests without the game: frame captures replayed serially and in chunks |
| [shaders/](shaders/README.md) | Extraction of the GPU programs, SM86 opcode census and translation to SPIR-V |
