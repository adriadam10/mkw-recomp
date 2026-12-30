"""The game code library and the runtime tuned for one machine: its CPU, its own races as the profile, its own clang.

Why: tools/pgo/mkw-190.profdata.zst was trained at 60 fps on two races, and a function whose generated C changed since
lost its counts: on 1.9.0 the ones the logichz set patches, among them the busiest of all (main+0x100, main+0x357a0,
main+0x3fc20). A third of the game code's samples lay outside the hot section (Moo Moo Meadows, 24 karts, 4K, Ryzen 7
5700X3D, 30/12/2026). Here the compiler counts in its own intermediate code (-fprofile-generate, not
-fprofile-instr-generate) and lays the code out by function (cold blocks apart, callers beside their callees), and the
runtime is one ThinLTO unit. A newer clang than the package's writes a profile the package's refuses, so nothing of this
goes to tools/pgo/.

Usage (Linux; clang, lld and compiler-rt of one version; a build is ~5 min of 16 threads):
  uv run tools/build/tuned.py train --exefs DIR      # build/tuned/train/{mkw,mkwgame.so,mkwgame.id}: counting builds
      races of theirs with LLVM_PROFILE_FILE=<folder>/%m-%p.profraw in the environment (~50-70 fps), each left by the
      game's own exit
  uv run tools/build/tuned.py build --exefs DIR [--raw FILE.profraw ...]   # build/tuned/{mkw,mkwgame.so,mkwgame.id}
      without --raw, with the profile merged before (build/tuned/{game,runtime}.profdata)
Options: --march (native), --gen DIR (reuse checked generated C, otherwise made in build/tuned/c), --only game|runtime.
--jobs N limits generation and both builds. The ordinary build/dist folder stays untouched.

Train and build at the same path, or mount it so in a container: clang keeps a static function's counts under the full path
of its source, and a build elsewhere drops them without a word. That is 1,004 of the runtime's 3,341 entries, much of the
draw recording among them, and 182 of the library's, whose path is the generated C's (--gen, or build/tuned/c). Another way:
"llvm-profdata merge -text", the path replaced, and merged again. At the same path the build is the same byte for byte.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/build"))
import build  # noqa: E402

OUT = ROOT / "build/tuned"
# By function: cold blocks in a section of their own, functions ordered by the profile's calls (lld's default with the
# call graph the profile gives), rt_dispatch called through the GOT without a PLT jump
LAYOUT = ["-ffunction-sections", "-fsplit-machine-functions", "-fno-plt", "-mllvm", "-enable-ext-tsp-block-placement"]
# The library's counts: written when the runtime asks (runtime/core/boot/gamelib.c rt_gamelib_exit)
PROFILE_C = """int __llvm_profile_write_file(void);
__attribute__((visibility("default"))) int mkwgame_profile_write(void) { return __llvm_profile_write_file(); }
"""


def run(cmd: list[str], **kw: object) -> None:
    if subprocess.run(cmd, check=False, **kw).returncode:  # type: ignore[call-overload]
        sys.exit(f"failed: {' '.join(cmd[:6])} ...")


def game(args: argparse.Namespace, dest: Path, train: bool) -> None:
    gen = args.gen
    if not gen:
        gen = OUT / "c"
        jobs = ["--jobs", str(args.jobs)] if args.jobs else []
        run([sys.executable, str(ROOT / "recomp/gen.py"), "--exefs", str(args.exefs), "--out", str(gen), *jobs])
    build.check_gen(gen, args.exefs)
    obj = OUT / ("obj-train" if train else "obj")
    obj.mkdir(parents=True, exist_ok=True)
    flags = [f for f in build.GEN_FLAGS if not f.startswith("-march=")] + [f"-march={args.march}", "-fPIC", "-O2"]
    if train:
        flags.append("-fprofile-generate")
        (obj / "profile.c").write_text(PROFILE_C)
        link = ["-fprofile-generate"]
    else:
        prof = build.unpack_profile(OUT / "game.profdata", OUT / "profiles")  # a name by content: ninja sees a new one
        flags += [*build.profile_use(prof), *LAYOUT]
        link = build.hot_first(obj)
    glue = build.module_glue(gen, args.exefs, True)
    if not (obj / "modules.c").is_file() or (obj / "modules.c").read_text() != glue:
        (obj / "modules.c").write_text(glue)
    inc = " ".join(f"-I{d}" for d in sorted({p.parent for p in (ROOT / "runtime").rglob("*.h")}))
    cc = f"{'ccache ' if shutil.which('ccache') else ''}clang -std=gnu11"
    lines = [
        f"builddir = {obj}",
        f"flags = {' '.join(flags)} -I{ROOT / 'runtime/cpu'}",
        f"rule cc\n  command = {cc} $flags $more -MD -MF $out.d -c $in -o $out\n  depfile = $out.d\n  deps = gcc"
        "\n  description = cc $in",
        f"rule so\n  command = clang -shared -fuse-ld=lld -Wl,-z,noexecstack {' '.join(link)} -o $out @$out.rsp"
        "\n  rspfile = $out.rsp\n  rspfile_content = $in\n  description = link $out",
    ]
    srcs = sorted((p for m in build.gen_modules(gen) for p in (gen / m).glob("*.c")), key=lambda p: -p.stat().st_size)
    objs = {p: obj / f"{p.parent.name}_{p.stem}.o" for p in srcs} | (
        {obj / "profile.c": obj / "profile.o"} if train else {}
    )
    lines += [f"build {o}: cc {p}" for p, o in objs.items()]
    lines += [
        f"build {obj / 'modules.o'}: cc {obj / 'modules.c'}",
        f'  more = -DRT_GAME_ID=\\"{build.game_id()}\\" {inc} -I{gen}',
    ]
    lines.append(f"build {dest / 'mkwgame.so'}: so {' '.join(sorted(map(str, [*objs.values(), obj / 'modules.o'])))}")
    (obj / "build.ninja").write_text("\n".join(lines) + "\n")
    run(["ninja", "-f", str(obj / "build.ninja"), *(["-j", str(args.jobs)] if args.jobs else [])])
    (dest / "mkwgame.id").write_text(build.game_id())


def runtime(args: argparse.Namespace, dest: Path, train: bool) -> None:
    # --out keeps the objects apart. The executable needs its own target too, or one Ninja build can reuse another's.
    obj = OUT / ("rt-train" if train else "rt")
    dist = obj / "dist"
    flags = f"-march={args.march} " + ("-fprofile-generate" if train else "-flto=thin -fsplit-machine-functions")
    link = "" if train else " -Wl,-mllvm,-enable-ext-tsp-block-placement"
    env = os.environ | {"MKW_RT_CFLAGS": flags, "MKW_RT_LDFLAGS": flags + link}
    pgo = [] if train else ["--pgo", str(OUT / "runtime.profdata")]
    run(
        [
            sys.executable,
            str(ROOT / "tools/build/build.py"),
            "--dist",
            "--dist-dir",
            str(dist),
            "--runtime-only",
            *pgo,
            "--out",
            str(obj),
            "--jobs",
            str(args.jobs),
        ],
        env=env,
        cwd=ROOT,
    )
    shutil.copy2(dist / "mkw", dest / "mkw")
    # --only runtime must not relabel an older game library as built against today's headers.
    if not (dest / "mkwgame.so").exists():
        shutil.copy2(dist / "mkwgame.id", dest / "mkwgame.id")


def merge(raws: list[Path]) -> None:
    """The library's and the runtime's files (%m tells them apart: another number for each binary) into one profile each.
    Apart, as the hottest functions are chosen by their share of a profile's counts."""
    by: dict[str, list[Path]] = {}
    for r in raws:
        m = re.search(r"\d{9,}_\d+", r.name)
        if not m:
            sys.exit(f"{r}: no %m in its name (LLVM_PROFILE_FILE)")
        by.setdefault(m[0], []).append(r)
    if len(by) != 2:
        sys.exit(f"--raw: files of {len(by)} binaries ({', '.join(by)}), not of the library and the runtime")
    small, large = sorted(by.values(), key=lambda fs: fs[0].stat().st_size)
    for name, files in (("runtime", small), ("game", large)):
        run(["llvm-profdata", "merge", "--sparse", "-o", str(OUT / f"{name}.profdata"), *map(str, files)])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("train", "build"))
    ap.add_argument("--exefs", type=Path, default=build.GAME / "exefs")
    ap.add_argument("--gen", type=Path, help="the generated C (default: made from --exefs in build/tuned/c)")
    ap.add_argument("--march", default="native")
    ap.add_argument("--raw", type=Path, nargs="+", default=[], help="build: the races' .profraw files")
    ap.add_argument("--only", choices=("game", "runtime"))
    ap.add_argument("--jobs", type=int, default=0, help="parallel generator and build jobs (0 for each tool's default)")
    args = ap.parse_args()
    if args.jobs < 0:
        ap.error("--jobs cannot be negative")
    args.exefs = args.exefs.expanduser().absolute()
    args.gen = args.gen and args.gen.expanduser().absolute()
    train = args.what == "train"
    dest = OUT / "train" if train else OUT
    dest.mkdir(parents=True, exist_ok=True)
    if args.raw:
        merge([p for p in args.raw if p.stat().st_size])
    if args.only != "runtime":
        game(args, dest, train)
    if args.only != "game":
        runtime(args, dest, train)
    print(f"{dest}: " + ", ".join(f"{p.name} {p.stat().st_size >> 20} MiB" for p in sorted(dest.glob("mkw*"))))


if __name__ == "__main__":
    main()
