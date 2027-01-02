"""What the tests compile, kept in build/test-cache between runs; and the pytest plugin (`-p buildcache` in pyproject.toml)
that drops at a run's end what no run has used for a week.

Why: some 400 tests cut a piece of the runtime out and build it with a harness (srccut.py), and nearly every run builds the
same programs again: in the CI, where a push changes a few files, they were most of the two minutes on Linux and four on
Windows (02/01/2027). The UI tests' objects were kept already (ui/uibuild.py); the parts both need are here.

A built file is taken again when the compiler, its arguments and the texts given are the same and every file the compiler
read for it (its -MD list, the system's headers too) has the same bytes. As with ccache, a new header that would now be
found before one of those, or that a __has_include asks for, is not noticed: delete build/test-cache after moving headers.

Not run on its own; program() is called by srccut.build.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "build/test-cache"
PROGRAMS = CACHE / "programs"
UNUSED_DAYS = 7
BUILT = (".c", ".cc", ".cpp", ".o", ".obj", ".a", ".lib", ".s", ".S")  # what an argument names beside the one source


@functools.cache
def _version(compiler: tuple[str, ...], env: tuple[tuple[str, str], ...]) -> bytes:
    return subprocess.run([*compiler, "--version"], capture_output=True, env=dict(env), timeout=120).stdout


def version(compiler: list[str], env: dict[str, str] | None = None) -> bytes:
    """The compiler's --version, asked once a process."""
    return _version(tuple(compiler), tuple(sorted((env or os.environ).items())))


def deps(depfile: Path) -> list[str]:
    """The files of a make rule written by -MMD or -MD (`obj: a.cpp b.h \\` lines, spaces in names escaped)."""
    text = depfile.read_text(encoding="utf-8").replace("\\\r\n", " ").replace("\\\n", " ")
    body = text.split(": ", 1)[1] if ": " in text else ""
    return [p.replace("\0", " ") for p in body.replace("\\ ", "\0").split()]


@functools.cache
def _file_digest(path: str, mtime_ns: int, size: int) -> bytes:
    return hashlib.sha256(Path(path).read_bytes()).digest()


def digest(files: list[str]) -> str | None:
    """One digest of the files' names and bytes, each read once a process while it does not change; None without one."""
    h = hashlib.sha256()
    for f in files:
        try:
            st = os.stat(f)
            h.update(f.encode() + b"\0" + _file_digest(f, st.st_mtime_ns, st.st_size))
        except OSError:
            return None
    return h.hexdigest()


def used(*files: Path) -> None:
    """Marks files as used by this run (_prune keeps them)."""
    for f in files:
        os.utime(f)


def put(built: Path, to: Path, record: Path, facts: dict) -> None:
    """built kept as `to` with its record: whole or absent, the file before its record (pytest-xdist's workers may build the
    same one at once)."""
    os.replace(built, to)
    tmp = record.with_suffix(f".{os.getpid()}.json")
    tmp.write_text(json.dumps(facts), encoding="utf-8")
    os.replace(tmp, record)


def program(cmd: list[str], tmp: Path, exe: Path, written: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Runs cmd (the compiler, its flags, tmp's main.c, no -o) for exe, or takes the program an equal call built.
    written: the files the call wrote in tmp, main.c among them. Not kept: a command with other sources or objects, one
    that puts tmp's path in the program, and a program that read a file of tmp the test wrote on its own."""
    here = str(tmp)
    plain = {here: "@", str(tmp / "main.c"): "@/main.c"}
    args = [plain.get(a, a) for a in cmd]
    full = [*cmd, "-o", str(exe)]
    if any(here in a or a.endswith(BUILT) and a != "@/main.c" for a in args[1:]) or any(here in t for t in written.values()):
        return subprocess.run(full, capture_output=True, text=True, timeout=300)
    texts = [part for item in sorted(written.items()) for part in item]
    key = hashlib.sha256(version(cmd[:1]) + "\0".join([*args, *texts]).encode()).hexdigest()[:40]
    kept, record = PROGRAMS / f"{key}.exe", PROGRAMS / f"{key}.json"
    try:
        facts = json.loads(record.read_text(encoding="utf-8"))
        if digest(facts["deps"]) == facts["digest"]:
            shutil.copy2(kept, exe)
            used(kept, record)
            return subprocess.CompletedProcess(full, 0, "", "")
    except (OSError, ValueError):
        pass
    dep = exe.with_suffix(".d")
    r = subprocess.run([*full, "-MD", "-MF", str(dep)], capture_output=True, text=True, timeout=300)
    if r.returncode or not dep.is_file():
        return r
    read = deps(dep)
    own = {f for f in read if Path(f).is_relative_to(tmp)}
    if {Path(f).relative_to(tmp).as_posix() for f in own} <= set(written):
        read = [f for f in read if f not in own]  # they are in the key
        PROGRAMS.mkdir(parents=True, exist_ok=True)
        part = PROGRAMS / f"{key}.{os.getpid()}.part"
        shutil.copy2(exe, part)
        put(part, kept, record, {"deps": read, "digest": digest(read)})
    return r


def _prune(now: float) -> int:
    """The programs and the UI's objects no run has used for UNUSED_DAYS, deleted; how many."""
    gone = 0
    for folder in (PROGRAMS, CACHE / "ui"):
        for f in folder.glob("*.*"):
            try:
                if f.is_file() and now - f.stat().st_mtime > UNUSED_DAYS * 86400:
                    f.unlink()
                    gone += 1
            except OSError:  # another run's, in use or gone
                continue
    return gone


def pytest_sessionfinish(session: pytest.Session) -> None:
    if not hasattr(session.config, "workerinput"):
        _prune(time.time())
