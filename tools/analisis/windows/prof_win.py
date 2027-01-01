#!/usr/bin/env python3
"""Report of a Windows sampling profile (MKW_PROFILE=<path>, runtime/core/diag/prof_win.c): time per thread, per module and
per function, and the functions of each thread. Functions of mkw.exe and mkwgame.dll are named with llvm-symbolizer
(llvm-mingw of build/win) from the binaries of build/dist/windows, those of Windows from the exports of its libraries on
this PC; other modules (the graphics driver) are summed by module.
With MKW_PROFILE_CPU=1 the times are ms of processor a frame: the profile has the exact time of each thread, and its
samples share it out among the functions. Without it they are shares of the samples, waits included.
A thread is told by its name, with its role in the frame (main, render, replay, the one of MKW_PROFILE_HANDLE) and, when
others have the same, its number.
--jobs FILE.out (MKW_GAME_JOBS in the same run, tools/run/gamejobs.py): what a thread did in a job of the engine's is put
under that job, on whichever thread it ran, and only the rest under the thread.
--callers NAME (a profile with MKW_PROFILE_CHAINS=1): who was calling the functions with that text in their name.
Slow-frame dumps (MKW_PROFILE_SLOW=<ms>: PROFILE.f<frame>, `tstack` lines with the thread) are summed per thread
instead: main, render and replay first, then the threads that ran most; for each its samples, how many were not a wait,
the functions it was in (leaf), the first frame of ours under a driver or system call and the game's functions of its
commonest chains (f_<guest address>), over every dump given.

Usage: uv run tools/analisis/windows/prof_win.py PROFILE [--top 40] [--who 25] [--only TEXT] [--bin-dir build/dist/windows]
                                                        [--jobs FILE.out [--list FILE]] [--callers NAME]...
       uv run tools/analisis/windows/prof_win.py PROFILE.f* [--top 8]
"""

import argparse
import bisect
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/run"))
import gamejobs  # noqa: E402  the names of MKW_GAME_JOBS's file

# prof_win.c's thread roles: 4-6 from the thread's name (vk chunks, other guest threads, other vk threads)
ROLES = {1: "main", 2: "render", 3: "replay", 4: "vk chunks", 5: "guest", 6: "vk", 7: "MKW_PROFILE_HANDLE", 0: "other"}
SYMBOLIZER = ROOT / "build/win/llvm-mingw/bin/llvm-symbolizer"
OBJDUMP = ROOT / "build/win/llvm-mingw/bin/llvm-objdump"
NM = ROOT / "build/win/llvm-mingw/bin/llvm-nm"
WAITS = ("[ntdll.dll]", "[win32u.dll]")  # where a blocked thread's leaf is


def image_base(path: Path) -> int:
    """ImageBase of a PE (the address the symbolizer expects)."""
    out = subprocess.run([OBJDUMP, "-p", path], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("ImageBase"):
            return int(line.split()[1], 16)
    raise SystemExit(f"no ImageBase in {path}")


def symbolize(path: Path, addrs: list[int]) -> dict[int, str]:
    """Function name of each file address (one llvm-symbolizer run for all of them)."""
    if not addrs:
        return {}
    res = subprocess.run(
        [SYMBOLIZER, "--obj", path, "--functions=short", "--no-inlines", "--output-style=GNU"],
        input="".join(f"0x{a:x}\n" for a in addrs), capture_output=True, text=True, check=True,
    ).stdout.split("\n")
    # GNU style: two lines per address (function, file:line)
    out = {a: res[2 * i] for i, a in enumerate(addrs)}
    if "??" in out.values():  # mkwgame.dll has a symbol table and no debug info, which the symbolizer needs
        table = functions(path)
        starts = [s for s, _ in table]
        for a, name in out.items():
            # a return address may be the next function's first byte (a call that does not return)
            if name == "??" and (i := bisect.bisect_right(starts, a - 1)):
                out[a] = table[i - 1][1]
    return out


def functions(path: Path) -> list[tuple[int, str]]:
    """The functions of a binary's symbol table by address (mkwgame.dll: f_<guest address>)."""
    out = subprocess.run([NM, "--defined-only", path], capture_output=True, text=True, check=True).stdout
    rows = (line.split() for line in out.splitlines())
    return sorted((int(r[0], 16), r[2]) for r in rows if len(r) == 3 and r[1] in "tT")


class Names:
    """Names of runtime addresses: our functions by symbol, other modules by file name."""

    def __init__(self, modules: list[tuple[int, int, str]], bin_dir: Path) -> None:
        self.modules = sorted(modules)
        self.starts = [m[0] for m in self.modules]
        self.bin_dir = bin_dir
        self.cache: dict[int, str] = {}

    def module(self, rip: int) -> tuple[int, str] | None:
        i = bisect.bisect_right(self.starts, rip) - 1
        if i < 0 or rip >= self.modules[i][0] + self.modules[i][1]:
            return None
        return self.modules[i][0], Path(self.modules[i][2].replace("\\", "/")).name

    def ours(self, rip: int) -> bool:
        m = self.module(rip)
        return bool(m) and m[1].lower() in ("mkw.exe", "mkwgame.dll")

    def resolve(self, rips: set[int]) -> None:
        per: dict[str, list[int]] = {}
        for r in rips:
            m = self.module(r)
            if not m:
                self.cache[r] = "?"
            elif m[1].lower() in ("mkw.exe", "mkwgame.dll"):
                per.setdefault(m[1].lower(), []).append(r)
            else:
                self.cache[r] = f"[{m[1]}]"
        for name, rs in per.items():
            path = self.bin_dir / name
            base = image_base(path)
            mb = self.module(rs[0])[0]
            names = symbolize(path, sorted({r - mb + base for r in rs}))
            for r in rs:
                self.cache[r] = names.get(r - mb + base, "?")


def per_thread(paths: list[Path], bin_dir: Path, top: int) -> None:
    """Slow-frame dumps: samples per thread, leaf functions and our first frame, summed over the dumps."""
    modules: list[tuple[int, int, str]] = []
    roles: dict[int, str] = {}
    stacks: list[tuple[int, list[int]]] = []
    frames = []
    for p in paths:
        for line in p.read_text().splitlines():
            w = line.split()
            if not w:
                continue
            if w[0] == "module" and not modules_seen(modules, w):
                modules.append((int(w[1], 16), int(w[2], 16), " ".join(w[3:])))
            elif w[0] == "frame":
                frames.append(float(w[3]))
            elif w[0] in ("main", "render", "replay"):
                roles.update({int(w[i + 1]): w[i] for i in range(0, len(w) - 1, 2)})
            elif w[0] == "tstack":
                stacks.append((int(w[1]), [int(x, 16) for x in w[3:]]))
    names = Names(modules, bin_dir)
    names.resolve({r for _, st in stacks for r in st})
    leaf: dict[int, Counter[str]] = {}
    ours: dict[int, Counter[str]] = {}
    guest: dict[int, Counter[str]] = {}  # the game's functions of each chain, the innermost first
    for tid, st in stacks:
        if not st:
            continue
        leaf.setdefault(tid, Counter())[names.cache[st[0]]] += 1
        first = next((r for r in st if names.ours(r)), None)
        ours.setdefault(tid, Counter())[names.cache[first] if first else "-"] += 1
        chain = " < ".join(n for r in st if (n := names.cache[r]).startswith("f_"))
        guest.setdefault(tid, Counter())
        if chain:
            guest[tid][chain] += 1
    print(f"{len(paths)} dumps, frames of {min(frames):.0f}-{max(frames):.0f} ms (mean {sum(frames) / len(frames):.0f})")
    running = {tid: sum(k for name, k in c.items() if name not in WAITS) for tid, c in leaf.items()}
    for tid, c in sorted(leaf.items(), key=lambda kv: (kv[0] not in roles, -running[kv[0]]))[:10]:
        n = sum(c.values())
        print(f"\nthread {tid} {roles.get(tid, '')}: {n} samples ({n / len(paths):.0f} per dump), {running[tid]} running")
        for name, k in c.most_common(top):
            print(f"  leaf {100 * k / n:5.1f}%  {name[:120]}")
        for name, k in ours[tid].most_common(top):
            print(f"  ours {100 * k / n:5.1f}%  {name[:120]}")
        for chain, k in guest[tid].most_common(min(top, 3)):
            print(f"  game {100 * k / n:5.1f}%  {chain[:200]}")


def modules_seen(modules: list[tuple[int, int, str]], w: list[str]) -> bool:
    return any(m[0] == int(w[1], 16) for m in modules)


def exports(path: Path) -> list[tuple[int, str]]:
    """The functions a 64-bit DLL exports by name, by address from its base."""
    d = path.read_bytes()
    word = lambda at: struct.unpack_from("<I", d, at)[0]  # noqa: E731
    pe = word(0x3C)
    n_sections, opt = struct.unpack_from("<H", d, pe + 6)[0], struct.unpack_from("<H", d, pe + 20)[0]
    sections = [struct.unpack_from("<4I", d, pe + 24 + opt + 40 * i + 8) for i in range(n_sections)]

    def at(rva: int) -> int:
        return next(rva - va + raw for size, va, n, raw in sections if va <= rva < va + max(size, n))

    directory = at(word(pe + 24 + 112))
    n, *tables = struct.unpack_from("<4I", d, directory + 24)
    functions_, names, ordinals = [at(rva) for rva in tables]
    out = []
    for i in range(n):
        s = at(word(names + 4 * i))
        ordinal = struct.unpack_from("<H", d, ordinals + 2 * i)[0]
        out.append((word(functions_ + 4 * ordinal), d[s : d.index(b"\0", s)].decode()))
    return sorted(out)


@dataclass
class Thread:
    samples: int
    in_exe: int
    role: int = 0
    us: int = 0  # its processor time in the window (MKW_PROFILE_CPU, else 0)
    name: str = ""


@dataclass
class Profile:
    samples: int = 0
    window: tuple[int, int, int] = (0, 0, 0)  # us, ticks, frames
    threads: dict[int, Thread] = field(default_factory=dict)
    modules: list[tuple[int, int, str]] = field(default_factory=list)
    rips: list[tuple[int, int, int, int, int]] = field(default_factory=list)  # address, samples, role, thread, job
    chains: list[tuple[int, list[int]]] = field(default_factory=list)  # samples, from the sampled address up


def read_profile(path: Path) -> Profile:
    p = Profile()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        what, *w = line.split() or [""]
        if what == "samples":
            p.samples = int(w[0])
        elif what == "window":
            p.window = (int(w[0]), int(w[1]), int(w[2]))
        elif what == "thread":  # older profiles stop at the samples in the exe, or at the role
            name = " ".join(w[5:])
            t = Thread(*map(int, w[1:5]), name="" if name == "-" else name)
            if old := p.threads.get(int(w[0])):  # a number used again: the samples do not say which of the two they are of
                t = Thread(old.samples + t.samples, old.in_exe + t.in_exe, old.role or t.role, old.us + t.us, old.name or t.name)
            p.threads[int(w[0])] = t
        elif what == "module":
            p.modules.append((int(w[0], 16), int(w[1], 16), " ".join(w[2:])))
        elif what == "rip":  # older ones: without thread and job
            role, tid, job = (int(x) for x in (*w[2:5], 0, 0, 0)[:3])
            p.rips.append((int(w[0], 16), int(w[1]), role, tid, job))
        elif what == "stack":
            p.chains.append((int(w[0]), [int(x, 16) for x in w[1:]]))
    return p


def system_names(modules: list[tuple[int, int, str]], rips: set[int]) -> dict[int, str]:
    """What Windows exports at or shortly before an address of its own libraries (a system call's stub, memcpy)."""
    out = {}
    for base, size, path in modules:
        inside = [r for r in rips if base <= r < base + size]
        if not inside or "\\windows\\system32\\" not in path.lower() or "driverstore" in path.lower():
            continue
        try:
            table = exports(Path(path))
        except (OSError, struct.error, StopIteration, ValueError):  # ValueError: a name without an end, or no text
            continue
        starts = [at for at, _ in table]
        for r in inside:
            i = bisect.bisect_right(starts, r - base) - 1
            if i >= 0 and r - base - starts[i] < 4096:
                out[r] = table[i][1]
    return out


def table(rows: Counter[str], total: float, top: int, per_frame: bool) -> list[str]:
    ms = "{:8.3f} ms " if per_frame else "{:.0s}"
    return [f"  {ms.format(v if per_frame else '')}{100 * v / total:5.1f}%  {name[:150]}" for name, v in rows.most_common(top)]


def report(p: Profile, names: Names, jobs: Path | None, names_list: Path | None, a: argparse.Namespace) -> None:
    n_rip = sum(r[1] for r in p.rips)
    print(f"{p.samples} samples, {n_rip} in the Rips, {len(p.threads)} threads")
    us, ticks, frames = p.window
    timed = frames > 0 and any(t.us for t in p.threads.values())
    engine: dict[int, str] = {}  # of a host thread: the engine's name
    kinds: dict[int, str] = {}
    if jobs:
        kinds, engine = gamejobs.read_names(jobs, gamejobs.read_list(names_list or jobs.with_suffix("")))

    def named(tid: int, role: int) -> str:
        t = p.threads.get(tid)
        own, does = t.name if t else "", ROLES.get(role, str(role))
        beside = f" ({does})" if own and role in (1, 2, 3, 7) and does not in own else ""
        return f"{own or does}{beside}{' ' + engine[tid] if tid in engine else ''}"

    same = Counter(named(tid, t.role) for tid, t in p.threads.items())

    def thread(tid: int, role: int) -> str:
        name, t = named(tid, role), p.threads.get(tid)
        return name if not tid or (t and (t.name or tid in engine) and same[name] == 1) else f"{name} {tid}"

    # a sample's weight: its thread's time shared out among its samples, in ms a frame; else a sample
    weight = {tid: t.us / 1000 / frames / t.samples if t.samples else 0 for tid, t in p.threads.items()} if timed else {}
    if timed:
        busy = sum(t.us for t in p.threads.values()) / us
        print(f"window: {us / 1e6:.1f} s, {frames} frames of {us / 1000 / frames:.2f} ms, {busy:.2f} processors busy; "
              f"a tick every {us / 1000 / ticks:.2f} ms, {p.samples / ticks:.2f} threads running in each")  # fmt: skip
    if lost := sum(n for _, n, _, tid, _ in p.rips if tid and tid not in p.threads):
        print(f"{lost} samples ({100 * lost / n_rip:.1f}%) are of threads the profile has no line for: "
              + ("they have no time here" if timed else "they have no name here"))  # fmt: skip
    print("\nthreads" + (" (ms of processor a frame, samples):" if timed else " (samples, of them in mkw.exe):"))
    for tid, t in sorted(p.threads.items(), key=lambda x: (-x[1].us, -x[1].samples))[:25]:
        cost = f"{t.us / 1000 / frames:8.3f} {t.samples:>8}" if timed else f"{t.samples:>8} {t.in_exe:>8}"
        print(f"  {tid:>7} {cost}  {thread(tid, t.role)}")

    rips = {r[0] for r in p.rips} | {r for _, st in p.chains for r in st}
    names.resolve(rips)
    system = system_names(p.modules, rips)

    def told(rip: int) -> str:
        m = names.module(rip)
        return names.cache[rip] + (f" {system[rip]}" if rip in system else f" [{m[1]}]" if names.ours(rip) else "")

    by_module: Counter[str] = Counter()
    by_function: Counter[str] = Counter()
    by_who: dict[str, Counter[str]] = defaultdict(Counter)
    total = 0.0
    for rip, n, role, tid, job in p.rips:
        w = n * weight.get(tid, 0 if timed else 1)
        m, name = names.module(rip), told(rip)
        total += w
        by_module[m[1] if m else "?"] += w
        if names.ours(rip):
            by_function[name] += w
        by_who[kinds.get(job, f"job {job}").replace("{thread}", thread(tid, role)) if job else thread(tid, role)][name] += w
    total = total or 1
    print("\nmodules:", *table(by_module, total, 15, timed), sep="\n")
    print("\nfunctions of mkw.exe and mkwgame.dll:", *table(by_function, total, a.top, timed), sep="\n")
    if p.chains:  # system time by the first function of ours under it: what calls into the OS and the driver
        under: Counter[str] = Counter()
        for n, st in p.chains:
            if st and not names.ours(st[0]):
                first = next((r for r in st if names.ours(r)), None)
                under[f"{told(st[0])} <- {names.cache[first] if first else '-'}"] += n
        n_ch = sum(n for n, _ in p.chains)
        print(f"\nchains: {n_ch} samples, {sum(under.values())} outside our code; by function and first one of ours:")
        print(*table(under, n_ch, a.top, False), sep="\n")
        for wanted in a.callers:
            above: Counter[str] = Counter()
            for n, st in p.chains:
                if st and wanted in told(st[0]):
                    above[" < ".join(names.cache[r] for r in st[1:5]) or "-"] += n
            print(f"\n{wanted}, called by ({100 * sum(above.values()) / n_ch:.1f}% of all the samples):")
            print(*table(above, sum(above.values()) or 1, a.top, False), sep="\n")
    order = sorted(by_who, key=lambda k: -sum(by_who[k].values()))
    for who in [k for k in order if not a.only or a.only in k][: a.who]:
        v = sum(by_who[who].values())
        print(f"\n{who}: {f'{v:.3f} ms a frame, ' if timed else f'{v:.0f} samples, '}{100 * v / total:.1f}%")
        print(*table(by_who[who], v or 1, a.top, timed), sep="\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("profile", type=Path, nargs="+")
    ap.add_argument("--top", type=int, default=40, help="functions of each")
    ap.add_argument("--who", type=int, default=25, help="threads and jobs with their functions")
    ap.add_argument("--only", help="only the threads and jobs with this text in their name")
    ap.add_argument("--callers", action="append", default=[], help="who was calling the functions with this text")
    ap.add_argument("--bin-dir", type=Path, default=ROOT / "build/dist/windows")
    ap.add_argument("--jobs", type=Path, help="the run's MKW_GAME_JOBS output")
    ap.add_argument("--list", type=Path, help="its list with the names (default: FILE without .out)")
    a = ap.parse_args()
    if any(".f" in p.suffix for p in a.profile):
        per_thread(a.profile, a.bin_dir, a.top)
        return
    p = read_profile(a.profile[0])
    report(p, Names(p.modules, a.bin_dir), a.jobs, a.list, a)


if __name__ == "__main__":
    main()
