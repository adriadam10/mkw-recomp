#!/usr/bin/env python3
"""A worktree of origin/main for a change made while the main checkout holds work in progress in the same files: made
with what the build needs, built as a release's runtime is, and removed.

Why: 04/12/2026, uncommitted vk_tex_* changes sat on the files #1091 and #1092 had just changed; the fixes went from a
worktree made by hand, and its build failed first for the missing scratchpad/vma link. The runtime built here
is the package's (`--dist --runtime-only`): it cannot run `--probe-*` nor replay a capture (it needs build/sysroot's libvpx and an
mkwgame.so of the same RT_GAME_ID, which only a full build gives), so those need `game`, or the main checkout's build.
Commits from the worktree go with `git push origin HEAD:main`.
`game` builds what a run needs (07/12/2026, #388: the package's runtime refused every mkwgame.so on disk, whose
RT_GAME_ID comes from runtime/cpu's headers, and build.py stopped twice: no build/generated, then one generated from
another patches-mkw.txt, which gen.py would have rewritten in the main checkout through a link): game/ linked, the
main checkout's build/generated and build/profile copied, the first regenerated for this tree, the full build, then the linked version's
shaders extracted and translated into build/spirv, where the runtime looks (only the programs the main checkout's
build/spirv lacks are translated: --base). Without them every draw is skipped and the picture stays black
(14/12/2026: touch190a/b on 1.9.0, "draws 0/1560" each frame, 1752 programs missing; fnc190 too, unnoticed in a CPU
census). Runs take it with `MKW_RUN_BIN=scratchpad/wt-NAME/build/mkw`. `build` and `game` take minutes and every core:
run them in the background.

`update` is for a tree that stays: a fresh one for 1.9.0 compiled the game's code from nothing (8.5 min, 02/01/2027, three
trees made or mended by hand that night), and one brought up to date builds only what changed. So `game` with another
version of the game than the main checkout's says which tree already has it, and stops (02/01/2027: six trees of 1.8.0
made in three weeks, 20 min each); `--again` makes one more.

Usage: uv run tools/build/wt.py new NAME | sync NAME | update NAME | build NAME | game NAME [--game DIR] [--again] | done NAME
  new   : scratchpad/wt-NAME at origin/main (fetched), with scratchpad/vma linked
  sync  : the main checkout's files as they are now over it (uncommitted changes, new files, tests) and its mkw.ini
  update: an existing tree to origin/main (fetched), its build/ kept; refused, with the list, when it holds changes that
          are nowhere else (what `sync` brought is in the main checkout, and goes). `game NAME` builds it next
  build : the runtime into scratchpad/obj-NAME (about 5 min; run it in the background), with the libraries this system
          lacks in lib/ beside it, so that it opens; prints FAILED/error lines. It has no game code, whatever `game` built
  game  : the full build with the game code into scratchpad/wt-NAME/build/mkw (gen ~1 min, build ~15 min) and the
          linked version's shaders (a few minutes over the main checkout's)
  done  : the worktree and its objects go
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

def main_checkout(tree: Path) -> Path:
    """The main checkout of the repository tree belongs to: from a worktree this file is the worktree's copy, and the
    others were looked for inside it (28/12/2026: a build's turn in the queue lost)."""
    r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=tree, capture_output=True,
                       text=True, check=False)  # fmt: skip
    return Path(r.stdout.strip()).parent if r.returncode == 0 else tree


ROOT = main_checkout(Path(__file__).resolve().parents[2])


def out(*cmd: str, cwd: Path = ROOT, check: bool = True, timeout: float | None = None) -> str:
    """cmd's stdout; a failure stops the script with the command and its stderr unless check is False."""
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    if check and p.returncode:
        sys.exit(f"wt: {' '.join(cmd[:3])}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def remove_worktree(wt: Path) -> None:
    """git worktree remove, then what is still written into it. A wineserver of the tests (`build/selector-wine`) saves
    its registry a few seconds after they end, its command line does not name the folder (so pgrep misses it), and git
    then fails with "not empty" after unregistering the worktree (23/11/2026)."""
    out("git", "worktree", "remove", "--force", str(wt), check=False)
    for _ in range(10):
        if not wt.exists():
            break
        time.sleep(1)
        shutil.rmtree(wt, ignore_errors=True)
    out("git", "worktree", "prune")
    if wt.exists():
        sys.exit(f"wt: {wt} could not be removed: something still writes into it")


def paths(name: str) -> tuple[Path, Path]:
    return ROOT / "scratchpad" / f"wt-{name}", ROOT / "scratchpad" / f"obj-{name}"


def new(name: str) -> int:
    wt, _ = paths(name)
    if wt.exists():
        sys.exit(f"wt: {wt} exists (`done {name}` first)")
    out("git", "fetch", "-q", "origin", timeout=300)
    out("git", "worktree", "add", "-q", "--detach", str(wt), "origin/main")
    (wt / "scratchpad").mkdir(exist_ok=True)
    (wt / "scratchpad" / "vma").symlink_to(ROOT / "scratchpad" / "vma")  # downloaded build dependency
    print(f"wt: {wt} at {out('git', 'rev-parse', '--short', 'HEAD', cwd=wt).strip()}")
    return 0


def elsewhere(wt: Path, rel: str) -> bool:
    """Whether the tree's file (or its absence) is also the main checkout's as it is now, or origin/main's."""
    mine = (wt / rel).read_bytes() if (wt / rel).is_file() else None
    ours = (ROOT / rel).read_bytes() if (ROOT / rel).is_file() else None
    p = subprocess.run(["git", "show", f"origin/main:{rel}"], cwd=wt, capture_output=True, check=False)
    return mine in (ours, p.stdout if p.returncode == 0 else None)


def update(name: str) -> int:
    wt, _ = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    out("git", "fetch", "-q", "origin", timeout=300)
    if ahead := out("git", "log", "--oneline", "origin/main..HEAD", cwd=wt).rstrip():
        sys.exit(f"wt: {wt} has commits that are not in origin/main, nothing moved:\n{ahead}")
    changed = out("git", "diff", "--name-only", "--no-renames", "HEAD", cwd=wt).splitlines()
    added = out("git", "ls-files", "--others", "--exclude-standard", cwd=wt).splitlines()
    if own := [rel for rel in changed + added if not elsewhere(wt, rel)]:
        sys.exit(f"wt: {wt} holds changes that are nowhere else, nothing moved:\n  " + "\n  ".join(own))
    was = out("git", "rev-parse", "--short", "HEAD", cwd=wt).strip()
    for rel in added:
        (wt / rel).unlink()
    out("git", "checkout", "-q", "--force", "--detach", "origin/main", cwd=wt)
    print(f"wt: {wt} {was} -> {out('git', 'rev-parse', '--short', 'HEAD', cwd=wt).strip()}")
    return 0


def build(name: str) -> int:
    wt, obj = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    cmd = ["uv", "run", "tools/build/build.py", "--dist", "--runtime-only", "--sysroot", str(ROOT / "build/sysroot"),
           "--out", str(obj)]  # fmt: skip
    r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, check=False)
    bad = [line for line in (r.stdout + r.stderr).splitlines() if "FAILED" in line or "error:" in line]
    print("\n".join(bad[:20]))
    print(f"wt: build {'ok' if r.returncode == 0 else 'FAILED'}: {wt}/build/dist/linux/mkw")
    if r.returncode == 0:
        libraries(wt / "build/dist/linux/mkw", ROOT / "build/sysroot/usr/lib/x86_64-linux-gnu")
        if (wt / "game").exists():
            print(f"wt: that is the package's runtime, without the game: `game {name}` builds the one runs take")
    return r.returncode


def libraries(binary: Path, sysroot: Path) -> list[str]:
    """Links in lib/ beside the binary the libraries this system lacks, from the sysroot it was built with: a system with
    a later libvpx stopped it at "libvpx.so.6: cannot open shared object file", 16 times in a week (02/01/2027)."""
    said = subprocess.run(["ldd", str(binary)], capture_output=True, text=True, check=False).stdout
    got = []
    for line in said.splitlines():
        name = line.split(" => ")[0].strip()
        if line.endswith("not found") and (sysroot / name).exists():
            link = binary.parent / "lib" / name
            link.parent.mkdir(exist_ok=True)
            link.unlink(missing_ok=True)
            link.symlink_to((sysroot / name).resolve())
            got.append(name)
    return got


def same_game(name: str, game_dir: Path) -> list[str]:
    """The other trees whose game/ is this one; none for the main checkout's version, which is built there."""
    if game_dir == (ROOT / "game").resolve():
        return []
    links = sorted((ROOT / "scratchpad").glob("wt-*/game"))
    return [p.parent.name.removeprefix("wt-") for p in links if p.parent.name != f"wt-{name}" and p.resolve() == game_dir]


def game(name: str, game_dir: str, build_args: tuple[str, ...] = (), env: dict[str, str] | None = None,
         again: bool = False) -> int:  # fmt: skip
    wt, _ = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    link = wt / "game"
    version = Path(game_dir).expanduser().resolve()
    if not link.exists() and not again and (others := same_game(name, version)):
        sys.exit(f"wt: wt-{others[0]} already has {version.name}: `update {others[0]}`, then `game {others[0]}` builds only what "
                 "changed; --again makes another from nothing")  # fmt: skip
    if not link.exists():
        link.symlink_to(version)
    gen = wt / "build" / "generated"
    if gen.is_symlink():
        gen.unlink()  # gen.py must not write through it into the main checkout
    if not gen.exists():
        gen.parent.mkdir(exist_ok=True)
        shutil.copytree(ROOT / "build" / "generated", gen, symlinks=True)
    sm86 = wt / "build" / "sm86"
    if not sm86.exists():  # the instruction spec translate.py reads, made locally from nvdisasm: shared read-only
        sm86.symlink_to(ROOT / "build" / "sm86")
    # The menus' node tables, by which a run knows its screen: without them no run gets past the menus (fgfit2 and
    # fgfit3, 22/12/2026: two race runs that could never reach the race).
    for table in sorted((ROOT / "build").glob("seq_nodes*.tsv")):
        shutil.copy2(table, wt / "build" / table.name)
    # The save a race starts from: with an empty one a run stays in the first start's movie (ptr190a, vr180a, 26/12/2026)
    profile, ours = wt / "build" / "profile", ROOT / "build" / "profile"
    if ours.is_dir() and not (profile / "save").is_dir():
        shutil.copytree(ours, profile, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns("instance.lock"))
    shaders = wt / "build" / "shaders"
    extract =["uv", "run", "tools/shaders/extract.py", "--romfs", str(link / "romfs"), "--exefs", str(link / "exefs"),
               "--out", str(shaders)]  # fmt: skip
    translate = ["uv", "run", "tools/shaders/translate.py", "--shaders", str(shaders), "--out", str(wt / "build/spirv"),
                 "--base", str(ROOT / "build/spirv")]  # fmt: skip
    for cmd in (["uv", "run", "recomp/gen.py", "--exefs", str(link / "exefs")], ["uv", "run", "tools/build/build.py", *build_args],
                extract, translate):
        r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, check=False, env=env)
        bad = [line for line in (r.stdout + r.stderr).splitlines() if "FAILED" in line or "error:" in line]
        print("\n".join(bad[:20] or (r.stdout + r.stderr).splitlines()[-3:]))
        if r.returncode:
            print(f"wt: {cmd[2]} FAILED ({r.returncode})")
            return r.returncode
    print(f"wt: game ok: MKW_RUN_BIN={wt}/build/mkw")
    return 0


def sync(name: str) -> int:
    """The main checkout's files as they are now, uncommitted ones and tests included, and its mkw.ini: what was carried
    by hand, a patch at a time, and forgotten (26/12/2026: runs refused for a missing test, or out of memory at 1440
    lines without the settings)."""
    wt, _ = paths(name)
    if not wt.is_dir():
        sys.exit(f"wt: no {wt} (`new {name}` first)")
    at = out("git", "rev-parse", "HEAD", cwd=wt).strip()
    names = out("git", "diff", "--name-only", "--no-renames", at).splitlines()
    names += out("git", "ls-files", "--others", "--exclude-standard").splitlines()
    copied = gone = 0
    for rel in names:
        src, dst = ROOT / rel, wt / rel
        if src.is_file():
            if not dst.is_file() or src.read_bytes() != dst.read_bytes():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1
        elif dst.is_file():
            dst.unlink()
            gone += 1
    ini = ROOT / "build" / "mkw.ini"
    if ini.is_file():
        (wt / "build").mkdir(exist_ok=True)
        shutil.copy2(ini, wt / "build" / "mkw.ini")
    print(f"wt: {copied} files copied, {gone} removed, mkw.ini {'copied' if ini.is_file() else 'none'}: {wt}")
    return 0


def done(name: str) -> int:
    wt, obj = paths(name)
    if wt.exists():
        remove_worktree(wt)
    shutil.rmtree(obj, ignore_errors=True)
    print(f"wt: {wt.name} removed")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=("new", "sync", "update", "build", "game", "done"))
    ap.add_argument("name")
    ap.add_argument("--game", default=str(ROOT / "game"), help="game: the copy to link as game/ (default: ours)")
    ap.add_argument("--again", action="store_true", help="game: even if another tree has that version")
    a = ap.parse_args()
    if a.action == "game":
        sys.exit(game(a.name, a.game, again=a.again))
    sys.exit({"new": new, "sync": sync, "update": update, "build": build, "done": done}[a.action](a.name))


if __name__ == "__main__":
    main()
