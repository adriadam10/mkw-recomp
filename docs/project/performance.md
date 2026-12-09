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
| RTX 3060 | 3 | 0.1.6 to 0.1.23 | 1.00x | 56 | 36 | 1080p |
| RX 9070 XT | 3 | 0.1.12 to source e693271 | 1.00x | 60 | 54 | 720p, 1440p |
| RTX 3050 Laptop | 2 | 0.1.7 to 0.1.8 |  | 36 |  | 720p |
| RTX 5080 | 2 | 0.1.12 |  | 60 | 50 | 900p, 2160p |
| GTX 1050 Ti | 1 | pre-release |  | 22 |  | 1080p |
| GTX 1650 SUPER | 1 | 0.1.7 |  | 24 |  | 1080p |
| RTX 2070 SUPER | 1 | 0.1.8 |  | 29 |  | 540p |
| RTX 3050 Ti Laptop | 1 | 0.1.13 |  | 46 | 36 | 1080p |
| RTX 3060 Laptop | 1 | 0.1.20 | 0.97x | 52 | 29 | 1080p |
| RTX 3090 | 1 | source 3a028ed |  | 58 |  | 1080p |
| RTX 4070 SUPER | 1 | 0.1.6 |  | 59 |  | 1440p |
| RX 5500 XT | 1 | 0.1.8 |  | 18 |  | 1080p |
| RX 6600 XT | 1 | source 67e85335 | 0.81x | 48 | 40 | 1080p |
| RX 6700 XT | 1 | source 0081969 |  | 59 |  | 1440p |
| RX 6800M | 1 | 0.1.10 |  | 57 | 29 | 1080p |
| RX 7900 XTX | 1 | 0.1.8 |  | 60 |  | 2160p |
| Radeon 660M | 1 | pre-release |  | 30 |  | 720p |
| Steam Deck | 1 | 0.1.16 | 0.99x | 29 | 20 | 720p |
<!-- [[[end]]] -->
