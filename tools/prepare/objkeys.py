"""The keys of the game code's objects: which of an earlier setup's are as good as compiling again, told from the
record of each chunk (recomp/reuse.py) and the object's stamp, without the chunk's C.

Why apart from gamecode.py, which compiles: gen.py is told these chunks before it runs (prepare.py's generate step) and
leaves their C out. Until 02/01/2027 every update wrote all ~390 chunks, 1 GB, to compile a few.

A stamp is "<digest of the C, the flags and the compiler> <the id of runtime/cpu's headers>" (headerdeps.py). Not run
on its own.
"""

import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository, or the package's setup/src
sys.path[:0] = [str(ROOT / "tools/build"), str(ROOT / "recomp"), str(Path(__file__).resolve().parent)]
import build
import headerdeps

# Raised when a new profile is worth every player compiling the whole game again (a measured gain): object_key
PROFILE_EPOCH = b"profile 1"
# 0.1.30, the last release whose stamps held its headers', its profile's and its C's bytes: what it was compiled under,
# so the update from it keeps the chunks that did not change (213 of 396 to main on 02/01/2027).
OLD_HEADERS = Path(__file__).resolve().parent / "headers-0.1.30.json.zst"
OLD_PROFILES = {
    "mkw-100": "052a2a7f6db5095041c8a1dcc03d6f11c78b93a7308014a14b72b96cdeaaf546",
    "mkw-180": "19cf2c3457be28b852209611510bd72340c2ff2b60d9d108479a559615b15306",
    "mkw-190": "7f836a7f5627d8107f39c1b4a98918bbaab81f5bd6f509a5ef581e187b1e82e7",
}


class Keys:
    """The stamps of this package's chunks. flags: the chunks'; profile: the trained one, None without it."""

    def __init__(self, cc: list[str], flags: list[str], gen: Path, obj: Path, v2: bool, profile: Path | None) -> None:
        cpu = ROOT / "runtime/cpu"
        extra = [build.FMA_VEC] if v2 else []
        self.cc, self.flags, self.gen = cc, [*flags, f"-I{cpu}"], gen
        self.headers = headerdeps.Headers(cc, flags, cpu, obj)
        # without the headers' definitions (the compiler did not give them), their bytes
        self.base = common_key(cc, extra if self.headers.id else sorted(cpu.rglob("*.h")) + extra)
        self.first = None  # 0.1.30's headers, when objects stamped by it (or before) are here
        stamps = [p for p in obj.glob("*.key") if p.stem != "modules"]
        if self.headers.id and any(" " not in p.read_text() for p in stamps):
            folder = old_headers(obj)
            self.first = headerdeps.Headers(cc, flags, folder, obj)
            self.first_base = common_key(cc, sorted(folder.glob("*.h")))
            self.first_profile = bytes.fromhex(OLD_PROFILES.get(profile.name.partition(".")[0], "")) if profile else b""

    def key(self, c: str) -> str:
        """The stamp of the chunk whose C has this SHA-256."""
        key = object_key(self.base, c.encode(), self.flags, self.gen)
        return f"{key} {self.headers.id}" if self.headers.id else key

    def good(self, out: Path, record: dict, text: Callable[[], bytes] | None = None) -> bool:
        """Whether the object is what compiling that chunk would give. text: its C, for a stamp of 0.1.30."""
        stamp = out.with_suffix(".key")
        if not (out.is_file() and stamp.is_file()):
            return False
        had, key = stamp.read_text(), self.key(record["c"])
        if had == key:
            return True
        if self.first and text and " " not in had:
            if had != object_key(self.first_base, text(), self.flags, self.gen, self.first_profile):
                return False
            had = f"{key.partition(' ')[0]} {self.first.id}"  # its stamp, as it is written now
        return still_good(had, key, self.headers, record["names"])


def still_good(had: str, key: str, headers: headerdeps.Headers, names: list[str]) -> bool:
    """Whether an object whose stamp differs from key only in the headers' id names nothing that changed in them."""
    (old, _, old_id), (new, _, _) = had.partition(" "), key.partition(" ")
    if old != new or not old_id or (changed := headers.changed(old_id)) is None:
        return False
    return changed.isdisjoint(names)


def old_headers(obj: Path) -> Path:
    """0.1.30's runtime/cpu headers as a folder."""
    from compression import zstd  # noqa: PLC0415 - Python 3.14: the package's

    folder = obj / "headers-0.1.30/cpu"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in json.loads(zstd.decompress(OLD_HEADERS.read_bytes())).items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return folder


def compiler_id(cc: list[str]) -> str:
    """The compiler as far as its objects go: its version and its arguments, without the paths. `--version` also prints
    InstalledDir (the package's folder: the AppImage mounts it at a new /tmp/.mount_* each start) and, for zig, a
    Target with the host's kernel and glibc: in the key, every update on Linux compiled all ~360 chunks again
    (18/11/2026: the update from 0.1.13 to main, with 357 of its 358 chunks' C unchanged)."""
    out = subprocess.run(
        [*cc, "--version"], capture_output=True, encoding="utf-8", errors="replace", check=False
    ).stdout
    keep = [ln for ln in out.splitlines() if not ln.startswith(("InstalledDir:", "Target:"))]
    return "\n".join([*keep, *cc[1:]])


def common_key(cc: list[str], headers: list[Path]) -> str:
    """What an object depends on besides its own C and flags: the compiler and these headers."""
    h = hashlib.sha256(compiler_id(cc).encode())
    for p in headers:
        h.update(p.relative_to(p.parents[1]).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


def object_key(base: str, c: bytes, flags: list[str], gen: Path, profile: bytes = PROFILE_EPOCH) -> str:
    """An object is reused while this matches: kept across setups (cleanup leaves obj/), an update that changes a few
    functions (a patch in patches-mkw.txt) compiles their chunks only, not all ~360 (8 min Linux, 12 Windows,
    11/11/2026). Paths leave the key: the AppImage mounts the package at a new /tmp/.mount_* each run.
    c: what stands for the C, its SHA-256 (up to 0.1.30, the text itself).
    The trained profile is in it as PROFILE_EPOCH, not by its content: it only says which code is hot, so an object of
    an earlier one is as right, and a profile trained again (0.1.30's) compiled every chunk of every player's 1.9.0.
    profile: what stands for it instead (the keys up to 0.1.30 held its SHA-256)."""
    h = hashlib.sha256(base.encode())
    for f in flags:
        if f.startswith("-fprofile-instr-use="):  # never where this setup unpacked it
            h.update(profile)
            continue
        h.update(f.replace(str(ROOT), "<src>").replace(str(gen), "<gen>").encode() + b"\0")
    h.update(c)
    return h.hexdigest()
