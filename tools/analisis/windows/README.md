# tools/analisis/windows

Reports of a Windows run's sampled profile.

| Command | Answers |
|---|---|
| `prof_win.py` | Report of a Windows profile (`MKW_PROFILE=<path>`, `runtime/core/diag/prof_win.c`): per thread, per module (driver, ntdll…) and per function of `mkw.exe` and `mkwgame.dll` with `llvm-symbolizer` from `build/win`, and the functions of each thread; with `MKW_PROFILE_CPU=1` in ms of processor a frame, and with `--jobs` those of each job of the game's engine (`MKW_GAME_JOBS`) | `uv run tools/analisis/windows/prof_win.py PROFILE [--top 40] [--jobs FILE.out]` |
| `prof_chain.py` | Full chains of a slow-frame dump by thread, and with `--in FUNCTION` only the threads inside it: who holds a lock and what its holder waits for | `uv run tools/analisis/windows/prof_chain.py PROFILE.f1598 --in main+0x43cfc0` |
