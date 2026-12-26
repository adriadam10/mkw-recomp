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
)
ANY = "|".join(rx.pattern for rx, _, _ in LINES)


def before(env: dict[str, str], binary: Path, root: Path) -> list[str]:
    """What already keeps the run from its scene: the tables the runtime looks for beside the binary, then in build/."""
    if not needs_nodes(env) or any([*binary.parent.glob("seq_nodes*.tsv"), *(root / "build").glob("seq_nodes*.tsv")]):
        return []
    return [f"no seq_nodes*.tsv beside {binary} nor in {root / 'build'}: the run would never leave the menus "
            "(tools/analisis/bin/seq_nodes.py makes it; a worktree: tools/build/wt.py game NAME)"]


class Doomed:
    """Fed the log as it grows; the reason once the run is of no use, else None."""

    def __init__(self, env: dict[str, str], first_node_s: float = FIRST_NODE_S) -> None:
        self.env, self.limit, self.node = env, first_node_s, not needs_nodes(env)
        self.first_start = False   # in the first start's movie: for a frame with a save, for good without one
        self.first_start_at: float | None = None

    def line(self, text: str) -> str | None:
        if "seq: enter " in text:
            self.node = True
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
