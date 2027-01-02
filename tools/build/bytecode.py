"""The package's Python modules already compiled (.pyc), for dist.py.

Why: each version unpacks a new Python, whose first start compiled what it imported again; and an AppImage is mounted
read-only, so there every process of every setup did: gen.py took 0.6 s to start and 0.19 with these, prepare.py 0.45
and 0.12 (Linux, 02/01/2027).

They are checked by nothing (the library) or by the source's own hash (setup/src, which a tester may edit), never by
its date: a zip rounds it, and an update gives the files it downloads another. The same sources give the same bytes, so
the next version downloads only those that changed.
"""

import py_compile
import sys
from pathlib import Path

# Of the standard library and its site-packages: no step of a setup imports them (told from what an update left
# compiled), and a third of the whole. One that is imported some day is compiled then, as before.
UNUSED = ("asyncio", "html", "unittest", "venv", "wsgiref", "xml", "xmlrpc", "_pyrepl",
          "site-packages/fontTools/designspaceLib", "site-packages/fontTools/merge", "site-packages/fontTools/mtiLib",
          "site-packages/fontTools/otlLib", "site-packages/fontTools/subset", "site-packages/fontTools/ufoLib",
          "site-packages/fontTools/varLib", "site-packages/fontTools/voltLib", "site-packages/numpy/fft",
          "site-packages/numpy/polynomial", "site-packages/numpy/testing")  # fmt: skip


def compile_python(stdlib: Path, src: Path, version: str) -> int:
    """stdlib: Lib on Windows, lib/python3.14 elsewhere; src: setup/src; version: the package's Python ("3.14"), which
    must be this one's. Returns how many it compiled."""
    here = f"{sys.version_info.major}.{sys.version_info.minor}"
    if here != version:
        raise RuntimeError(f"the package's Python is {version} and this one {here}: it would not take its .pyc")
    modes = {stdlib: py_compile.PycInvalidationMode.UNCHECKED_HASH, src: py_compile.PycInvalidationMode.CHECKED_HASH}
    done = 0
    for root, mode in modes.items():
        skip = {root / name for name in UNUSED} if root == stdlib else set()
        for path in sorted(root.rglob("*.py")):
            if skip.isdisjoint(path.parents):
                # its name in the package, not where it was assembled (Python puts the real one back as it loads it)
                name = path.relative_to(root).as_posix()
                py_compile.compile(str(path), dfile=name, doraise=True, invalidation_mode=mode)
                done += 1
    return done
