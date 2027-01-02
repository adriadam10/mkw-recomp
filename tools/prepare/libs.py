"""Optional third-party libraries (DLSS, FSR 3.1, XeSS, RenHDrum) fetched from their official sources when the player
turns their option on, each checked against the size and sha256 pinned in libs.tsv and put beside the program; and the
community's gamepad mappings (SDL_GameControllerDB, zlib), which prepare.py fetches at every setup (refresh).

Why: players had to find these files and copy them by hand, and kept asking how (Discord, #788, #803). None of them is
in our package: NVIDIA's DLSS licence forbids distributing its files on their own, so each player's launcher downloads
them from NVIDIA's, AMD's, Intel's or RenHDrum's own release. A file already there is kept, whatever its version: a
player may have put a newer DLSS there on purpose. Only a file we pinned before and the runtime refuses now
(SUPERSEDED) counts as absent, and prepare.py fetches its successor at the setup after an update (renew). The gamepad
mappings are ours to update: refresh fetches them again when the pin changes. SDL knows no mapping for many controllers
that arrive as plain joysticks (an 8BitDo Ultimate 2dc8:3012 and a Legion Go S in RecompLauncher's reviews, a GameSir
in #1187), and the community's file has most of them.

Output: one event per line on stdout, as prepare.py's:
  missing  "need <feature> <file> <bytes>" for each absent file, then "done"
  fetch    "progress <done> <total>" (bytes of all the files fetched), "ready <file>" each, then "done"
  any      "error <command> <message>"
Exit codes: 0 done, 1 failed.

Usage: python -I libs.py missing --features dlss,fsr3 --dir DIR [--os linux|windows]
       python -I libs.py fetch --features dlss,fsr3 --dir DIR [--os linux|windows]
Features: dlss, dlssg, fsr3, fsr3fg, xess, renhdrum, gamepads (the rows of libs.tsv for that system; none is no error).
"""

import argparse
import csv
import hashlib
import http.client
import platform
import sys
import time
import urllib.request
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from certs import FETCH_TIMEOUT, emit, ssl_context  # noqa: E402

TABLE = Path(__file__).resolve().with_name("libs.tsv")
# sha256 of files an earlier libs.tsv put beside the program that this version's runtime does not load any more
SUPERSEDED = {  # sha256: bytes (only a file of that size is read)
    "c6859c17ad0f9f689ffa00028ab0066454d199c25a98e3fb68f136d1d0049669": 823808,  # renhdrum.dll 0.5.0: the bridge wants >= 0.9.3
    "4961f1d3d03e64c74fbb0905c4b96c677b0744475defee9678a7007993885bfc": 2088960,  # renhdrum.dll 0.9.1
    "463a5c9b4d1b791854e0681dcde3af4078f2801723b23c393d7208d31de8667b": 2091520,  # renhdrum.dll 0.9.2
}


class Lib(NamedTuple):
    feature: str
    os: str
    file: str
    size: int
    sha256: str
    url: str


def table() -> list[Lib]:
    with TABLE.open(encoding="utf-8", newline="") as f:
        return [
            Lib(r["feature"], r["os"], r["file"], int(r["bytes"]), r["sha256"], r["url"])
            for r in csv.DictReader(f, delimiter="\t")
        ]


def wanted(features: str, os_name: str) -> list[Lib]:
    names = {x for x in features.split(",") if x}
    known = {lib.feature for lib in table()}
    if unknown := names - known:
        raise ValueError(f"unknown feature {', '.join(sorted(unknown))} (known: {', '.join(sorted(known))})")
    return [lib for lib in table() if lib.feature in names and lib.os == os_name]


def superseded(f: Path) -> bool:
    """Whether f is a library of ours from before that the runtime refuses now."""
    if not f.is_file() or f.stat().st_size not in SUPERSEDED.values():
        return False
    return hashlib.sha256(f.read_bytes()).hexdigest() in SUPERSEDED


def absent(args: argparse.Namespace) -> list[Lib]:
    return [
        lib
        for lib in wanted(args.features, args.os)
        if not (args.dir / lib.file).is_file() or superseded(args.dir / lib.file)
    ]


def missing(args: argparse.Namespace) -> None:
    for lib in absent(args):
        emit("need", lib.feature, lib.file, lib.size)
    emit("done")


def download(lib: Lib, dest: Path, done: int, total: int, retries: int = 3, quiet: bool = False) -> int:
    """lib into dest through a .part file renamed only once its size and sha256 match; returns done + its bytes.
    quiet: no events (prepare.py's stdout is the start screen's, which reads its own progress lines there)."""
    part = dest / (lib.file + ".part")
    step = max(1, total // 200)
    req = urllib.request.Request(lib.url, headers={"User-Agent": "mkw-recomp-launcher"})
    for attempt in range(retries):
        h, got = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT, context=ssl_context()) as r, part.open("wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    h.update(chunk)
                    if not quiet and (done + got) // step != (done + got + len(chunk)) // step:
                        emit("progress", done + got + len(chunk), total)
                    got += len(chunk)
                    if got > lib.size:
                        break
            break
        except (OSError, http.client.HTTPException):
            with suppress(OSError):
                part.unlink(missing_ok=True)
            if attempt + 1 == retries:
                raise
            time.sleep(1)
    if got != lib.size or h.hexdigest() != lib.sha256:
        part.unlink()
        raise ValueError(f"{lib.file} came damaged ({got} of {lib.size} bytes or another sha256): try again")
    part.replace(dest / lib.file)
    if not quiet:
        emit("ready", lib.file)
    return done + got


def refresh(feature: str, dest: Path, os_name: str) -> list[str]:
    """feature's files in dest as libs.tsv pins them: an absent one, or one of another sha256 (an older pin), fetched
    again without events; the names fetched."""
    got = []
    for lib in wanted(feature, os_name):
        f = dest / lib.file
        if f.is_file() and f.stat().st_size == lib.size and hashlib.sha256(f.read_bytes()).hexdigest() == lib.sha256:
            continue
        dest.mkdir(parents=True, exist_ok=True)
        download(lib, dest, 0, lib.size, quiet=True)
        got.append(lib.file)
    return got


def renew(feature: str, dest: Path, os_name: str) -> list[str]:
    """feature's superseded files in dest fetched again as libs.tsv pins them, without events; the names fetched. One
    that is absent stays absent: the player never turned the option on."""
    old = [lib for lib in wanted(feature, os_name) if superseded(dest / lib.file)]
    for lib in old:
        download(lib, dest, 0, lib.size, quiet=True)
    return [lib.file for lib in old]


def fetch(args: argparse.Namespace) -> None:
    libs = absent(args)
    args.dir.mkdir(parents=True, exist_ok=True)
    total, done = sum(lib.size for lib in libs), 0
    for lib in libs:
        done = download(lib, args.dir, done, total)
    emit("done")


def this_os() -> str:
    return "windows" if platform.system() == "Windows" else "linux"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("missing", "fetch"):
        p = sub.add_parser(name)
        p.add_argument("--features", required=True)
        p.add_argument("--dir", type=Path, required=True)
        p.add_argument("--os", choices=("linux", "windows"), default=this_os())
    args = ap.parse_args()
    try:
        {"missing": missing, "fetch": fetch}[args.cmd](args)
    except (OSError, ValueError, http.client.HTTPException) as e:
        emit("error", args.cmd, str(e).replace("\n", " "))
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # the launcher reads events as UTF-8
    sys.exit(main())
