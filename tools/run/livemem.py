#!/usr/bin/env python3
"""The memory of a running game: what an address holds now, which functions write it, and who calls a function.

Why: which function hid the kart in first person took 24 minutes of reading candidates, the right one discarded among them;
a hardware watchpoint on the value named it in 90 seconds (02/01/2027). A census of every user of a field is still
tools/analisis/bin/fields.py's job: this answers for one object, in the scene on the screen. So: two candidates that fail by
reading, and the third question goes here.

Five gdb scripts for the third question were written from scratch on 02/01/2027, and a `%` unescaped in one lost a run.

An address is hex (0x22a10da00) or main+0xOFF, then any number of `->OFF`: the pointer there is followed and OFF added
(main+0x3801328->0x58->0x568 is a field of the object [[main+0x3801328]+0x58]). Guest addresses are the process's own.

Usage: uv run tools/run/livemem.py NAME peek ADDR [TYPE...]       TYPE: u8 u16 u32 u64 i32 f32 f64, `f32*4` four in a row
                                                                  (default u32 f32), each from the address on
       uv run tools/run/livemem.py NAME who ADDR [--size 4] [--hits 6] [--secs 20] [--depth 8]
                                                                  each write that changes the value: old, new and the call chain
       uv run tools/run/livemem.py NAME hit FUNCTION... [--args x1,x2] [--hits 6] [--secs 20] [--depth 8]
                                                                  the calls of f_7000526e20 or main+0x526e20: how many from each
                                                                  call chain, and the registers asked for (x0 to x30, in hex)
       NAME is the run's (live.sh, started with MKW_ALLOW_PTRACE=1). Nothing is slowed until it hits; the game stops a few
       milliseconds at each one and goes on by itself at the end. Needs gdb. --game 190 when the log does not say the version.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/runner"), str(ROOT / "tools/analisis/bin")]
import ctl  # noqa: E402
import logread  # noqa: E402
from paths import Run  # noqa: E402
from q import Bin  # noqa: E402
from version_files import NAMES, version_files  # noqa: E402

TYPES = {"u8": "B", "u16": "H", "u32": "I", "u64": "Q", "i32": "i", "f32": "f", "f64": "d"}
GUEST = re.compile(r"\bf_([0-9a-f]{9,})\b")
SHOWN = 6  # values of a register that `hit` prints for a call chain


class Memory:
    def __init__(self, pid: int) -> None:
        try:
            self.f = open(f"/proc/{pid}/mem", "rb", 0)  # noqa: SIM115
        except PermissionError:
            sys.exit(f"livemem: process {pid} does not let itself be read: start the run with MKW_ALLOW_PTRACE=1")

    def read(self, at: int, fmt: str) -> tuple:
        try:
            self.f.seek(at)
            return struct.unpack("<" + fmt, self.f.read(struct.calcsize("<" + fmt)))
        except (OSError, struct.error, OverflowError, ValueError):
            sys.exit(f"livemem: nothing mapped at {at:#x}")


def resolve(text: str, mem: Memory, main: int) -> int:
    """The address ADDR stands for now (see the header)."""
    first, *steps = text.split("->")
    at = main + int(first.removeprefix("main+"), 16) if first.startswith("main+") else int(first, 16)
    for s in steps:
        at = mem.read(at, "Q")[0] + int(s, 16)
    return at


def script(stops: str, hits: int, depth: int, each: str = "") -> str:
    """gdb's commands: `stops`, the watchpoint or breakpoints, and `each`, Python run at every one of them. Real-time signals are the runtime's own (glibc's included): every signal goes through to the game but
    the one that ends the time, SIGWINCH, which is nothing to a game gdb has already let go of. Only what was asked for
    continues the loop: anything else lets the game go, or gdb would be killed holding it."""
    return f"""set pagination off
set confirm off
set debuginfod enabled off
set print thread-events off
handle all nostop noprint pass
handle SIGWINCH stop print nopass
handle SIGTRAP stop noprint nopass
{stops}
printf "ARMED\\n"
python
ours = []
gdb.events.stop.connect(lambda e: ours.append(isinstance(e, gdb.BreakpointEvent)))
while len(ours) < {hits} and all(ours):
    gdb.execute("continue")
    if ours and ours[-1]:
        {each or "pass"}
        gdb.execute("bt {depth}")
end
delete
detach
quit
"""


def chain(block: str, name) -> tuple[str, ...]:  # noqa: ANN001
    """The frames of a gdb backtrace, the game's with module+offset."""
    frames = [re.sub(r"^#\d+\s+(?:0x[0-9a-f]+ in )?", "", ln) for ln in block.splitlines() if ln.startswith("#")]
    return tuple(re.sub(r" \(.*", "", GUEST.sub(lambda m: name(int(m[1], 16)), f)) for f in frames)


def hits_of(text: str, name) -> list[str]:  # noqa: ANN001
    """Each write in gdb's output as lines: `old -> new`, then its frames."""
    out = []
    for block in text.split("Hardware watchpoint ")[2:]:
        values = re.findall(r"(?:Old|New) value = (.+)", block)
        if len(values) == 2 and (frames := chain(block, name)):
            out.append("\n".join([f"{values[0]} -> {values[1]}", *("    " + f for f in frames)]))
    return out


def calls_of(text: str, registers: list[int], name) -> list[str]:  # noqa: ANN001
    """The calls in gdb's output, one entry per call chain, the most frequent first."""
    count: Counter[tuple[str, ...]] = Counter()
    seen: dict[tuple[str, ...], list[Counter[str]]] = defaultdict(lambda: [Counter() for _ in registers])
    for block in text.split("\nCALL")[1:]:
        if frames := chain(block, name):
            count[frames] += 1
            for values, v in zip(seen[frames], block.splitlines()[0].split(), strict=True):
                values[v] += 1
    out = []
    for frames, n in count.most_common():
        said = [f"x{r} " + " ".join(f"{v} ({k})" for v, k in c.most_common(SHOWN)) + (f" and {len(c) - SHOWN} more" if len(c) > SHOWN else "")
                for r, c in zip(registers, seen[frames], strict=True)]  # fmt: skip
        out.append("\n".join([f"{n} calls" + "".join(f"; {s}" for s in said), *("    " + f for f in frames)]))
    return out


def gdb(pid: int, commands: str, secs: float) -> str:
    """What gdb says of the commands on the process, let go after `secs` at most."""
    with tempfile.NamedTemporaryFile("w", suffix=".gdb") as f:
        f.write(commands)
        f.flush()
        p = subprocess.Popen(["gdb", "-nx", "-q", "-batch", "-p", str(pid), "-x", f.name], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)  # fmt: skip
        try:
            text, _ = p.communicate(timeout=secs)
        except subprocess.TimeoutExpired:
            os.kill(pid, signal.SIGWINCH)  # SIGINT to gdb itself did not end its wait
            try:
                text, _ = p.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
                text, _ = p.communicate()
    if missing := re.findall(r'No symbol "(f_[0-9a-f]+)"', text):
        sys.exit(f"livemem: not a function of this game: {' '.join(dict.fromkeys(missing))} (q.py fn ADDR says which one holds it)")
    if "ARMED" not in text:
        sys.exit("livemem: gdb could not watch (MKW_ALLOW_PTRACE=1 at the run's start?):\n" + text[-800:])
    return text


def who(pid: int, at: int, a: argparse.Namespace, name) -> int:  # noqa: ANN001
    kind = {1: "unsigned char", 2: "unsigned short", 4: "unsigned int", 8: "unsigned long"}[a.size]
    found = hits_of(gdb(pid, script(f"watch *({kind}*){at:#x}", a.hits, a.depth), a.secs), name)
    print("\n".join(found) if found else f"no write changed {at:#x} in {a.secs} s")
    return 0 if found else 1


def hit(pid: int, functions: list[int], a: argparse.Namespace, name) -> int:  # noqa: ANN001
    """A lifted function takes the guest's registers as its first argument, x0 first; stopped at its first instruction,
    before the host register that holds it can be used for anything else."""
    registers = [int(r.strip().removeprefix("x")) for r in a.args.split(",")] if a.args else []
    if any(r > 30 for r in registers):
        sys.exit("livemem: --args: x0 to x30")
    asked = ", ".join(f'int(gdb.parse_and_eval("*(unsigned long*)($rdi+{8 * r})"))' for r in registers)
    each = f'print("\\nCALL", *(hex(v) for v in [{asked}]), flush=True)'
    stops = "\n".join(f"break *f_{f:x}" for f in functions)
    text = gdb(pid, script(stops, a.hits, a.depth, each), a.secs)
    found = calls_of(text, registers, name)
    print("\n".join(found) if found else f"not called in {a.secs} s: {' '.join(name(f) for f in functions)}")
    return 0 if found else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("what", choices=("peek", "who", "hit"))
    ap.add_argument("addr")
    ap.add_argument("types", nargs="*", help="peek: the types; hit: more functions")
    ap.add_argument("--args", default="", metavar="x1,x2")
    ap.add_argument("--size", type=int, choices=(1, 2, 4, 8), default=4)
    ap.add_argument("--hits", type=int, default=6)
    ap.add_argument("--secs", type=float, default=20)
    ap.add_argument("--depth", type=int, default=8)
    ap.add_argument("--game", type=int, choices=NAMES)
    a = ap.parse_args()
    run = Run(a.name)
    pids = [p for p in ctl.run_pids(run) if os.path.basename(os.readlink(f"/proc/{p}/exe")) == "mkw"]
    if not pids:
        sys.exit(f"livemem: {a.name} is not running")
    b = Bin(version_files(a.game or logread.game(run.log))[0])
    mem = Memory(pids[0])
    main_at = next(base for n, base, _ in b.mods if n == "main")
    if a.what == "hit":
        return hit(pids[0], [resolve(f.removeprefix("f_"), mem, main_at) for f in (a.addr, *a.types)], a, b.name)
    at = resolve(a.addr, mem, main_at)
    if a.what == "who":
        return who(pids[0], at, a, b.name)
    for t in a.types or ["u32", "f32"]:
        kind, _, n = t.partition("*")
        if kind not in TYPES:
            sys.exit(f"livemem: {kind}: a type is one of {' '.join(TYPES)}")
        values = mem.read(at, (n or "1") + TYPES[kind])
        print(f"{at:#x} {t:<6}", *(f"{v:#x}" if kind[0] == "u" else f"{v:.6g}" for v in values))
    return 0


if __name__ == "__main__":
    sys.exit(main())
