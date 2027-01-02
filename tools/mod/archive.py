"""Unpack an archive a player picked (.zip, .rar or .7z), with limits and no name outside the destination.

Why: the Mods page imports mods (import.py) and the saved games published as mods (tools/prepare/saves.py, #1537) from
the same downloads; what refuses a zip bomb or a name with .. has to be the same code for both.

Usage: imported. unpack(archive, folder) returns None, or (code, detail) with import.py's codes: big, layout, unpack.
"""

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

# An archive that unpacks to more is refused (a zip bomb, or not a mod): the largest MKW mods are a few hundred MB
MAX_BYTES, MAX_FILES = 4 << 30, 50_000


def tar_tool():
    """bsdtar (libarchive), which reads rar and 7z: Windows ships it as System32/tar.exe, Linux distributions as bsdtar.
    Not the first "tar" on PATH on Windows: Git's or MSYS2's usr/bin there is GNU tar, which takes "C:\\..." for a
    remote host ("Cannot connect to C: resolve failed") and reads no rar or 7z."""
    if found := shutil.which("bsdtar"):
        return found
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    if os.name == "nt" and system.is_file():
        return str(system)
    return shutil.which("tar")


def unpack(archive, dst):
    """The archive into dst, refusing absolute or .. names and anything past MAX_BYTES / MAX_FILES. Returns an error
    (code, detail) or None."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():  # some Windows tools write \ where the format asks for /: one odd name on Linux
                i.filename = i.filename.replace("\\", "/")
            infos = [i for i in z.infolist() if not i.is_dir()]
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
                return "big", f"{len(infos)} files, {sum(i.file_size for i in infos) >> 20} MiB"
            for i in infos:
                if os.path.isabs(i.filename) or ".." in Path(i.filename).parts:
                    return "layout", f"unsafe name {i.filename}"
            z.extractall(dst, infos)
        return None
    tar = tar_tool()
    if not tar:
        return "unpack", "no tar to read this archive"
    listing = subprocess.run([tar, "-tf", archive], capture_output=True, text=True, errors="replace")
    if listing.returncode:
        return "unpack", (listing.stderr.strip().splitlines() or ["not an archive tar reads"])[-1]
    names = [n for n in listing.stdout.splitlines() if n and not n.endswith("/")]
    if len(names) > MAX_FILES:
        return "big", f"{len(names)} files"
    if any(os.path.isabs(n) or ".." in Path(n).parts for n in names):
        return "layout", "unsafe names"
    if subprocess.run([tar, "-xf", archive, "-C", dst], capture_output=True).returncode:
        return "unpack", "tar could not unpack it"
    if any(p.is_symlink() for p in Path(dst).rglob("*")):
        return "layout", "the archive holds links"
    if sum(p.stat().st_size for p in Path(dst).rglob("*") if p.is_file() and not p.is_symlink()) > MAX_BYTES:
        return "big", "over the size limit"
    return None
