# Performance

How fast the game runs on real machines, each run with the version it ran: the code changes every week, so an old
run says what that build did, not what today's does. MKW asks for 60 fps in races (16.7 ms per frame); on the
console, when a frame takes longer, the game itself drops to 30 fps (33.3 ms), and Settings > Screen > Frame rate on
Automatic does the same here since 0.1.5. A frame time over 33.3 ms means slow motion even at 30: the game counts
each frame as 1/30 s.

Every run is one row of [performance.tsv](performance.tsv) (GitHub shows it as a table with a search box). A
player's row is made from the `mkw.log` attached to the report by `tools/docs/perf_runs.py add N`, not from the
times written in the report (they were often better than the log):

- **race speed**: game seconds per real second inside races, from the log's 5-second `game: speed` lines. 1.00x is
  the console's pace; below 0.98x the race runs in slow motion.
- **fps mean, 1% low, frames over 25 ms**: the log's `frametime: exit` line, written when the game closes normally
  (the last part of the session).
- **lines / lines_3d**: the internal resolution of the screen and of the 3D (with DLSS or FSR the 3D is lower).

Older rows (before 0.1.17) were copied from the reports by hand: their figures are in the `note` column too.

To add your machine, open a [performance report](https://github.com/adriadam10/mkw-recomp/issues/new?template=performance.yml)
with `logs/mkw.log` attached; its row is added with a link to it.

## By GPU

Medians of the runs of each GPU, all versions together (the TSV has each run with its version).

<!-- [[[cog import perf_runs; perf_runs.emit(cog) ]]] -->
| GPU | Runs | Versions | Race speed (median) | FPS mean (median) | 1% low (median) | Internal resolution |
|---|---|---|---|---|---|---|
| RTX 5070 | 6 | 0.1.18 to 0.1.23 | 0.99x | 50 | 27 | 1440p |
| GTX 1650 SUPER | 5 | 0.1.7 to 0.1.23 | 0.94x | 28 | 35 | 720p, 1080p |
| RTX 3050 Laptop | 3 | 0.1.7 to 0.1.18 |  | 34 | 30 | 720p, 1080p |
| RTX 3060 | 3 | 0.1.6 to 0.1.23 | 1.00x | 56 | 36 | 1080p |
| RTX 4070 SUPER | 3 | 0.1.6 to 0.1.25 | 1.00x | 54 | 21 | 1440p, 2160p |
| RX 9070 XT | 3 | 0.1.12 to source e693271 | 1.00x | 60 | 54 | 720p, 1440p |
| RTX 5060 Laptop | 2 | 0.1.20 to 0.1.21 | 0.98x | 55 | 35 | 1080p |
| RTX 5080 | 2 | 0.1.12 |  | 60 | 50 | 900p, 2160p |
| GTX 1050 Ti | 1 | pre-release |  | 22 |  | 1080p |
| GTX 1650 | 1 | 0.1.18 | 0.84x | 15 | 6 | 720p |
| RTX 2070 SUPER | 1 | 0.1.8 |  | 29 |  | 540p |
| RTX 3050 Ti Laptop | 1 | 0.1.13 |  | 46 | 36 | 1080p |
| RTX 3060 Laptop | 1 | 0.1.20 | 0.97x | 52 | 29 | 1080p |
| RTX 3080 | 1 | 0.1.23 | 0.99x |  |  | 1440p |
| RTX 3090 | 1 | source 3a028ed |  | 58 |  | 1080p |
| RTX 5060 | 1 | 0.1.12 | 0.86x | 57 | 43 | 0p |
| RTX 5070 Laptop | 1 | 0.1.18 | 0.98x | 54 | 34 | 1080p |
| RX 5500 XT | 1 | 0.1.8 |  | 18 |  | 1080p |
| RX 6600 XT | 1 | source 67e85335 | 0.81x | 48 | 40 | 1080p |
| RX 6700 XT | 1 | source 0081969 |  | 59 |  | 1440p |
| RX 6800M | 1 | 0.1.10 |  | 57 | 29 | 1080p |
| RX 7900 XTX | 1 | 0.1.8 |  | 60 |  | 2160p |
| Radeon 660M | 1 | pre-release |  | 30 |  | 720p |
| Steam Deck | 1 | 0.1.16 | 0.99x | 29 | 20 | 720p |
<!-- [[[end]]] -->

## RecompLauncher reviews

Players who launch the game from [RecompLauncher](https://recomplauncher.com) can review it after playing ("How did it
run?"), often with their `mkw.log`. Only aggregates are published here (the logs stay with the maintainers): per
release and per GPU, the reviews and the share that reported a problem, and over the game logs with figures the same
figures as above. The speed is the race speed, or in logs older than 0.1.12 (which do not mark the race) that of the
whole session, menus included, which pulls it towards 1.00x. About 40 % of the attached logs are the setup's or cut
short and carry no figures. A GPU needs 3 game logs to be listed; `Radeon Graphics` is AMD's integrated graphics,
whatever the model. The data: [performance-recomplauncher.tsv](performance-recomplauncher.tsv).

### By release

<!-- [[[cog import perf_runs; perf_runs.emit_rl(cog, "version") ]]] -->
| Version | Reviews | With problems | Game logs | Speed (median) | Logs below 0.98x | FPS mean (median) | 1% low (median) |
|---|---|---|---|---|---|---|---|
| 0.1.7 | 29 | 66 % | 8 | 0.96x | 88 % | 54 | 16 |
| 0.1.8 | 32 | 66 % | 13 | 0.96x | 69 % | 54 | 22 |
| 0.1.9 | 46 | 46 % | 8 | 0.94x | 75 % | 28 | 17 |
| 0.1.10 | 31 | 39 % | 3 | 0.99x | 0 % | 60 | 43 |
| 0.1.11 | 133 | 23 % | 23 | 0.95x | 74 % | 51 | 30 |
| 0.1.12 | 84 | 20 % | 8 | 0.96x | 60 % | 40 | 29 |
| 0.1.13 | 130 | 18 % | 20 | 1.00x | 29 % | 59 | 35 |
| 0.1.14 | 29 | 24 % | 6 | 0.99x | 40 % | 58 | 38 |
| 0.1.15 | 78 | 13 % | 7 | 0.96x | 67 % | 48 | 31 |
| 0.1.16 | 92 | 20 % | 12 | 0.96x | 60 % | 49 | 21 |
| 0.1.17 | 93 | 19 % | 15 | 0.98x | 50 % | 56 | 28 |
| 0.1.18 | 322 | 22 % | 55 | 0.97x | 51 % | 52 | 30 |
| 0.1.19 | 92 | 20 % | 22 | 0.97x | 62 % | 48 | 30 |
| 0.1.20 | 135 | 15 % | 28 | 0.98x | 38 % | 56 | 30 |
| 0.1.21 | 115 | 17 % | 33 | 0.98x | 25 % | 57 | 40 |
| 0.1.22 | 67 | 18 % | 17 | 1.00x | 21 % | 59 | 39 |
| 0.1.23 | 397 | 11 % | 90 | 0.99x | 36 % | 58 | 30 |
<!-- [[[end]]] -->

### By GPU

<!-- [[[cog import perf_runs; perf_runs.emit_rl(cog, "gpu") ]]] -->
| GPU | Reviews | With problems | Game logs | Speed (median) | Logs below 0.98x | FPS mean (median) | 1% low (median) |
|---|---|---|---|---|---|---|---|
| RTX 3060 | 111 | 17 % | 22 | 0.98x | 33 % | 52 | 26 |
| RTX 5070 | 91 | 12 % | 13 | 0.99x | 25 % | 59 | 48 |
| RX 9070 XT | 81 | 28 % | 18 | 0.98x | 44 % | 58 | 47 |
| RTX 3070 | 65 | 20 % | 10 | 0.97x | 78 % | 52 | 37 |
| RTX 5070 Ti | 65 | 6 % | 8 | 1.00x | 14 % | 60 | 55 |
| RTX 5060 | 57 | 14 % | 7 | 0.97x | 50 % | 38 | 21 |
| RTX 4060 | 56 | 21 % | 10 | 0.97x | 50 % | 53 | 35 |
| RTX 5080 | 54 | 9 % | 7 | 0.99x | 0 % | 60 | 53 |
| RX 9060 XT | 52 | 17 % | 13 | 1.00x | 25 % | 60 | 42 |
| Radeon Graphics | 49 | 35 % | 9 | 0.88x | 83 % | 24 | 6 |
| RTX 5060 Ti | 48 | 21 % | 10 | 0.99x | 38 % | 60 | 51 |
| RTX 3060 Ti | 46 | 26 % | 13 | 0.96x | 60 % | 56 | 30 |
| RTX 3080 | 45 | 13 % | 7 | 0.96x | 67 % | 58 | 46 |
| RTX 4070 SUPER | 37 | 22 % | 8 | 0.96x | 80 % | 59 | 35 |
| RTX 4070 | 36 | 8 % | 9 | 0.99x | 12 % | 60 | 40 |
| RTX 4090 | 34 | 15 % | 6 | 1.00x | 20 % | 60 | 45 |
| RX 6600 | 34 | 32 % | 9 | 0.96x | 67 % | 51 | 22 |
| RTX 4060 Ti | 33 | 15 % | 7 | 0.97x | 57 % | 57 | 26 |
| RTX 5090 | 30 | 10 % | 5 | 1.00x | 0 % | 60 | 56 |
| RX 7600 | 28 | 18 % | 9 | 0.98x | 44 % | 52 | 29 |
| RTX 2060 | 27 | 33 % | 4 | 0.93x | 75 % | 44 | 24 |
| RTX 3050 Laptop | 26 | 35 % | 8 | 0.97x | 62 % | 46 | 23 |
| RTX 3070 Ti | 26 | 23 % | 7 | 0.99x | 29 % | 58 | 43 |
| RTX 4070 Ti | 25 | 8 % | 3 | 1.00x | 0 % | 60 | 41 |
| RTX 4070 Ti SUPER | 25 | 0 % | 7 | 1.00x | 0 % | 59 | 37 |
| RX 7800 XT | 24 | 4 % | 4 | 0.99x | 25 % | 60 | 49 |
| GTX 1660 SUPER | 21 | 33 % | 4 | 0.95x | 100 % | 47 | 24 |
| RTX 2060 SUPER | 19 | 5 % | 5 | 0.99x | 25 % | 54 | 29 |
| RTX 3080 Ti | 19 | 11 % | 5 | 1.00x | 25 % | 60 | 54 |
| RX 6700 XT | 19 | 21 % | 5 | 0.97x | 60 % | 40 | 27 |
| RTX 3050 | 17 | 18 % | 3 | 0.96x | 50 % | 30 | 22 |
| RTX 4070 Laptop | 16 | 19 % | 4 | 0.99x | 33 % | 54 | 30 |
| GTX 1650 | 15 | 53 % | 5 | 0.95x | 80 % | 24 | 12 |
| RX 7900 XTX | 15 | 13 % | 3 | 0.98x | 33 % | 55 | 30 |
| RX 7900 XT | 14 | 0 % | 3 | 1.00x | 0 % | 60 | 56 |
| RTX 3060 Laptop | 13 | 38 % | 6 | 0.95x | 100 % | 41 | 18 |
| RX 580 2048SP | 12 | 58 % | 7 | 0.97x | 50 % | 31 | 23 |
| RTX 5070 Ti Laptop | 10 | 0 % | 3 | 0.99x | 0 % | 60 | 42 |
| RX 6750 XT | 10 | 30 % | 3 | 0.89x | 50 % | 38 | 19 |
| GTX 1660 | 8 | 50 % | 3 | 0.84x | 100 % | 28 | 9 |
| RX 5700 XT | 7 | 29 % | 3 | 0.98x | 50 % | 27 | 16 |
| RX 6600 XT | 7 | 14 % | 3 | 0.97x | 100 % | 55 | 30 |
| RTX 2080 SUPER | 6 | 67 % | 4 | 0.95x | 75 % | 45 | 26 |
| RTX 5050 | 6 | 17 % | 3 | 0.97x | 67 % | 59 | 31 |
| RTX 5060 Laptop | 6 | 67 % | 3 | 0.97x | 67 % | 50 | 18 |
| RX 6800 | 6 | 33 % | 3 | 0.92x | 100 % | 60 | 48 |
| Steam Deck | 3 | 100 % | 3 | 0.74x | 100 % | 29 | 15 |
<!-- [[[end]]] -->
