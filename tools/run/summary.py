"""One-screen summary of a game run's log: how it ended, how far it got, frame times, memory and failures.

Why: every run was read with the same dozen greps (frame lines, FATAL, first calls, mem: vram, image creation
failed...), 767 of them over the sessions to 01/11/2026. This prints those answers in ~15 lines.

--around PHASE lists the frames of NAME.frames.tsv near the moment the run entered a phase (its last `seq: enter PHASE`), those
over --over ms, each column by name: 30 awk commands with the column numbers typed by hand did that on 25/12/2026.

Usage: uv run tools/run/summary.py build/run/NAME.log [...]
       uv run tools/run/summary.py build/run/NAME.log --around IntoRace2 [--over 50] [--frames 300]
Host addresses of a FATAL: tools/run/sym.sh < build/run/NAME.log.
"""

import argparse
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runner"))

import logread  # noqa: E402  the end, last frame, phases and race start, as run.py summary reads them
import report  # noqa: E402

PERF = re.compile(r"perf: frame (\d+): interval avg ([\d.]+) ms max ([\d.]+) ms.*?(?:world (-?[\d.]+) s)?$")
VRAM = re.compile(r"mem: vram frame (\d+): vma \d+ blocks (\d+) MiB.*heap1 (\d+)/(\d+) MiB")
RACE = logread.RACE
# "has another format ... rewritten": a file of ours that every run throws away (pipeline-keys.bin from 05/11/2026 to
# 06/11/2026: the boot prewarm read nothing for a day and no summary showed it)
SPEED = re.compile(r"game: speed ([\d.]+)x over ([\d.]+) s \((\d+) frames, (\d+) interval changes")
SLOW = 0.98  # game seconds per real second below which the game runs in slow motion (runtime/core/boot/game.c)
FAIL = re.compile(r"\[host\] ((?:[\w ]+: )+)(.*?(?:[a-z] failed|not implemented|cannot \w+|over MKW_\w+|device lost|another format.*rewritten))")


AHEAD = re.compile(r"run: the game a frame ahead of the GPU: (?:on|in the B blocks)")
REFUSED = re.compile(r"stay imported: budget (\d+) \([\d.]+ MiB\), untracked (\d+), overlapping (\d+), failed (\d+)")
NO_ROOM = re.compile(r"past the memory cap: \d+ made, (\d+) without room there either")
NO_IMAGE = "has no image: zero stand-in"

pct = report.pct   # the same rank rule as run.py summary's


def frames(label: str, xs: list[tuple[float, float]]) -> str:
    if not xs:
        return f"{label}: no perf lines (MKW_TRACE=perf or MKW_FLIGHT prints them every 60 frames; runtime/core/diag/perf.c perf_base)"
    avg = [a for a, _ in xs]
    return (
        f"{label}: {len(xs)} windows of 60 frames, interval median {statistics.median(avg):.1f} ms, "
        f"p95 {pct(avg, 0.95):.1f}, worst max {max(m for _, m in xs):.1f}"
    )


def host_time(lines: list[str]) -> list[str]:
    """The last MKW_HOST_TIME census, its five costliest functions."""
    starts = [i for i, ln in enumerate(lines) if "host time: frame" in ln]
    if not starts:
        return []
    head = lines[starts[-1]].split("host time: ", 1)[1].split(";")[0]
    rows = []
    for ln in lines[starts[-1] + 1 :]:
        m = re.search(r"([\d.]+) ms/s render\s+([\d.]+) ms/s other\s+(\d+) calls\s+(\S+)", ln)
        if not m:
            break
        rows.append((float(m[1]) + float(m[2]), f"{m[4]} {m[1]}+{m[2]}"))
    top = ", ".join(r for _, r in sorted(rows, reverse=True)[:5])
    return [f"host time ({head}, ms/s render+other): {top}"]


def speed(lines: list[str]) -> list[str]:
    """Game speed before and in the race, from game.c's 5 s windows; a warning when the race runs slow (09/11/2026:
    the present interval flipped 1<->2 at ~30 fps and the race ran in slow motion, in every log and unread for days)."""
    race_at = next((i for i, ln in enumerate(lines) if RACE.search(ln)), len(lines))
    parts: dict[str, list[tuple[float, float, int]]] = {"before the race": [], "race": []}
    for i, ln in enumerate(lines):
        if m := SPEED.search(ln):
            parts["race" if i > race_at else "before the race"].append((float(m[1]), float(m[2]), int(m[4])))
    out = []
    for label, xs in parts.items():
        if not xs:
            continue
        secs = sum(s for _, s, _ in xs)
        mean = sum(v * s for v, s, _ in xs) / secs
        flips = sum(c for _, _, c in xs) / secs * 60
        warn = f"  WARNING: slow motion (below {SLOW}x)" if label == "race" and mean < SLOW else ""
        out.append(f"game speed {label}: {mean:.2f}x over {secs:.0f} s, {flips:.0f} interval changes/min{warn}")
    return out


def doubts(lines: list[str]) -> list[str]:
    """What makes a run no answer to its question, found afterwards three times on 02/01/2027: the game asked to go a
    frame ahead and held back by pools without a mirror (nvn_api_core.c waits for the frame itself then), and images
    that found no video memory."""
    race_at = next((i for i, ln in enumerate(lines) if RACE.search(ln)), 0)
    out = []
    if any(AHEAD.search(ln) for ln in lines):
        refused = [sum(map(int, m.groups())) for ln in lines[race_at:] if (m := REFUSED.search(ln))]
        if held := sum(n > 0 for n in refused):
            out.append(f"NOT AHEAD: MKW_GAME_AHEAD is on, but up to {max(refused)} pools had no mirror in {held} of {len(refused)} windows "
                       "of the race: the frames that use one wait for the GPU as without it (on the 660M, MKW_GPU_MEM_LIMIT=5632)")
    no_room = max((int(m[1]) for ln in lines if (m := NO_ROOM.search(ln))), default=0)
    if no_room:   # a slot without its image has other causes too (32 in runs with room to spare)
        no_image = sum(NO_IMAGE in ln for ln in lines)
        out.append(f"OUT OF VIDEO MEMORY: {no_room} images found no room, {no_image} texture slots drawn without theirs: its picture is no proof")
    return out


def summary(path: Path) -> list[str]:
    lines = path.read_text(errors="replace").splitlines()
    text = "\n".join(lines)
    out = [f"== {path}"]

    f = logread.read(path)
    if f.fatal:
        out.append("end: " + " | ".join(f.fatal))
    elif f.end_line:
        out.append("end: " + f.end_line[:160])
    else:
        out.append("end: no exit line (killed: timeout, ctl stop, OOM; or still running)")

    names = [p["node"] for p in f.phases]
    phases = [n for i, n in enumerate(names) if i == 0 or names[i - 1] != n]
    out.append(f"last frame {f.last_frame}" + (f"; phases ({len(phases)}): ... {' > '.join(phases[-6:])}" if phases else ""))

    race = f.race_start
    if race:
        out.append(f"race start: {race['node']} at frame {race['frame']}")
    pre, inrace = [], []
    for ln in lines:
        m = PERF.search(ln)
        if m:  # in the race: the world clock runs, or (logs where it stays 0) past the race's first frame
            racing = (m[4] is not None and float(m[4]) > 0) or (race is not None and int(m[1]) > race["frame"])
            (inrace if racing else pre).append((float(m[2]), float(m[3])))
    out.append(frames("before the race" if inrace else "frames", pre))
    if inrace:
        out.append(frames("race", inrace))
    out += [ln.split("] ", 1)[-1][:160] for ln in lines if "frametime: exit" in ln]
    out += speed(lines)

    vram = [(int(m[1]), int(m[2]), int(m[3]), int(m[4])) for m in VRAM.finditer(text)]
    if vram:
        f, vma, used, budget = max(vram, key=lambda v: v[2])
        out.append(f"vram peak: heap1 {used}/{budget} MiB at frame {f} (vma {vma} MiB)")
    out += doubts(lines)
    out += host_time(lines)

    fails = Counter(re.sub(r"0x[0-9a-f]+|\d+", "N", m[1] + m[2])[-90:] for ln in lines if (m := FAIL.search(ln)))
    if fails:
        out.append("failures: " + "; ".join(f"{n}x {k}" for k, n in fails.most_common(6)))
    first = sum("first call" in ln for ln in lines)
    if first:
        out.append(f"nvn first calls: {first}")
    return out


def around(path: Path, phase: str, over: float, near: int) -> list[str]:
    """The frames over `over` ms within `near` frames of the phase's last entry, their times in ms by column name."""
    entries = re.findall(rf"seq: enter {re.escape(phase)} frame (\d+)", path.read_text(encoding="utf-8", errors="replace"))
    table = path.with_name(path.stem + ".frames.tsv")
    if not entries or not table.is_file():
        return [f"{path.name}: " + (f"no {table.name}" if entries else f"never entered {phase}")]
    start, rows = int(entries[-1]), table.read_text(encoding="utf-8").splitlines()
    names = rows[0].split("\t")
    times = [n for n in names if n.endswith("_us")]
    out, long = [], 0.0
    for row in rows[1:]:
        cells = dict(zip(names, row.split("\t")))
        if len(row.split("\t")) < len(names) or abs(int(cells["frame"]) - start) > near:
            continue   # a run cut mid-line has a short last row
        if (ms := float(cells["interval_us"]) / 1e3) >= over:
            long += ms
            parts = "  ".join(f"{n[:-3]} {float(cells[n]) / 1e3:.0f}" for n in times if n != "interval_us")
            out.append(f"  frame {cells['frame']} ({int(cells['frame']) - start:+d}): {ms:.0f} ms  {parts}")
    return [f"{path.name}: {phase} at frame {start}; {len(out)} frames of {over:g} ms or more within {near}, {long:.0f} ms in all", *out]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+", type=Path)
    ap.add_argument("--around", metavar="PHASE")
    ap.add_argument("--over", type=float, default=100.0, help="ms (default 100)")
    ap.add_argument("--frames", type=int, default=300, help="how far from the phase (default 300)")
    a = ap.parse_args()
    for p in a.logs:
        print("\n".join(around(p, a.around, a.over, a.frames) if a.around else summary(p)))


if __name__ == "__main__":
    main()
