"""Build a UI test program: one object per source, compiled in parallel and kept in build/test-cache between runs.

Why: nine tests (the kit, the pages, the shell, the overlay, the rasteriser) each compiled ImGui's four .cpp files,
the harness and the kit again in one serial compiler call, and each carried its own copy of the compiler search, the
PNG recompression and the Windows flags (07/12/2026: ~100 lines repeated per test). An object is reused when the
compiler and its flags are the same and every file the compiler read for it (its -MMD list) has the same bytes, so a
run after a change compiles only what it touched; the warnings a compile printed are kept with its object and
returned on a hit too.

Usage: import uibuild
       common, log = uibuild.base(cxx)                       # ImGui, the harness and the kit
       mine, log2 = uibuild.compile_all(cxx, uibuild.CXXFLAGS, [page.cpp, test.cpp], [*uibuild.kit_includes(), ...])
       exe = uibuild.link(cxx, common + mine, work / "test_name")
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import zlib

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "build/test-cache/ui"
IMGUI = ROOT / "runtime/third_party/imgui"
HARNESS = ROOT / "tests/_lib/ui"
KIT = ROOT / "runtime/ui/kit"
STB = ROOT / "runtime/third_party/stb"
# Windows runners pair LLVM's clang with MSVC's STL and CRT: the STL may demand a newer Clang than the image installs
# (STL1000 on MSVC 14.52) and the CRT deprecates fopen, strcpy and getenv, warnings the build must not have.
WINDOWS = (
    ["-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH", "-D_CRT_SECURE_NO_WARNINGS", "-D_CRT_NONSTDC_NO_DEPRECATE"]
    if os.name == "nt"
    else []
)
# -ffp-contract=off: no fused multiply-add, so the same bytes on every compiler and CPU (the golden images).
CXXFLAGS = ["-std=c++17", "-O1", "-ffp-contract=off", "-Wall", "-Wextra", *WINDOWS]
CFLAGS = ["-std=gnu11", "-O1", "-D_GNU_SOURCE", "-Wall", "-Wextra", *WINDOWS]


def no_sdl() -> Path:
    """A folder with an #error as SDL3/SDL.h, first on the include path: a PC with SDL installed fails as CI, which has
    none, does (home.cpp took it through ui/launcher/mods.h, which did not use it, 02/01/2027)."""
    top = CACHE / "no_sdl"
    header, text = top / "SDL3/SDL.h", '#error "the UI tests are built without SDL: see who includes SDL3/SDL.h"\n'
    if not header.exists() or header.read_text(encoding="utf-8") != text:
        header.parent.mkdir(parents=True, exist_ok=True)
        header.write_text(text, encoding="utf-8")
    return top


def kit_includes() -> list[Path]:
    return [no_sdl(), IMGUI, HARNESS, *(p for p in [KIT, *sorted(KIT.rglob("*"))] if p.is_dir()), STB]


def harness() -> list[Path]:
    """ImGui's four .cpp files, the rasteriser and the golden check: every UI test's base."""
    imgui = [IMGUI / f for f in ("imgui.cpp", "imgui_draw.cpp", "imgui_tables.cpp", "imgui_widgets.cpp")]
    return [*imgui, HARNESS / "raster.cpp", HARNESS / "golden.cpp"]


def kit() -> list[Path]:
    """The UI kit's sources, on the harness in every test of the native UI."""
    return sorted(KIT.rglob("*.cpp"))


def base(cxx: list[str]) -> tuple[list[Path], str]:
    """The harness's and the kit's objects, built once with the same flags and folders for every UI test."""
    return compile_all(cxx, CXXFLAGS, [*harness(), *kit()], kit_includes())


def _split(var: str) -> list[str] | None:
    return shlex.split(os.environ[var], posix=os.name != "nt") if os.environ.get(var) else None


def find_cxx() -> list[str] | None:
    """The C++ compiler command: $CXX, clang++, g++, then zig c++ (MKW_ZIG or zig on PATH)."""
    if cxx := _split("CXX"):
        return cxx
    for name in ("clang++", "g++"):
        if shutil.which(name):
            return [name]
    zig = os.environ.get("MKW_ZIG") or shutil.which("zig")
    return [zig, "c++"] if zig else None


def find_cc() -> list[str] | None:
    """The C compiler command, the C++ one's pair: $CC, clang, gcc, then zig cc."""
    if cc := _split("CC"):
        return cc
    for name in ("clang", "gcc"):
        if shutil.which(name):
            return [name]
    zig = os.environ.get("MKW_ZIG") or shutil.which("zig")
    return [zig, "cc"] if zig else None


def env_for(compiler: list[str]) -> dict[str, str]:
    """zig keeps its caches under build/test-cache, out of the user's profile and the repo."""
    env = dict(os.environ)
    if "zig" in Path(compiler[0]).name.lower():
        env.setdefault("ZIG_GLOBAL_CACHE_DIR", str(CACHE.parent / "zig-global"))
        env.setdefault("ZIG_LOCAL_CACHE_DIR", str(CACHE.parent / "zig-local"))
    return env


_versions: dict[tuple[str, ...], bytes] = {}


def _version(compiler: list[str]) -> bytes:
    key = tuple(compiler)
    if key not in _versions:
        r = subprocess.run([*compiler, "--version"], capture_output=True, env=env_for(compiler), timeout=120)
        _versions[key] = r.stdout
    return _versions[key]


def _deps(depfile: Path) -> list[str]:
    """The files of a make rule written by -MMD (`obj: a.cpp b.h \\` lines, spaces in names escaped)."""
    text = depfile.read_text(encoding="utf-8").replace("\\\r\n", " ").replace("\\\n", " ")
    body = text.split(": ", 1)[1] if ": " in text else ""
    return [p.replace("\0", " ") for p in body.replace("\\ ", "\0").split()]


def _digest(files: list[str]) -> str | None:
    h = hashlib.sha256()
    for f in files:
        try:
            h.update(f.encode() + b"\0" + Path(f).read_bytes())
        except OSError:
            return None
    return h.hexdigest()


def _one(compiler: list[str], flags: list[str], source: Path, includes: list[Path]) -> tuple[Path, str]:
    argv = [*compiler, *flags, *(f"-I{i}" for i in includes), "-c", str(source)]
    key = hashlib.sha256(_version(compiler) + "\0".join(argv).encode()).hexdigest()[:32]
    obj, meta = CACHE / f"{source.stem}-{key}.o", CACHE / f"{source.stem}-{key}.json"
    if obj.exists() and meta.exists():
        m = json.loads(meta.read_text(encoding="utf-8"))
        if _digest(m["deps"]) == m["digest"]:
            return obj, m["log"]
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp, dep = obj.with_suffix(f".{os.getpid()}.tmp"), obj.with_suffix(f".{os.getpid()}.d")
    cmd = [*argv, "-MMD", "-MF", str(dep), "-o", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env_for(compiler), timeout=1200)
    assert r.returncode == 0, f"{shlex.join(cmd)}\n{r.stdout}{r.stderr}"
    deps = _deps(dep)
    dep.unlink()
    # whole or absent, object before its record: pytest-xdist's workers may compile the same object at once
    os.replace(tmp, obj)
    tmeta = meta.with_suffix(f".{os.getpid()}.json")
    tmeta.write_text(json.dumps({"deps": deps, "digest": _digest(deps), "log": r.stderr}), encoding="utf-8")
    os.replace(tmeta, meta)
    return obj, r.stderr


def compile_all(compiler: list[str], flags: list[str], sources: list[Path], includes: list[Path],
                ) -> tuple[list[Path], str]:  # fmt: skip
    """The objects of the sources (from the cache or compiled, in parallel) and every compile's warnings."""
    workers = max(1, min(len(sources), (os.cpu_count() or 2) // 2))
    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(lambda s: _one(compiler, flags, s, includes), sources))
    return [o for o, _ in done], "".join(log for _, log in done)


def link(cxx: list[str], objects: list[Path], out: Path) -> Path:
    """The program from its objects (.exe on Windows)."""
    exe = out.with_suffix(".exe") if os.name == "nt" else out
    cmd = [*cxx, *WINDOWS, *map(str, objects), "-o", str(exe)]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env_for(cxx), timeout=600)
    assert r.returncode == 0, f"{shlex.join(cmd)}\n{r.stdout}{r.stderr}"
    return exe


def our_warnings(log: str, mine: tuple[str, ...]) -> list[str]:
    """The warnings in the test's own files (ImGui's and other folders' own warnings are not its to chase)."""
    return [ln for ln in log.splitlines() if "warning:" in ln and any(m in ln for m in mine)]


def recompress(png: Path) -> None:
    """Rewrite a PNG with its pixel data deflated (the harness stores it raw); the pixels do not change."""
    data = png.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", png
    at, chunks, idat = 8, [], b""
    while at < len(data):
        (size,) = struct.unpack(">I", data[at : at + 4])
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + size]
        at += 12 + size
        if kind == b"IDAT":
            idat += body
        else:
            chunks.append((kind, body))
    packed = zlib.compress(zlib.decompress(idat), 9)
    out = data[:8]
    for kind, body in chunks:
        if kind == b"IEND":
            out += struct.pack(">I", len(packed)) + b"IDAT" + packed + struct.pack(">I", zlib.crc32(b"IDAT" + packed))
        out += struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    if len(out) < len(data):
        png.write_bytes(out)


def run_golden(exe: Path, golden: Path, patterns: tuple[str, ...], full_var: str | None = None) -> None:
    """Run a UI test program against its golden images (it prints "ok checks" and ends with "ok"). A failed comparison
    leaves <name>.actual.png and <name>.diff.png in out/ beside the program. With UPDATE_GOLDEN=1 the program rewrites
    the goldens and they are recompressed here; full_var (MKW_UI_KIT_FULL...) names a folder for every picture at
    1920 x 1080, to look at."""
    out_dir = exe.parent / "out"
    out_dir.mkdir(exist_ok=True)
    args = [str(exe), str(golden), str(out_dir)]
    full = os.environ.get(full_var) if full_var else None
    if full:
        Path(full).mkdir(parents=True, exist_ok=True)
        args = [str(exe), str(golden), full, "--full"]
    r = subprocess.run(args, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, f"{r.stdout}{r.stderr}\n(diff images in {full or out_dir})"
    assert "ok checks" in r.stdout
    assert r.stdout.strip().endswith("ok")
    if os.environ.get("UPDATE_GOLDEN", "") not in ("", "0"):
        for pattern in patterns:
            for png in golden.glob(pattern):
                recompress(png)


def menu_text_stub() -> Path:
    """menu_text as a switch over i18n/ui/mkw.pot's English (each entry's msgctxt is its UiTextId, its msgid a C string),
    written once under build/test-cache so its object is reused while the template does not change."""
    pot = ROOT / "i18n/ui/mkw.pot"
    cases = []
    for block in re.split(r"\n\s*\n", pot.read_text(encoding="utf-8").replace("\r\n", "\n").strip()):
        ctx = re.search(r'^msgctxt "(\w+)"', block, re.M)
        msgid = re.search(r"^msgid (.*?)^msgstr", block, re.M | re.S)
        if ctx and msgid and ctx[1].startswith("UI_"):
            cases.append(f"    case {ctx[1]}: return {msgid[1].strip()};")
    body = "\n".join(cases)
    text = (
        'extern "C" {\n#include "ui_text.h"\n}\nextern "C" const char *menu_text(UiTextId id) {\n'
        f'  switch (id) {{\n{body}\n  default: return "";\n  }}\n}}\n'
    )
    out = CACHE / "menu_text_stub.cpp"
    if not out.exists() or out.read_text(encoding="utf-8") != text:
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, out)
    return out
