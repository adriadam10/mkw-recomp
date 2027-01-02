"""tools/run/summary.py's one-screen summary of a run log (summary) over model logs:

- the end (the FATAL lines first, else the exit line, else "no exit line"), the last frame and the last phases.
- frame windows split at the race: those whose world clock runs, or past MKW_SEQ_UNTIL's frame in logs where the
  clock stays 0; median, p95 and worst max of each side.
- the game speed before and in the race, time-weighted, with a slow-motion warning under 0.98x in the race (09/11/2026:
  the present interval flipped at ~30 fps and every race ran slow, unread for days).
- a run whose game was held back from going a frame ahead, or whose images found no video memory, says it.
- the VRAM peak, the last MKW_HOST_TIME census's five costliest functions, failures grouped with their numbers
  abstracted (also "another format ... rewritten": 05/11/2026, the pipeline keys thrown away by every run for a day).

summary.py is run from its text with __file__ in the repo (it finds tools/runner from there), so a copy with a fix
undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_summary.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/summary.py"


def perf(frame: int, avg: float, mx: float, world: str | None = None) -> str:
    w = f"; world {world} s" if world is not None else ""
    return f"[host] perf: frame {frame}: interval avg {avg} ms max {mx} ms; replay avg 5 ms{w}\n"


def speed(x: float, secs: float, changes: int) -> str:
    return f"[host] game: speed {x}x over {secs} s ({int(secs * 60)} frames, {changes} interval changes)\n"


LOG = (
    "[host] seq: enter Title frame 10 at 1.0 s\n"
    "[host] seq: enter Menu frame 100 at 3.0 s\n"
    "[host] seq: enter Menu frame 150 at 4.0 s\n"  # the same phase again: shown once
    "[host] seq: enter Race frame 300 at 9.0 s\n"
    + perf(60, 20.0, 30.0, "0.0")
    + perf(120, 22.0, 31.0, "0.0")
    + speed(1.0, 5.0, 0)
    + "[host] seq: watch off at the start of ReadyRace frame 310\n"
    + perf(360, 16.0, 18.0, "1.0")
    + perf(420, 17.0, 40.0, "2.0")
    + perf(480, 18.0, 19.0, "3.0")
    + speed(0.9, 5.0, 10)
    + speed(1.0, 15.0, 0)
    + "[host] mem: vram frame 400: vma 900 blocks 800 MiB; heap0 1/2 MiB heap1 700/2048 MiB\n"
    + "[host] mem: vram frame 500: vma 950 blocks 820 MiB; heap0 1/2 MiB heap1 650/2048 MiB\n"
    + "[host] host time: frame 480; 5 s\n"
    + "[host]   1.0 ms/s render  2.0 ms/s other  10 calls  fa\n"
    + "[host]   5.0 ms/s render  0.5 ms/s other  10 calls  fb\n"
    + "[host]   0.1 ms/s render  0.1 ms/s other  10 calls  fc\n"
    + "[host] vk: pipeline 0x1234 creation failed (-3)\n"
    + "[host] vk: pipeline 0x99 creation failed (-4)\n"
    + "[host] vk: pipeline keys: build/pipeline-keys.bin has another format, rewritten\n"
    + "[host] nvn: first call nvnFoo\n"
    + "[host] seq: MKW_SEQ_EXIT 48 s: exit\n"
)


@pytest.fixture
def tool() -> dict:
    ns: dict = {"__file__": str(ROOT / "tools/run/summary.py"), "__name__": "summary_under_test"}
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), ns)
    return ns


def summarize(tool: dict, tmp_path: Path, text: str) -> list[str]:
    log = tmp_path / "r1.log"
    log.write_bytes(text.encode())
    return tool["summary"](log)[1:]


def test_a_whole_run(tool: dict, tmp_path: Path) -> None:
    assert summarize(tool, tmp_path, LOG) == [
        "end: seq: MKW_SEQ_EXIT 48 s: exit",
        "last frame 480; phases (3): ... Title > Menu > Race",  # the last perf line's
        "race start: ReadyRace at frame 310",
        "before the race: 2 windows of 60 frames, interval median 21.0 ms, p95 22.0, worst max 31.0",
        "race: 3 windows of 60 frames, interval median 17.0 ms, p95 18.0, worst max 40.0",
        "game speed before the race: 1.00x over 5 s, 0 interval changes/min",
        "game speed race: 0.97x over 20 s, 30 interval changes/min  WARNING: slow motion (below 0.98x)",
        "vram peak: heap1 700/2048 MiB at frame 400 (vma 800 MiB)",
        "host time (frame 480, ms/s render+other): fb 5.0+0.5, fa 1.0+2.0, fc 0.1+0.1",
        "failures: 2x vk: pipeline N creation failed; 1x vk: pipeline keys: build/pipeline-keys.bin has another format,"
        " rewritten",
        "nvn first calls: 1",
    ]


def test_a_fatal_ends_it(tool: dict, tmp_path: Path) -> None:
    out = summarize(tool, tmp_path, "[host] perf: frame 60: x\n[host] FATAL: guest fault at 0x10\n[host] seq: MKW_SEQ_EXIT 1 s: exit\n")
    assert out[0] == "end: FATAL: guest fault at 0x10"


def test_no_exit_line(tool: dict, tmp_path: Path) -> None:
    out = summarize(tool, tmp_path, perf(60, 20.0, 25.0))
    assert out[0] == "end: no exit line (killed: timeout, ctl stop, OOM; or still running)"
    assert out[2] == "frames: 1 windows of 60 frames, interval median 20.0 ms, p95 20.0, worst max 25.0"


def test_race_by_frame_when_the_world_clock_stays_0(tool: dict, tmp_path: Path) -> None:
    log = "[host] seq: watch off at the start of ReadyRace frame 100\n" + perf(60, 30.0, 31.0, "0.0") + perf(
        120, 16.0, 17.0, "0.0"
    )
    out = summarize(tool, tmp_path, log)
    assert out[3] == "before the race: 1 windows of 60 frames, interval median 30.0 ms, p95 30.0, worst max 31.0"
    assert out[4] == "race: 1 windows of 60 frames, interval median 16.0 ms, p95 16.0, worst max 17.0"


def test_a_race_at_full_speed_has_no_warning(tool: dict, tmp_path: Path) -> None:
    log = "[host] seq: watch off at the start of ReadyRace frame 1\n" + speed(0.98, 10.0, 0)
    assert summarize(tool, tmp_path, log)[-1] == "game speed race: 0.98x over 10 s, 0 interval changes/min"


def test_a_run_that_cannot_answer_says_so(tool: dict, tmp_path: Path) -> None:
    """02/01/2027: three runs read as good, one out of video memory and two whose game never went ahead."""
    ahead = "[host] run: the game a frame ahead of the GPU: on (MKW_GAME_AHEAD)\n"
    start = "[host] seq: watch off at the start of ReadyRace frame 1\n"
    pools = "[host] mem: mirror frame 60: pools 9, 1.0 MiB device-local; stay imported: budget {} (0.0 MiB), untracked 0, overlapping 0, failed {}; x\n"
    assert not [ln for ln in summarize(tool, tmp_path, ahead + pools.format(0, 9) + start + pools.format(0, 0)) if "NOT AHEAD" in ln]
    said = summarize(tool, tmp_path, ahead + start + pools.format(0, 0) + pools.format(3, 84))
    assert any(ln.startswith("NOT AHEAD: ") and "up to 87 pools had no mirror in 1 of 2 windows" in ln for ln in said)
    assert not [ln for ln in summarize(tool, tmp_path, start + pools.format(0, 84)) if "NOT AHEAD" in ln]   # not asked to
    full = "[host] vk: render targets past the memory cap: 128 made, {} without room there either (284 MiB in use, blocks 327 MiB)\n"
    slot = "[host] vk: texture slot 5 (addr 0x1) has no image: zero stand-in\n"
    assert any(ln.startswith("OUT OF VIDEO MEMORY: 64 images found no room, 1 ") for ln in summarize(tool, tmp_path, full.format(64) + slot))
    assert not [ln for ln in summarize(tool, tmp_path, full.format(0) + slot) if "OUT OF" in ln]


def test_around_a_phase_names_what_each_long_frame_waited_for(tool: dict, tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_text("[host] seq: enter IntoRace2 frame 5 at 1.0 s\n[host] seq: enter IntoRace2 frame 100 at 9.0 s\n")
    head = "frame\tworld_ms\tinterval_us\treplay_us\ttex_us\n"
    (tmp_path / "x.frames.tsv").write_text(head + "5\t0\t900000\t1\t1\n101\t0\t250000\t40000\t200000\n102\t0\t16000\t1\t1\n103\t0")
    assert tool["around"](log, "IntoRace2", 100, 50) == [
        "x.log: IntoRace2 at frame 100; 1 frames of 100 ms or more within 50, 250 ms in all",
        "  frame 101 (+1): 250 ms  replay 40  tex 200",
    ]
    assert tool["around"](log, "Title", 100, 50) == ["x.log: never entered Title"]
