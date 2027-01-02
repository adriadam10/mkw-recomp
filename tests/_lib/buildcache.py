"""What the tests compile, kept in build/test-cache between runs; and the pytest plugin (`-p buildcache` in pyproject.toml)
that drops at a run's end what no run has used for a week.

Why: some 400 tests cut a piece of the runtime out and build it with a harness (srccut.py), and nearly every run builds the
same programs again: in the CI, where a push changes a few files, they were most of the two minutes on Linux and four on
Windows (02/01/2027). The UI tests' objects were kept already (ui/uibuild.py); the parts both need are here.

A built file is taken again when the compiler, its arguments and the texts given are the same and every file the compiler
read for it (its -MD list, the system's headers too) has the same bytes. As with ccache, a new header that would now be
found before one of those, or that a __has_include asks for, is not noticed: delete build/test-cache after moving headers.

Not run on its own. A test that builds with srccut.build or uibuild has it already; one with a command of its own calls
build(cmd, out, tmp), or compiled() for the result of the command.
"""

from __future__ import annotations

from collections.abc import Callable
import functools
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "build/test-cache"
PROGRAMS = CACHE / "programs"
UNUSED_DAYS = 7
TEMP = os.path.realpath(tempfile.gettempdir())  # as pytest gives tmp_path: no 8.3 name on Windows
DONE: list[tuple[str, float, str]] = []  # every build of this process: "taken", "built" or "not kept", seconds, whose
SOURCES = (".c", ".cc", ".cpp", ".s", ".S")
BUILT = (*SOURCES, ".o", ".obj", ".a", ".lib")  # the files an argument names


@functools.cache
def _version(compiler: tuple[str, ...], path: str) -> bytes:
    return subprocess.run([*compiler, "--version"], capture_output=True, timeout=120).stdout


def version(compiler: list[str]) -> bytes:
    """The compiler's --version, asked once a process and PATH (not once an environment: pytest changes
    PYTEST_CURRENT_TEST every test, and it was asked 725 times a run)."""
    return _version(tuple(compiler), os.environ.get("PATH", ""))


def deps(depfile: Path) -> list[str]:
    """The files of a make rule written by -MMD or -MD (`obj: a.cpp b.h \\` lines, spaces in names escaped)."""
    text = depfile.read_text(encoding="utf-8").replace("\\\r\n", " ").replace("\\\n", " ")
    body = text.split(": ", 1)[1] if ": " in text else ""
    return [p.replace("\0", " ") for p in body.replace("\\ ", "\0").split()]


@functools.cache
def _file_digest(path: str, mtime_ns: int, size: int) -> bytes:
    return hashlib.sha256(Path(path).read_bytes()).digest()


def digest(files: list[str], here: str = "") -> str | None:
    """One digest of the files' names and bytes, each read once a process while it does not change; None without one.
    A name that starts with @ is in the folder `here`."""
    h = hashlib.sha256()
    for f in files:
        try:
            path = here + f[1:] if f.startswith("@") else f
            st = os.stat(path)
            h.update(f.encode() + b"\0" + _file_digest(path, st.st_mtime_ns, st.st_size))
        except OSError:
            return None
    return h.hexdigest()


def _test() -> str:
    return os.environ.get("PYTEST_CURRENT_TEST", "?").split(" ")[0]


def note(how: str, since: float, what: str = "") -> None:
    """A build for the run's last line: how ("taken", "built", "not kept"), from when, and whose (this test's by default)."""
    DONE.append((how, time.monotonic() - since, what or _test()))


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


def _read(cmd: list[str], sources: list[str], dep: Path) -> tuple[list[str], str]:
    """Every file the compiler read for the sources: its -MD list, or a pass of the preprocessor for several (the list of a
    command with more than one source holds only the last's). Then why not, if it cannot be told."""
    if not dep.is_file():
        alone = [a for a in cmd if a != "-Werror" and not a.startswith("-l")]  # a library unused here is no error
        r = subprocess.run([*alone, "-M"], capture_output=True, text=True, timeout=300)
        rules = r.stdout.replace("\\\r\n", " ").replace("\\\n", " ").splitlines()
        if r.returncode or len(rules) < len(sources):
            return [], f"-M ended with {r.returncode} and {len(rules)} rules of {len(sources)}: {r.stderr[-300:]}"
        dep.write_text("all: " + " ".join(x.split(": ", 1)[1] for x in rules if ": " in x), encoding="utf-8")
    return deps(dep), ""


def compiled(
    cmd: list[str | Path],
    out: Path,
    tmp: Path,
    texts: dict[str, str] | None = None,
    run: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Runs cmd (the compiler and its arguments, without the -o) for out, or takes what an equal call built, its warnings
    too. tmp: the test's own folder, whose path may differ between runs: a file there counts by its name in it and its
    bytes. texts: more of the key (the cuts a harness includes, so two tests with one harness keep a program each).
    run: how to run it (probe_build.py's guard). Not kept: a program whose sources name tmp, and one that fails."""
    args, here, start = [str(a) for a in cmd], str(tmp), time.monotonic()
    full = [*args, "-o", str(out)]

    def go() -> subprocess.CompletedProcess[str]:
        r = (run or _run)(full)
        note("not kept", start)
        return r

    files = [a for a in args[1:] if not a.startswith("-") and a.endswith(BUILT)]
    sources = [f for f in files if f.endswith(SOURCES)]
    named = [a.replace(here, "@") for a in args]
    if any(TEMP in a for a in named):  # another temporary folder: no run would find it again
        return go()
    h = hashlib.sha256(version(args[:1]) + "\0".join(named).encode())
    try:
        for f in files:
            own = Path(f).read_bytes() if f.startswith(here) or f not in sources else b""
            if f in sources and here.encode() in own:
                return go()
            h.update(b"\0" + hashlib.sha256(own).digest())
    except OSError:
        return go()  # the compiler says what is missing
    for name, text in sorted((texts or {}).items()):
        if here in text:
            return go()
        h.update(f"\0{name}\0{text}".encode())
    key = h.hexdigest()[:40]
    kept, record = PROGRAMS / f"{key}.exe", PROGRAMS / f"{key}.json"
    try:
        facts = json.loads(record.read_text(encoding="utf-8"))
        if facts["digest"] and digest(facts["deps"], here) == facts["digest"]:
            shutil.copy2(kept, out)
            used(kept, record)
            note("taken", start)
            return subprocess.CompletedProcess(full, 0, "", facts["log"])
    except (OSError, ValueError, KeyError):
        pass
    dep = out.with_name(out.name + ".d")
    dep.unlink(missing_ok=True)
    if len(sources) == 1:
        full += ["-MD", "-MF", str(dep)]
    r = (run or _run)(full)
    if r.returncode or not out.is_file():
        note("built", start)
        return r
    read, why = _read(args, sources, dep) if sources else ([], "")
    names = [f"@{f[len(here):]}" if f.startswith(here) else f for f in read]
    if not why and not (sum_ := digest(names, here)):
        why = "cannot read " + next((f for f in read if not os.path.isfile(f)), "one of its files")
    if why:  # said in the run's list: it is compiled again every time
        note("not kept", start, f"{_test()}: {why}")
        return r
    note("built", start)
    PROGRAMS.mkdir(parents=True, exist_ok=True)
    part = PROGRAMS / f"{key}.{os.getpid()}.part"
    shutil.copy2(out, part)
    put(part, kept, record, {"deps": names, "digest": sum_, "log": r.stderr or ""})
    return r


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def build(cmd: list[str | Path], out: Path, tmp: Path | None = None, texts: dict[str, str] | None = None) -> Path:
    """compiled(), for a test that only wants the program (tmp: its folder, out's by default): a build that fails is the
    test's error, with what it printed. With another compiler (SRCCUT_CC: affected.py's gcc pass, which checks behaviour)
    a warning is no error, and a program with the clang-only runtime/cpu/simd_fp.h is skipped."""
    other = str(cmd[0]) == os.environ.get("SRCCUT_CC")
    r = compiled([a for a in cmd if a != "-Werror"] if other else cmd, out, tmp or out.parent, texts)
    if r.returncode and other and "runtime/cpu/simd_fp.h" in r.stderr.replace("\\", "/"):
        pytest.skip("runtime/cpu/simd_fp.h builds with clang only (__builtin_elementwise_*)")
    assert r.returncode == 0, "build failed:\n" + r.stderr[-3000:]
    return out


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


def report(done: list[tuple[str, float, str]], most: int = 0) -> str:
    """The run's line: how many builds of each kind and their seconds; then the `most` slowest that were compiled."""
    kinds = [(how, [s for h, s, _ in done if h == how]) for how in ("taken", "built", "not kept")]
    line = "what the tests compile: " + ", ".join(f"{len(s)} {how} ({sum(s):.0f} s)" for how, s in kinds)
    slow = sorted((d for d in done if d[0] != "taken"), key=lambda d: -d[1])[:most]
    return "\n".join([line, *(f"  {secs:5.1f} s {how}: {what}" for how, secs, what in slow)])


def pytest_sessionfinish(session: pytest.Session) -> None:
    if hasattr(session.config, "workerinput"):
        session.config.workeroutput["buildcache"] = DONE
    else:
        _prune(time.time())


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node) -> None:  # noqa: ANN001 (pytest-xdist's)
    DONE.extend(getattr(node, "workeroutput", {}).get("buildcache", []))


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    if DONE:
        terminalreporter.write_line(report(DONE, 25 if os.environ.get("CI") else 0))
