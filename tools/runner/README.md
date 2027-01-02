# tools/runner

The game-run layer in Python (stdlib only), tested in [tests/tools/runner](../../tests/tools/runner/) against a fake `mkw`.
The scripts of [tools/run](../run/README.md) (`race.sh`, `run_perf.sh`, `live.sh`, `ctl.sh`, `at.sh`, `watch.sh`)
are one-line wrappers of `run.py`.

| File | What it does | Usage |
|---|---|---|
| `run.py` | `race` (up to the race, `RACE_SECS` of it; `RACE_TT=1`, `RACE_GP=1`, `--kind plain`), `live`, `ctl`, `at`, `watch`, `summary`. Every run writes `build/run/NAME.frames.tsv` (one row per present) and `NAME.json`: binary (path, commit, uncommitted `runtime/` files), `MKW_*`, the reason, how it ended (`exit`, `window_closed`, `fatal`, `crashed`, `killed_timeout`, `killed_oom`, `stopped`, `refused`, `running`), phases, frame times and the A/B verdict. With `MKW_AB` and `MKW_AB_TARGET=MS` it sends `ctl exit` once the 95 % half-width of `MKW_AB_METRIC` (`interval` by default, or `replay`, a wait) is at most that | `tools/runner/run.py race NAME`; `run.py summary NAME [--json]`; see its header |
| `abstat.py` | The A/B verdict with its 95 % interval from `NAME.frames.tsv` of runs with `MKW_AB` (`runtime/core/diag/frames.c`): one sample per block of world clock (its 20 % trimmed mean, so a stutter does not move it), its first frames left out, B - A over adjacent pairs for a single schedule or complete cycles for [several switches](#measuring-several-switches); several files (a run and its `MKW_AB_INVERT` twin) pool their pairs; `--target MS` says how many pairs that half-width needs; `--metric` picks the column judged and the text output gives every column's verdict (only the chosen one decides: six columns at 95 % give a chance hit). Replaces `tools/run/ab.py`'s reading, which gave no error (of 85 A/B runs to 25/11/2026, 18 past two standard errors) | `uv run tools/runner/abstat.py build/run/NAME.frames.tsv [...] [--target 1] [--metric replay] [--switch ab2]` |
| `abcut.py` | The A/B's stop: once `expect=LO..HI` of `MKW_RUN_WHY` is decided or `MKW_AB_TARGET` reached (at least `MKW_AB_MIN_PAIRS` pairs), `exit` to the game's `MKW_CTL` (a named pipe on Windows, a FIFO elsewhere); run.py's stop uses its decision, and it runs beside a game on any host (a Windows run started from Linux, with `--once`) | `uv run tools/runner/abcut.py NAME.frames.tsv --ctl mkw-ctl [--why ...] [--target MS]`; `--once` |
| `expect.py` | A run's expected result (`expect=LO..HI` in `MKW_RUN_WHY`, B - A in ms): an A/B without one, or whose expectation is under twice its `MKW_AB_TARGET`, is refused; the run stops once an always-valid 95 % interval (normal-mixture confidence sequence) puts B - A inside the range (hit) or wholly outside it (miss); `NAME.json` keeps the judge and the ledger gives the hit rate | `python3 tools/runner/expect.py [build/run]`; module |
| `paths.py` | Where a run's files live (`build/run/NAME.{log,ctl,frames.tsv,json,stopped}`; `MKW_RUN_DIR` moves the folder) | module |
| `logread.py` | Facts from a log (phases, last frame, race start, end line, FATAL, window closed) and the fixed list of how a run ended | module |
| `ctl.py` | The control FIFO: a command and its answer, screenshots, dumps, the run's processes and `stop` | module |
| `at.py` | Commands when the game enters a phase (`AIGlobalSeq*` nodes), with frame offsets | module |
| `watch.py` | A Monitor's follower: FATAL, guard stops, STALLED (stacks saved), BLACK, and the run's end with its summary; `--stuck SCREEN SECS` also STUCK, a screen the game does not leave while its frames go on (each thread's CPU and stacks saved) | module |
| `memory.py` | The run's memory and swap peaks from systemd's journal into `NAME.json`, and a warning when one reached its job's limit: its long frames may be waits for memory | module |
| `report.py` | `NAME.json`: binary, `MKW_*`, outcome, frame times before and in the race, A/B verdict | module |
| `doomed.py` | A run that can no longer answer its question: refused before it starts (no menus' node table), or stopped within seconds of the log line that settles it (no node table, no screen in 60 s, frame generation without memory), with `run: USELESS: ...`, exit code 1 and `useless` in `NAME.json` | module |
| `sites.py` | Who calls the function of each code patch that `origin/main` does not have, counted in any run of its tree without being asked (`MKW_FN_CENSUS`; not in an A/B, nor with `MKW_RUN_SITES=0`), and said at the run's end: how often and from where, or NEVER CALLED | module |
| `need.py` | The out-of-game gate, under Claude Code: a run needs `MKW_RUN_NEED="KIND: reason"` (`cpu`, `kernel`, `load`, `screen`, `perf`, `capture`, `confirm`); runtime sources edited since the last run that are all back end (`runtime/gfx`, `runtime/shaders`) refuse it for `tools/test/replay.sh` unless it is `confirm` with a newer replay log or `capture`; the tests citing a changed file by path run first and a failure refuses it; a `perf` run that alternates a switch of `CARRIED` inside the race is refused (its effect stays after its block: whole races with `tools/run/pairs.py`). Used by `launch.py`, `tools/run/windows.py` and `tools/run/why.sh` | `python3 tools/runner/need.py check [NAME]`; module |
| `launch.py` | The run itself (refused while the process named in `build/run/hold`, "PID reason", lives; `MKW_RUN_ANYWAY=1` starts it all the same): defaults of race, time trial, Grand Prix and live runs (frame generation off; an A/B at a fixed 60 fps), the settings the run takes unseen from the `mkw.ini` beside the binary (said at the start and kept in `NAME.json` as `ini`), the host checks, the command, the A/B stop | module |

## Measuring several switches

Set `MKW_AB` to the block length in seconds. For switches that use the runtime's A/B knob, set one to `ab`, a second
to `ab2` and a third to `ab3`. Their eight-block patterns are `01100110`, `00111100` and `01101001`. Each combination
occurs once. `MKW_AB_INVERT=1` flips all three. Two switches given the same schedule measure their combined effect.

`uv run tools/runner/abstat.py build/run/NAME.frames.tsv --switch ab2 --metric gpu` selects the second switch and the
GPU busy time from `MKW_TRACE=perf`. Without `--switch` the text report shows each recorded schedule. JSON defaults to
the first requested schedule in the trace, or `ab` for traces without request metadata. Pooled runs must use the same
schedules. Only columns present in every file count.

The runtime records `ab_requested` when the trace opens. Each row carries the same mask, with bits 1, 2 and 4 for
`ab` (also `ba`), `ab2` and `ab3`. An invalid schedule for `MKW_REPORT_AT_SUBMIT` gives −1. Environment overrides
take precedence over `mkw.ini`. This lets the analyzer see a schedule even when the launcher has no setting for it.
The report and early stop wait until every requested alternate has been used.

For alternate schedules the analyzer drops the first `--settle` frames of each block and skips incomplete cycles.
One pair compares the four B block means with the four A block means. Allow at least three eight-block cycles for
a 95 % interval. The runner's `MKW_AB_MIN_PAIRS` counts these cycles too. `MKW_AB_SWITCH` selects the schedule for
the expectation and early stop, defaulting to the first requested in the order `ab`, `ab2`, `ab3`. The selected result
stays in `NAME.json` under `ab.by_metric`, with all schedules under `ab.by_switch`.

Use a fixed `MKW_REPORT_AT_SUBMIT` value of `0`, `1` or `2` for a run. The submit and its completion can land in
different blocks and must agree on who writes the timestamp. Earlier builds treated `ab` as the artificial spacing
mode `2` throughout the run. Those traces cannot measure a change in this setting.
