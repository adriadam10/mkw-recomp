"""A run that can no longer answer its question, found before it starts or in its first seconds, and said aloud.

Why: 22/12/2026, three race runs to see frame generation, none of any use, each found out by hand at its end. fgfit1:
the generation had no memory for its images, said in the log at the race's start. fgfit2 (4 minutes) and fgfit3: the
binary's folder lacked the menus' node tables, so the run never knew its screen and could not leave the menus; the log
said so in its first second. 26/12/2026, ptr190a and vr180a: a worktree without a profile stays in the first start's movie.

- before: what is missing already (launch.py refusals).
- Doomed.line: a log line, or too long without a screen or in the first start, that settles it: launch.py stops the run and prints
  "run: USELESS: ..."; run.py race then exits 1 and NAME.json has it in "useless". watch.py prints it for live runs.

A new way to lose a run gets its line in LINES.
"""

from __future__ import annotations

import re
from pathlib import Path

FIRST_NODE_S = 60   # the first `seq: enter` came within 17 s in the last 40 runs
FIRST_START_S = 15  # with a save FirstBootEventSeq is left in a frame


def on(env: dict[str, str], key: str) -> bool:
    return env.get(key, "") not in ("", "0", "off")


def needs_nodes(env: dict[str, str]) -> bool:
    return any(on(env, k) for k in ("MKW_SEQ_UNTIL", "MKW_SEQ_WATCH", "MKW_QUICK_RACE"))


LINES = (
    (re.compile(r"seq: no .*seq_nodes.*watch off"), needs_nodes, "no node table: the run cannot know its screen"),
    (re.compile(r"vk: frame generation: no memory for its .* images; off"), lambda env: on(env, "MKW_FRAMEGEN"),
     "frame generation has no memory and makes no frames: a lower MKW_RESOLUTION"),
    # 26/11/2026, sim2-pgo and pr722-use2: the profiled build's runs had it off and the plain build's on, and the
    # comparison («the profile does not change the frame») stood for a month (28/12/2026, #1412)
    (re.compile(r"kernel: asynchronous preemption off: the lifted code range"), lambda env: True,
     "threads are scheduled without preemption nor priority inheritance: this binary mixes game and runtime code"),
)
ANY = "|".join(rx.pattern for rx, _, _ in LINES)


def before(env: dict[str, str], binary: Path, root: Path) -> list[str]:
    """What already keeps the run from its scene: the tables the runtime looks for beside the binary, then in build/."""
    if not needs_nodes(env) or any([*binary.parent.glob("seq_nodes*.tsv"), *(root / "build").glob("seq_nodes*.tsv")]):
        return []
    return [f"no seq_nodes*.tsv beside {binary} nor in {root / 'build'}: the run would never leave the menus "
            "(tools/analisis/bin/seq_nodes.py makes it; a worktree: tools/build/wt.py game NAME)"]


FPS = 30   # presents a second a run here makes at least once in a race (the 660M: 26-40)


def unread(env: dict[str, str], binary: Path) -> list[str]:
    """MKW_ names the binary does not hold: an older tree's runtime ignores them, and the run shows something else
    (26/12/2026: MKW_GP_COURSE with a worktree built before it, the wrong course). The runner's own names are not the
    runtime's: those its sources read."""
    own = "\n".join(p.read_text(encoding="utf-8") for p in Path(__file__).parent.glob("*.py"))
    asked = sorted(k for k in env if k.startswith("MKW_") and env[k] != "" and f'"{k}"' not in own)
    if not asked:
        return []
    data = binary.read_bytes()
    out = [k for k in asked if k.encode() + b"\0" not in data and b"\0" + k[4:].encode() + b"\0" not in data]
    return [f"{binary} does not read {', '.join(out)}: a misspelt name, or a binary built before it (uv run "
            "tools/run/envs.py REGEX lists them)"] if out else []


def unreachable(env: dict[str, str], seconds: int | None) -> list[str]:
    """A capture past the run's end (26/12/2026: frame 2500 in a run of 75 s at 26 frames a second)."""
    at = env.get("MKW_CAPTURE_AT", "")
    if not at.isdigit() or not seconds or int(at) <= seconds * FPS or on(env, "MKW_TURBO"):
        return []
    return [f"MKW_CAPTURE_AT={at} is past the end: {seconds} s make about {seconds * FPS} frames ({FPS} a second)"]


class Doomed:
    """Fed the log as it grows; the reason once the run is of no use, else None."""

    def __init__(self, env: dict[str, str], first_node_s: float = FIRST_NODE_S) -> None:
        self.env, self.limit, self.node = env, first_node_s, not needs_nodes(env)
        self.first_start = False   # in the first start's movie: for a frame with a save, for good without one
        self.first_start_at: float | None = None
        self.goal, self.raced = env.get("MKW_GOAL", ""), False   # the node the run is for, until it is entered

    def line(self, text: str) -> str | None:
        if "seq: enter " in text:
            self.node = True
            node = text.split("seq: enter ", 1)[1].split()[0]
            self.raced |= node == "IntoRace2"
            if node == self.goal:
                self.goal = ""
            elif self.goal and self.raced and node == "ReturnToTitleMenu":
                return f"back at the title without {self.goal} (MKW_GOAL): that way does not lead there"
        if "FirstBootEventSeq" in text and on(self.env, "MKW_QUICK_RACE"):
            self.first_start, self.first_start_at = "seq: enter " in text, None
        for rx, asked, why in LINES:
            if asked(self.env) and rx.search(text):
                return f"{why} ({text.strip()[:160]})"
        return None

    def waited(self, seconds: float) -> str | None:
        if self.first_start:
            self.first_start_at = seconds if self.first_start_at is None else self.first_start_at
            if seconds - self.first_start_at >= FIRST_START_S:
                return "an empty profile: the race never leaves the first start's movie; copy build/profile beside the binary"
        return None if self.node or seconds < self.limit else f"no screen (`seq: enter`) in its first {self.limit:.0f} s"
