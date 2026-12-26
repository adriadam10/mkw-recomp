"""The C translator as a shared library, compiled ahead of the shaders step.

Why: translate.py's workers load it through ctypes (native.py). A player's setup has no system compiler: it passes the
package's zig cc and, on Windows, its prebuilt C runtime, as for the game library.
Usage: uv run sm86/native/native_build.py [--cc CC] [--sanitize address,undefined] [--out FILE]
"""

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FLAGS = ["-std=c11", "-O2"]
EXPORTS = ("sm86_translate", "sm86_output_free")


def sources() -> list[Path]:
    return sorted(HERE.glob("*.c"))


def compile_library(cc: list[str], out: Path, crt: Path | None = None, flags: tuple[str, ...] = ()) -> None:
    """Every source into out. crt: the package's Windows C runtime (link.json, machine.crt_spec), linked by zig lld-link
    as the game library; None: cc links."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work, lib = Path(tmp), Path(tmp) / out.name
        if crt is None:
            pic = [] if os.name == "nt" else ["-fPIC"]
            cmd = [*cc, *FLAGS, *flags, *pic, "-shared", *map(str, sources()), "-o", str(lib)]
            subprocess.run(cmd, check=True)
        else:
            sys.path.insert(0, str(ROOT / "tools/prepare"))
            import fastcc  # noqa: PLC0415
            from machine import lld_link  # noqa: PLC0415

            objs = [work / f"{s.stem}.o" for s in sources()]
            package = crt.resolve().parents[2]
            with ThreadPoolExecutor(os.cpu_count()) as pool:
                list(pool.map(lambda so: fastcc.compile_c(cc, package, work, [*FLAGS, *flags], *so),
                              zip(sources(), objs, strict=True)))  # fmt: skip
            exports = [f"-EXPORT:{name}" for name in EXPORTS]
            link = lld_link(cc[0], crt, lib, [str(o) for o in objs], *exports, f"-IMPLIB:{work / 'sm86.lib'}")
            subprocess.run(link, check=True)
        os.replace(lib, out)


def library(cc: list[str], folder: Path, crt: Path | None = None) -> Path:
    """The library of these sources and this compiler in folder, compiled if it is not there yet."""
    h = hashlib.sha256(repr((cc, FLAGS, sys.platform)).encode())
    for f in [*sources(), *sorted(HERE.glob("*.h"))]:
        h.update(f.read_bytes())
    lib = folder / f"sm86-{h.hexdigest()[:16]}.{'dll' if os.name == 'nt' else 'so'}"
    if not lib.is_file():
        compile_library(cc, lib, crt)
    return lib


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cc", default=os.environ.get("CC", "cc"), help="compiler command, or a JSON list")
    ap.add_argument("--sanitize", default="")
    ap.add_argument("--out", type=Path, help="this file instead of build/sm86/native/sm86-<key>")
    args = ap.parse_args()
    cc = json.loads(args.cc) if args.cc.startswith("[") else shlex.split(args.cc)
    if args.out or args.sanitize:
        out = args.out or ROOT / "build/sm86/native/libsm86-san.so"
        flags = ("-Wall", "-Wextra", "-Werror")
        if args.sanitize:
            flags += ("-g", f"-fsanitize={args.sanitize}", "-fno-omit-frame-pointer")
        compile_library(cc, out, flags=flags)
    else:
        out = library(cc, ROOT / "build/sm86/native")
    print(out)


if __name__ == "__main__":
    main()
