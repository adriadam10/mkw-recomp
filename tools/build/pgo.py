"""Profile-guided game code: merges the training runs' profiles and checks a profile still fits the code it was made on.

Why: the generated C is built at -O1 with no idea which of its ~400 000 functions run every frame. clang compiles a
profiled build at -O2 with hot paths laid out straight and hot calls inlined (totk-pc-recomp docs/pgo.md: 11-12 % a
frame on a trained scene, ~6 % on an untrained one). A profile only fits the code it was trained on: clang matches each
function by name and control-flow hash, and a function whose generated C changed loses its counts silently. The
record next to the profile keeps what decides that (the git tree of recomp/, the digests of the runtime/cpu headers
the generated C includes, the game version), and `check` compares them with the checkout.

All of it, for one game version (Linux; heavy, about an hour: under the machine's job queue if it has one):
  uv run tools/build/pgo.py train GAME_DIR               # GAME_DIR/exefs and romfs; leaves tools/pgo/mkw-<ver>.profdata.zst
It builds a worktree (scratchpad/wt-pgo-<ver>, wt.py) instrumented with the package's LLVM, runs a two-player race and a
Grand Prix race, merges and packs. Written by hand in four scripts on 28/12/2026, which were then lost.

By steps (tools/build/README.md):
  uv run tools/build/build.py --pgo gen                 # instrumented build/mkw (objects in build/obj-pgogen)
  tools/run/race.sh ...                                  # training runs; each writes build/pgo/raw/mkw-<pid>.profraw
  uv run tools/build/pgo.py merge                        # build/pgo/mkw-<ver>.profdata and .json
  uv run tools/build/build.py --pgo build/pgo/mkw-<ver>.profdata   # -O2 with it (objects in build/obj-pgo)
  uv run tools/build/pgo.py check build/pgo/mkw-<ver>.profdata     # does it still fit this checkout?
  zstd --ultra -22 build/pgo/mkw-<ver>.profdata -o tools/pgo/mkw-<ver>.profdata.zst   # the one the release's runtime
      # and the player's setup use. The whole cycle with the package's LLVM (22): clang refuses a newer one's format, and
      # llvm-profdata --write-prev-version goes back to a format that does not compile to the same code
  uv run tools/build/pgo.py top build/pgo/mkw-<ver>.profdata       # its hottest functions
llvm-profdata comes from the distribution's LLVM (MKW_LLVM_PROFDATA overrides).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "build/pgo/raw"
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/build")]
import llvm_clang  # noqa: E402
import versions  # noqa: E402
import wt  # noqa: E402


def profdata() -> str:
    tool = os.environ.get("MKW_LLVM_PROFDATA") or shutil.which("llvm-profdata")
    # Windows: llvm-mingw's (windeps.py), of the compiler's version
    win = ROOT / "build/win/llvm-mingw/bin/llvm-profdata.exe"
    if not tool and win.is_file():
        tool = str(win)
    if not tool:
        sys.exit("llvm-profdata not found (the distribution's llvm package; MKW_LLVM_PROFDATA to name it)")
    return tool


def fit_record() -> dict[str, str]:
    """What a profile's fit depends on: the generator's tree, the headers every generated function inlines."""
    tree = subprocess.run(["git", "rev-parse", "HEAD:recomp"], cwd=ROOT, capture_output=True, text=True, check=True)
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "recomp"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.strip()  # fmt: skip
    heads = {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]
             for p in sorted((ROOT / "runtime/cpu").glob("*.h"))}  # fmt: skip
    return {
        "recomp_tree": tree.stdout.strip() + ("-dirty" if dirty else ""),
        **{f"header {k}": v for k, v in heads.items()},
    }


def merge(args: argparse.Namespace) -> None:
    raws = sorted(RAW.glob("*.profraw"))
    if not raws:
        sys.exit(f"no profiles in {RAW}: run the instrumented build (build.py --pgo gen) first")
    ver = args.version or str(versions.detect(args.exefs).number)  # 100, 180
    out = Path(args.out) if args.out else ROOT / f"build/pgo/mkw-{ver}.profdata"
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([profdata(), "merge", "--sparse", "-o", str(out), *map(str, raws)], check=True)
    rec = {"version": ver, "runs": [r.name for r in raws], **fit_record()}
    out.with_suffix(".json").write_text(json.dumps(rec, indent=1) + "\n")
    size = sum(r.stat().st_size for r in raws) >> 20
    print(f"{out}: {len(raws)} runs ({size} MiB raw), record {out.with_suffix('.json').name}")


# The training races: one and two players, the drawing and the game code players run most (tools/run/README.md's variables)
RACES = {
    "2p": {"MKW_INPUT_SCRIPT": "tools/run/press-split2.txt", "MKW_VIRTUAL_PADS": "2"},
    "gp": {"RACE_GP": "1"},
}


def race(name: str, binary: Path, extra: dict[str, str], seconds: int) -> None:
    """One training race: a .profraw more at its end, or the training stops there."""
    raw = binary.parent / "pgo/raw"
    before = set(raw.glob("*.profraw"))
    env = os.environ | {
        "MKW_RUN_BIN": str(binary), "MKW_RESOLUTION": "720", "RACE_SECS": str(seconds), "WAIT_LOAD": "5",
        "MKW_RUN_NEED": "cpu: the training race of a compiler profile, which only the game can run",
        "MKW_RUN_WHY": "a .profraw at the exit of a whole race; none, or a crash, and this version has no profile",
    } | extra  # fmt: skip
    subprocess.run([str(wt.ROOT / "tools/run/race.sh"), name], cwd=wt.ROOT, env=env, check=False)
    if not set(raw.glob("*.profraw")) - before:
        sys.exit(f"{name} left no profile in {raw}: see build/run/{name}.log")


def train(args: argparse.Namespace) -> None:
    game = args.game.expanduser().resolve()
    ver = str(versions.detect(game / "exefs").number)
    name, llvm = f"pgo-{ver}", llvm_clang.tools()
    tree, _ = wt.paths(name)
    if not tree.exists():
        wt.new(name)
    profile_rt = next((llvm.parent / "lib/clang").rglob("libclang_rt.profile*x86_64*.a"), None) or next(
        (llvm.parent / "lib/clang").rglob("libclang_rt.profile.a"), None)  # fmt: skip
    if not profile_rt:
        sys.exit(f"no profile runtime in {llvm.parent}/lib/clang")
    tools = {"MKW_LLVM_PROFDATA": str(llvm / "llvm-profdata"), "MKW_PROFILE_RT": str(profile_rt)}
    env = os.environ | tools | {"PATH": f"{llvm}{os.pathsep}{os.environ['PATH']}"}
    if wt.game(name, str(game), ("--pgo", "gen"), env, again=True):
        sys.exit("the instrumented build failed")
    for old in (tree / "build/pgo/raw").glob("*.profraw"):
        old.unlink()
    for kind, extra in RACES.items():
        race(f"pgotrain-{ver}-{kind}", tree / "build/mkw", extra, args.seconds)
    subprocess.run(["uv", "run", "tools/build/pgo.py", "merge", "--exefs", str(game / "exefs")], cwd=tree, env=env, check=True)
    out = wt.ROOT / f"tools/pgo/mkw-{ver}.profdata.zst"
    subprocess.run(["zstd", "-q", "-f", "--ultra", "-22", str(tree / f"build/pgo/mkw-{ver}.profdata"), "-o", str(out)], check=True)
    print(f"{out}: {out.stat().st_size >> 10} KiB; its row in tools/pgo/README.md, then `wt.py done {name}`")


def check(args: argparse.Namespace) -> None:
    rec_path = Path(args.profile).with_suffix(".json")
    if not rec_path.is_file():
        sys.exit(f"{rec_path} missing: the profile's fit is unknown")
    rec, now = json.loads(rec_path.read_text()), fit_record()
    stale = [k for k in now if rec.get(k) != now[k]]
    if not stale:
        print(f"{args.profile}: fits this checkout")
        return
    for k in stale:
        print(f"{args.profile}: {k} was {rec.get(k)}, now {now[k]}")
    print("retrain: the functions whose generated C changed lost their counts (clang does not say which)")
    sys.exit(1)


def top(args: argparse.Namespace) -> None:
    subprocess.run([profdata(), "show", "--topn", str(args.n), str(args.profile)], check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge", help="build/pgo/raw/*.profraw into one profile and its record")
    m.add_argument("--version", help="game version tag in the name (default: the dump's)")
    m.add_argument("--exefs", type=Path, default=ROOT / "game/exefs")
    m.add_argument("--out", help="the profile's path (default build/pgo/mkw-<version>.profdata)")
    r = sub.add_parser("train", help="the whole cycle for one game version, into tools/pgo")
    r.add_argument("game", type=Path, help="the folder with its exefs and romfs")
    r.add_argument("--seconds", type=int, default=40, help="of each race")
    c = sub.add_parser("check", help="whether a profile's record matches this checkout")
    c.add_argument("profile")
    t = sub.add_parser("top", help="the profile's hottest functions")
    t.add_argument("profile")
    t.add_argument("-n", type=int, default=30)
    args = ap.parse_args()
    {"merge": merge, "train": train, "check": check, "top": top}[args.cmd](args)


if __name__ == "__main__":
    main()
