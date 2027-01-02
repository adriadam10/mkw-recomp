"""Races of a cup, a VS series or a knockout rally, each ended by the game's own order (ctl finish) a few seconds in, with
pictures of the grid, the race and the standings on one sheet.

Why: what a change does to a race (how many take part, the standings, the next one's grid) was looked at with a script
written by hand each time, six of them on 01/01/2027: one gave the run up before the game had opened and left it in a menu
for ten minutes, another read the log of the run before and pressed its way into another mode.

The mode is chosen by a press script (a cup: MKW_QUICK_RACE=gp) and every page after it by A, pressed every two seconds
until the race begins; `teams`' own script goes as far as its first race, since it changes the rules on the way. A run that stays 90 s without a new screen outside a race is stopped there, with a last picture.

Usage: MKW_RUN_WHY=... MKW_RUN_NEED=... uv run tools/run/races.py NAME cup|vs|teams|knockout [--races N] [--secs S] [--end SHOTS]
       The MKW_* of the run (MKW_RUN_BIN, MKW_RACERS...) pass through. A few minutes: in the background.
       A binary of game 1.8.0 or 1.9.0: 1.0.0 has no order to end a race, and the run stops after its first one.
Out:   build/run/NAME-shots/*.png and build/run/NAME-sheet.png; exit 1 when it did not get through its races
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/runner"))
import ctl  # noqa: E402
import logread  # noqa: E402
from paths import Run  # noqa: E402

MODES = {"cup": {"MKW_QUICK_RACE": "gp"}, "vs": {"MKW_INPUT_SCRIPT": "tools/run/press-vs.txt"}, "teams": {"MKW_INPUT_SCRIPT": "tools/run/press-teams.txt"},
         "knockout": {"MKW_INPUT_SCRIPT": "tools/run/press-knockout.txt"}}  # fmt: skip
DEFAULTS = {"MKW_SELF_DRIVE": "1", "MKW_SEED": "1", "MKW_SEQ_WATCH": "1", "MKW_SKIP_MOVIES": "1", "MKW_FRAMEGEN": "off",
            "MKW_TRACE": ""}  # fmt: skip
DRIVES_ITSELF = {"teams"}   # its press script reaches the first race: an A of ours would leave the rules unchanged
START = "race: in a race"
FREE_ROAM = START + " at the start of ChatUIReady"   # a race of a mode begins at IsSequenceFlag
NO_FINISH = "race hacks: finish the race: "   # the runtime's answer when it did not end the race, and its reason
OPENS_S, STUCK_S = 90.0, 90.0


class Stuck(Exception):
    pass


class Races:
    """One run seen through its log and its commands. `send` raises ctl.NotRunning once the game is gone."""

    def __init__(self, run: Run, out: Path, send: Callable[..., str] = ctl.send, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, drives_itself: bool = False) -> None:  # fmt: skip
        self.run, self.out, self.send, self.sleep, self.clock, self.drives_itself = run, out, send, sleep, clock, drives_itself
        self.at = self.races = self.shots = 0
        self.screens: list[str] = []

    def read(self) -> bool:
        """The log's new lines; whether the game entered another screen in them."""
        moved = False
        for line, self.at in logread.tail(self.run.log, self.at):
            if FREE_ROAM in line and self.races:   # behind the title menu: the series is over
                raise Stuck(f"the series ended after race {self.races}: ask for no more (--races), and --end for its last pages")
            self.races += START in line
            if NO_FINISH in line:   # 02/01/2027, recycup: 1.0.0 has no finish, and the next race was waited for 90 s
                raise Stuck(f"race {self.races} cannot be ended: {line.split(NO_FINISH, 1)[1].strip()}")
            if m := logread.SEQ.search(line):
                if m[1] == "enter":
                    self.screens.append(m[2])
                    moved = True
        return moved

    def opens(self) -> None:
        end = self.clock() + OPENS_S
        while "TitleMenuMain" not in self.screens:
            if self.clock() > end:
                raise Stuck(f"no title menu in {OPENS_S:.0f} s")
            self.sleep(1)
            self.read()

    def shot(self, what: str) -> None:
        self.send(self.run, ["shot", str(self.out / f"{self.shots:02d}-{what}.png")])
        self.shots += 1

    def to_race(self, n: int) -> None:
        """A every two seconds until race n begins. The press script chooses the mode: none before its page opens."""
        last = self.clock()
        while self.races < n:
            if self.read():
                last = self.clock()
            if self.clock() - last > STUCK_S:
                self.shot("stuck")
                raise Stuck(f"{STUCK_S:.0f} s on {self.screens[-1]} before race {n}")
            if "PartsSelectEx" in self.screens and not (self.drives_itself and n == 1):
                self.send(self.run, ["press", "2", "A"])
            self.sleep(2)

    def race(self, n: int, secs: float) -> None:
        self.to_race(n)
        self.sleep(1)
        self.shot(f"race{n}-grid")
        self.sleep(secs)
        self.shot(f"race{n}")
        self.send(self.run, ["finish"])
        for _ in range(2):
            self.sleep(3)
            self.shot(f"race{n}-standings")

    def end(self, shots: int) -> None:
        """The pages after the last race (a team race's title, the final standings), a picture a second; A every five."""
        for i in range(shots):
            if i % 5 == 0:
                self.send(self.run, ["press", "2", "A"])
            self.sleep(1)
            self.shot("end")


def drive(races: Races, count: int, secs: float, end: int = 0) -> str:
    """Why it did not get through, "" when it did."""
    try:
        races.opens()
        for n in range(1, count + 1):
            races.race(n, secs)
        races.end(end)
    except Stuck as e:
        return str(e)
    except ctl.NotRunning:
        return f"the game ended on {races.screens[-1] if races.screens else 'its start'}, race {races.races} of {count}"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("mode", choices=MODES)
    ap.add_argument("--races", type=int, default=2)
    ap.add_argument("--secs", type=float, default=12, help="of each race before it is ended (12)")
    ap.add_argument("--end", type=int, default=0, metavar="SHOTS", help="pictures of the pages after the last race (0)")
    a = ap.parse_args()
    run = Run(a.name)
    out = run.dir / f"{a.name}-shots"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    env = {**DEFAULTS, **MODES[a.mode], **os.environ}
    limit = str(int(240 + a.races * (a.secs + 90) + a.end * 2))
    up = subprocess.run([str(ROOT / "tools/run/live.sh"), a.name, limit], env=env, cwd=ROOT, text=True, capture_output=True)
    print("\n".join(s for s in up.stdout.splitlines() if s.startswith("run: ")))
    if " up (live" not in up.stdout:
        return 1
    races = Races(run, out, drives_itself=a.mode in DRIVES_ITSELF)
    why = drive(races, a.races, a.secs, a.end)
    time.sleep(1)  # the last picture's file
    try:
        ctl.send(run, ["exit"])
    except ctl.NotRunning:
        pass
    print("\n".join(s for s, _ in logread.tail(run.log) if "race hacks:" in s or "race: " in s))
    for small in out.glob("*-s.png"):  # the 1280 copies: the sheet scales the whole ones
        small.unlink()
    if pictures := sorted(out.glob("*.png")):
        sheet = str(run.dir / f"{a.name}-sheet.png")
        subprocess.run(["uv", "run", "tools/imagen/sheet.py", sheet, "--files", *map(str, pictures), "--cols", "4"], cwd=ROOT)
    if why:
        print(f"races: {why}; last screens: {' '.join(races.screens[-5:])}", file=sys.stderr)
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())
