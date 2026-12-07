#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["PySquashfsImage==0.9.0", "zstandard"]
# ///
"""Names the function behind `MODULE.dll+0xOFFSET` (or Linux's `mkw+0xOFFSET`) in a player's crash line, from that
release's own file.

Why: #1004 (01/12/2026) crashed at `SDL3.dll+0x1d9de5`. Our SDL3.dll ships without symbols and the one built locally
is not byte-identical, so the 220 MB release zip was downloaded to disassemble one function by hand. This reads only
the zip's directory and that member from GitHub (HTTP range requests, a few MB), keeps it in
scratchpad/symbolize/<version>/, and prints the nearest exported symbol and the instructions around the address
(llvm-objdump; exports only, so a static function shows as the export before it plus an offset).
A Linux module (`mkw`, `libSDL3.so.0`; #1068 on 07/12/2026 faulted in memcpy called from `mkw+0x5bac6e`) comes from the
x86_64 AppImage: squashfs has no index readable by ranges, so the whole asset (~240 MB) is downloaded once into the same
cache and the member read from the image after the AppImage's ELF runtime.

Usage: uv run tools/github/symbolize.py v0.1.20 SDL3.dll+0x1d9de5 [--asset windows-x64.zip] [--before 0x80]
       [--repo OWNER/REPO]
       uv run tools/github/symbolize.py v0.1.23 mkw+0x5bac6e   (--asset x86_64-noavx2.AppImage for that package)
"""

from __future__ import annotations

import argparse
import io
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/github"))
import ghapi  # noqa: E402

CACHE = ROOT / "scratchpad/symbolize"


class HttpRange(io.RawIOBase):
    """A read-only, seekable view of a URL through Range requests: zipfile reads only what it needs."""

    def __init__(self, url: str) -> None:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=30) as r:
            self.url, self.size = r.url, int(r.headers["Content-Length"])
        self.pos = 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def read(self, n: int = -1) -> bytes:
        end = self.size if n < 0 else min(self.size, self.pos + n)
        if end <= self.pos:
            return b""
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end - 1}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        self.pos += len(data)
        return data

    def readinto(self, buffer) -> int:  # noqa: ANN001  (io's Buffer)
        view = memoryview(buffer).cast("B")
        data = self.read(len(view))
        view[: len(data)] = data
        return len(data)


def elf_end(path: Path) -> int:
    """Where the squashfs image starts in an AppImage: the end of its ELF runtime's section headers."""
    with open(path, "rb") as f:
        h = f.read(64)
    if h[:4] != b"\x7fELF" or h[4] != 2:
        sys.exit(f"symbolize: {path.name} is not a 64-bit ELF AppImage")
    (shoff,) = struct.unpack_from("<Q", h, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", h, 0x3A)
    return shoff + shentsize * shnum


def appimage_member(asset: dict, version: str, module: str, dst: Path) -> None:
    from PySquashfsImage import SquashFsImage

    img = CACHE / version / asset["name"]
    if not img.exists():
        img.parent.mkdir(parents=True, exist_ok=True)
        part = img.with_name(img.name + ".part")
        with urllib.request.urlopen(asset["browser_download_url"], timeout=60) as r, open(part, "wb") as out:
            shutil.copyfileobj(r, out, 1 << 20)
        part.replace(img)
    with SquashFsImage.from_file(str(img), offset=elf_end(img)) as fs:
        found = next((e for e in fs if e.is_file and e.name == module), None)
        if not found:
            sys.exit(f"symbolize: no {module} in {asset['name']}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(found.read_bytes())


def module_file(repo: str, version: str, asset_suffix: str, module: str) -> Path:
    dst = CACHE / version / module
    if dst.exists():
        return dst
    assets = ghapi.api(f"repos/{repo}/releases/tags/{version}")["assets"]
    asset = next((a for a in assets if a["name"].endswith(asset_suffix)), None)
    if not asset:
        sys.exit(f"symbolize: {version} has no asset ending in {asset_suffix}")
    if asset["name"].endswith(".AppImage"):
        appimage_member(asset, version, module, dst)
        return dst
    with zipfile.ZipFile(HttpRange(asset["browser_download_url"])) as z:
        member = next((n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == module.lower()), None)
        if not member:
            if module.lower().startswith("mkwgame"):  # 07/12/2026: a player's FATAL in mkwgame+0x98f5ff4
                sys.exit(
                    "symbolize: mkwgame is built on the player's PC from their copy, so no release holds it: "
                    'use the FATAL\'s "in lifted function f_… = main+0x…" line instead'
                )
            sys.exit(f"symbolize: no {module} in {asset['name']}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with z.open(member) as src, open(dst, "wb") as out:
            shutil.copyfileobj(src, out)
    return dst


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("version", help="the release tag, e.g. v0.1.20")
    ap.add_argument("where", help="MODULE+0xOFFSET as the crash line prints it")
    ap.add_argument("--asset", help="the release asset's name ending (default: windows-x64.zip for a .dll or .exe, "
                    "x86_64.AppImage otherwise)")  # fmt: skip
    ap.add_argument("--before", default="0x80", help="bytes disassembled before the address")
    ap.add_argument("--repo", default="adriadam10/mkw-recomp")
    args = ap.parse_args()
    m = re.fullmatch(r"(.+)\+0x([0-9a-fA-F]+)", args.where)
    if not m:
        sys.exit("symbolize: give MODULE+0xOFFSET, e.g. SDL3.dll+0x1d9de5")
    module, off = m.group(1), int(m.group(2), 16)
    if not shutil.which("llvm-objdump"):
        sys.exit("symbolize: llvm-objdump not found (pacman -S llvm)")
    asset = args.asset or ("windows-x64.zip" if module.lower().endswith((".dll", ".exe")) else "x86_64.AppImage")
    f = module_file(args.repo, args.version, asset, module)
    with open(f, "rb") as fh:
        elf = fh.read(4) == b"\x7fELF"
    head = subprocess.run(["llvm-objdump", "-p", str(f)], capture_output=True, text=True, check=True).stdout
    if elf:  # the crash line's offset is from the module's load address: its first LOAD (0x200000 for mkw, 0 if PIE)
        loads = re.findall(r"LOAD off\s+0x[0-9a-fA-F]+ vaddr 0x([0-9a-fA-F]+)", head)
        base = min(int(v, 16) for v in loads) if loads else 0
    else:
        found = re.search(r"ImageBase\s+([0-9a-fA-F]+)", head)
        if not found:
            sys.exit(f"symbolize: {f.name} is not a PE file (no ImageBase)")
        base = int(found.group(1), 16)
    addr = base + off
    start, stop = addr - int(args.before, 16), addr + 0x20
    dis = subprocess.run(
        [
            "llvm-objdump",
            "-d",
            "--no-show-raw-insn",
            f"--start-address={start:#x}",
            f"--stop-address={stop:#x}",
            str(f),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    want = f"{addr:x}:"
    for line in dis.splitlines():
        if line.strip().startswith(want):
            line = f"{line}    <== {args.where}"
        if line.strip() and not line.startswith(str(f)) and "file format" not in line:
            print(line)
    print(f"symbolize: {f.relative_to(ROOT)}, image base {base:#x}, address {addr:#x}", file=sys.stderr)


if __name__ == "__main__":
    main()
