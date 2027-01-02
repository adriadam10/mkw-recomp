"""The package's Python and zig without what the setup never uses, for dist.py.

Why: of the Windows package's 23 416 files, 19 520 were zig's and 3 514 Python's, most of them the C headers of systems
the game does not run on (the BSDs, macOS, WASI, m68k...), pip and IDLE. Every update downloads them, unpacks them one
by one under the player's antivirus and deletes the old ones; and it reads each one installed, to take what did not change
from there: 2.4 ms a file on Windows, whatever its size (02/01/2027).

What goes is listed, not what stays: a file a new zig or Python brings is kept until someone looks at it. zig keeps all
it needs to compile C for the package's own target with an empty cache (fastcc.py falls back on it) and, on Linux, to link
it. On Windows the package has the C runtime built (dist.py windows_crt) and zig only runs its lld-link: the sources it
would build one from, half of the package's files, go.
"""

import shutil
from pathlib import Path

# Folders of lib/libc/include, by target: what zig cc puts on the include path (zig cc -v)
HEADERS = {
    "linux": ("any-linux-any", "generic-glibc", "x86-linux-any", "x86-linux-gnu"),
    "linux-aarch64": ("any-linux-any", "generic-glibc", "aarch64-linux-any", "aarch64-linux-gnu"),
    "windows": ("any-windows-any",),
}
# The C++ library, the sanitizers, other systems' libc, and zig's own tools: the setup compiles C for its target
ZIG = ("doc", "lib/docs", "lib/build-web", "lib/libcxx", "lib/libcxxabi", "lib/libtsan", "lib/libc/wasi",
       "lib/libc/freebsd", "lib/libc/netbsd", "lib/libc/openbsd", "lib/libc/darwin")  # fmt: skip
ZIG_OF = {"linux": ("lib/libc/mingw", "lib/libc/musl"), "linux-aarch64": ("lib/libc/mingw", "lib/libc/musl"),
          "windows": ("lib/libc/glibc", "lib/libc/musl")}  # fmt: skip
# What zig builds a Windows C runtime, compiler_rt and libunwind from, of lib/; of std/ it looks for std.zig itself
CRT_SOURCES = ("c", "compiler", "compiler_rt", "init", "libc/mingw", "libunwind")
# In the standard library and at the top of Python; pip goes but its certificates (tools/prepare/certs.py)
STDLIB = ("idlelib", "tkinter", "turtledemo", "ensurepip", "test", "lib2to3", "pydoc_data")
PYTHON = ("include", "share", "tcl", "libs", "lib/tcl9.0", "lib/tk9.0", "lib/tcl9", "lib/pkgconfig")
PYTHON_GLOBS = ("lib/itcl*", "lib/thread*", "Scripts/pip*", "bin/pip*", "bin/idle*", "bin/pydoc*", "bin/2to3*")
CERTIFICATES = "pip/_vendor/certifi/cacert.pem"


def drop(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def slim_zig(zig: Path, target: str) -> None:
    for name in (*ZIG, *ZIG_OF[target]):
        drop(zig / name)
    include = zig / "lib/libc/include"
    missing = [name for name in HEADERS[target] if not (include / name).is_dir()]
    if missing:
        raise FileNotFoundError(f"zig has no {', '.join(missing)} in {include}: look at slim.py's HEADERS")
    for folder in include.iterdir():
        if folder.name not in HEADERS[target]:
            drop(folder)
    if target == "windows":
        for name in CRT_SOURCES:
            drop(zig / "lib" / name)
        for path in (zig / "lib/std").iterdir():
            if path.name != "std.zig":
                drop(path)


def slim_python(python: Path, stdlib: Path) -> None:
    """stdlib: Lib on Windows, lib/python3.14 elsewhere."""
    site = stdlib / "site-packages"
    for path in [*(stdlib / n for n in STDLIB), *(python / n for n in PYTHON), *(p for g in PYTHON_GLOBS for p in python.glob(g)),
                 *site.glob("numpy/**/tests"), *site.glob("pip-*.dist-info"), site / "numpy/f2py"]:  # fmt: skip
        drop(path)
    pem = site / CERTIFICATES
    kept = pem.read_bytes()  # an error when pip no longer brings them: the setup's downloads need them
    drop(site / "pip")
    pem.parent.mkdir(parents=True)
    pem.write_bytes(kept)
