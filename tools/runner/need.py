"""The out-of-game gate: a game run started by an agent says why nothing outside the game answers its question.

Why: the rule "a run only when nothing outside the game answers" (replay of a capture, the frame simulator, a cut-out
C test) did not hold on its own. On 06/12/2026 thirteen Windows runs (70-260 s each, ~30 s of every one only to reach
the race with turbo x4) checked page marks one retouch at a time. MKW_RUN_WHY accepts any text; this gate checks what
it can:

- MKW_RUN_NEED="KIND: reason" is required, KIND from KINDS below.
- Runtime files changed since the last run (by mtime, less those whose content is what the last run let through had,
  build/run/sources.json: a checkout or an undone edit dates a file anew, 25/12/2026; without a run, the working tree
  and HEAD's commit) that are all back end (runtime/gfx, runtime/shaders) refuse the run: a capture replays them in seconds (tools/test/replay.sh).
  Only `capture` (taking a new one, MKW_CAPTURE set) or `confirm` with a replay log newer than the change pass.
- A `perf` run that alternates a switch of CARRIED inside the race is refused: what it leaves from one frame to the next
  is in both sides. Whole races of one seed tell it (tools/run/pairs.py).
- The tests of a changed runtime file (its mirror under tests/ or a test that cites it by path, tools/tests/affected.py)
  are run first (seconds); a failure refuses the run.

Only under Claude Code (CLAUDECODE=1); by hand nothing is asked. Used by tools/runner/launch.py, tools/run/windows.py
and tools/run/why.sh (`python3 tools/runner/need.py check NAME`, the reasons on stderr, exit 1 when refused).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/tests"))
import affected  # noqa: E402

# Switches whose effect stays after their block of an A/B ends: the scale the game chooses from its GPU times, video memory,
# what it reads of the frame before. 02/01/2027: MKW_GAME_AHEAD=ab said -1.6 ms with two players, and whole races +12
CARRIED = ("MKW_GAME_AHEAD", "MKW_FENCE_LATE", "MKW_STAMPS_LATE", "MKW_REPORT_GPU_BUSY")
ALTERNATES = ("ab", "ab2", "ab3", "ba")

KINDS = {
    "cpu": "CPU-side runtime behaviour a replay does not run (lifted code, page marks, faults); the logic itself "
           "goes first to a cut-out C test (tests/runtime/core/memory/test_memory_lazy_fault.py) or tools/cpu/lift_game_diff.py",
    "kernel": "what the kernel gives the game (SVC, threads, fibers): --probe-kernel first, then 40 s of --play",
    "load": "loading, files or the menus' sequence, which no capture holds",
    "screen": "a menu or picture only the game draws (no capture of it in build/cap)",
    "perf": "an end-to-end frame number tools/run/framesim.py cannot model (say which part)",
    "capture": "taking a new capture (MKW_CAPTURE)",
    "confirm": "the in-game confirmation of a change already checked outside the game (a replay log newer than it)",
}
BACK_END = ("runtime/gfx/", "runtime/shaders/")
SOURCES = (".c", ".h", ".cpp", ".inc", ".py", ".glsl", ".comp", ".vert", ".frag")


def parse(value: str | None) -> tuple[str, str] | str:
    """(kind, reason), or the refusal's text."""
    kind, _, reason = (value or "").partition(":")
    kind, reason = kind.strip().lower(), reason.strip()
    if kind not in KINDS or len(reason) < 12:
        kinds = "\n".join(f"  {k}: {v}" for k, v in KINDS.items())
        return ('a run needs MKW_RUN_NEED="KIND: why nothing outside the game answers this" (the reason in at least '
                f"a few words), KIND one of:\n{kinds}")
    return kind, reason


def git(*args: str, root: Path = ROOT) -> list[str]:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()] if r.returncode == 0 else []


def last_run_time(run_dir: Path, name: str | None) -> float | None:
    """Start of the newest earlier run: its NAME.json's mtime (written when it starts and when it ends), or its
    NAME.started's (a run on another machine, whose launcher only marks the start). sources.json is this gate's own
    note (remember), not a run: counted as one, an edit in the same clock tick was missed (Windows CI, 25/12/2026)."""
    times = [p.stat().st_mtime for ext in ("json", "started") for p in run_dir.glob(f"*.{ext}")
             if p.stem != name and p.name != "sources.json"]  # fmt: skip
    return max(times) if times else None


def changed(root: Path, since: float | None) -> list[str]:
    """Runtime and translator sources edited since `since` (by mtime: an edit tested by that run is not new); without
    an earlier run, the working tree against HEAD and HEAD's own commit."""
    def keep(f: str) -> bool:
        return f.startswith(("runtime/", "recomp/")) and f.endswith(SOURCES) and (root / f).exists()
    if since is not None:
        files = git("ls-files", "--cached", "--others", "--exclude-standard", "runtime", "recomp", root=root)
        return sorted(f for f in files if keep(f) and (root / f).stat().st_mtime > since)
    files = set(git("diff", "--name-only", "HEAD", root=root)) | set(git("log", "-1", "--name-only", "--format=",
                                                                         root=root))
    return sorted(f for f in files if keep(f))


def tree_of(binary: Path) -> Path:
    """The sources a binary was built from: its worktree's (scratchpad/wt-NAME/build/mkw), else this checkout's. A run of
    another tree was refused for a back-end change this one had just taken (28/12/2026)."""
    tree = binary.resolve().parent.parent
    return tree if (tree / "runtime").is_dir() and (tree / "recomp").is_dir() else ROOT


def digest(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def same_as_last(run_dir: Path, root: Path, files: list[str]) -> set[str]:
    """Those of the files whose content is the one the last run let through had."""
    try:
        seen = json.loads((run_dir / "sources.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {f for f in files if seen.get(f) == digest(root / f)}


def remember(run_dir: Path, root: Path) -> None:
    files = git("ls-files", "--cached", "--others", "--exclude-standard", "runtime", "recomp", root=root)
    now = {f: digest(root / f) for f in files if f.endswith(SOURCES) and (root / f).is_file()}
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "sources.json").write_text(json.dumps(now), encoding="utf-8")


def newest(root: Path, files: list[str]) -> float:
    return max((root / f).stat().st_mtime for f in files)


def replayed_since(root: Path, t: float) -> bool:
    """A replay of a capture (tools/test/replay.sh writes build/cap/CAP/TEST/MODE.log) after time t."""
    return any(p.stat().st_mtime > t for p in (root / "build/cap").glob("*/*/*.log"))


def citing_tests(root: Path, files: list[str]) -> list[str]:
    """The tests of the files: their mirror under tests/ and the tests that name them by path."""
    return affected.tests_for(root, files)


def run_tests(root: Path, tests: list[str]) -> str | None:
    """None when they pass; the tail of pytest's output otherwise."""
    r = subprocess.run(["uv", "run", "pytest", "-q", "-x", *tests], cwd=root, capture_output=True, text=True,
                       timeout=600)
    if r.returncode == 0:
        return None
    return "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])


def refusals(env: dict[str, str], run_dir: Path, name: str | None = None, root: Path = ROOT,
             checks: bool = True) -> list[str]:
    """Why the run must not start ([] to go on). checks=False reads MKW_RUN_NEED only (a fake runtime in tests/tools/runner)."""
    if not env.get("CLAUDECODE"):
        return []
    need = parse(env.get("MKW_RUN_NEED"))
    if isinstance(need, str):
        return [need]
    kind, _ = need
    out = []
    if kind == "capture" and not env.get("MKW_CAPTURE"):
        out.append("MKW_RUN_NEED=capture without MKW_CAPTURE: a capture run sets where it writes")
    if kind == "perf" and (carried := [k for k in CARRIED if env.get(k) in ALTERNATES]):
        out.append(f"{carried[0]}={env[carried[0]]} for a frame time: what it changes stays after its block, in both sides "
                   f"(-1.6 ms so, +12 in whole races, 02/01/2027). Whole races of one seed: uv run tools/run/pairs.py NAME "
                   f"--a {carried[0]}=0 --b {carried[0]}=1")
    if not checks:
        return out
    files = changed(root, last_run_time(run_dir, name))
    same = same_as_last(run_dir, root, files)
    files = [f for f in files if f not in same]
    if not files:
        if not out:
            remember(run_dir, root)
        return out
    caps = " ".join(sorted(p.name for p in (root / "build/cap").glob("*") if p.is_dir())) or "none"
    first = "race" if (root / "build/cap/race").is_dir() else caps.split()[0]
    if kind == "confirm" and not replayed_since(root, newest(root, files)):
        out.append(f"MKW_RUN_NEED=confirm, but no replay is newer than the change ({files[0]}): first "
                   f"MODES=serial tools/test/replay.sh build/cap/{first} (or another: {caps})")
    elif kind not in ("capture", "confirm") and all(f.startswith(BACK_END) for f in files):
        out.append(f"only back-end files changed since the last run ({', '.join(files[:4])}): a capture replays "
                   f"them in seconds, tools/test/replay.sh build/cap/<name> ({caps}); then a run only as "
                   "MKW_RUN_NEED=confirm or capture")
    if not out and (cited := citing_tests(root, files)):
        if fail := run_tests(root, cited):
            out.append(f"the tests citing the changed files fail ({' '.join(cited)}); fix them before a run:\n{fail}")
    if not out:
        remember(run_dir, root)
    return out


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] != "check":
        print("usage: need.py check [NAME]", file=sys.stderr)
        return 2
    name = sys.argv[2] if len(sys.argv) > 2 else None
    run_dir = Path(os.environ.get("MKW_RUN_DIR") or ROOT / "build/run")   # as paths.run_dir(), without its import
    no = refusals(dict(os.environ), run_dir, name)
    for reason in no:
        print(f"need.py: {reason}", file=sys.stderr)
    return 1 if no else 0


if __name__ == "__main__":
    raise SystemExit(main())
