# tools/pgo

Trained profiles: how often each function and branch ran in training races (clang's indexed format, LLVM 22, packed with
zstd). They hold the addresses of functions and counts, no game code.

| File | What it is |
|---|---|
| `mkw-100.profdata.zst` | MKW 1.0.0 (`main`, `subsdk0`, `sdk`) and the runtime: a two-player and a one-player race of 40 s, 27/12/2026 |
| `mkw-180.profdata.zst` | MKW 1.8.0 and the runtime: the same two races, 28/12/2026 |
| `mkw-190.profdata.zst` | MKW 1.9.0 and the runtime: the same two races, 01/01/2027 (with the frame rate patches of game logic over 60 Hz in the code) |

`tools/prepare/gamecode.py` compiles the game code of that version with it (`MKW_PGO`: `0` leaves it out, `1` takes it on
AArch64 too, where it has not been measured), and `build.py --pgo` the release's Linux and Windows runtimes. How to train
one again: `tools/build/pgo.py`. A function whose generated C or runtime source changed since only loses its counts.
