"""Every Python tool the launcher starts reads and writes UTF-8, whatever the machine's code page (launcher_setup.h,
SETUP_PY_FLAGS), and so do the package's own ways in: the RecompLauncher manifest and the AppImage's AppRun.

Why: a file opened without naming an encoding takes the code page, and lastrun.py died at every start of a Chinese
Windows on the "…" of signatures.toml (#1550). -I, which these starts need, ignores PYTHONUTF8: it has to be -X utf8 in
each command line.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_python_flags.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HEADER = ROOT / "runtime/ui/launcher/launcher_setup.h"


def flags() -> list[str]:
    line = re.search(r"^#define SETUP_PY_FLAGS (.+)$", HEADER.read_text(encoding="utf-8"), re.MULTILINE)
    assert line, "SETUP_PY_FLAGS is gone from launcher_setup.h"
    return re.findall(r'"([^"]*)"', line[1])


def test_the_flags_give_utf8_on_a_machine_that_is_not() -> None:
    code = "import io, sys; print(sys.flags.isolated, sys.flags.utf8_mode, io.TextIOWrapper(io.BytesIO()).encoding)"
    env = dict(os.environ, LC_ALL="POSIX", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
    r = subprocess.run([sys.executable, *flags(), "-c", code], env=env, capture_output=True, text=True, check=True)
    assert r.stdout.split()[:2] == ["1", "1"]
    assert r.stdout.split()[2].lower() == "utf-8"


def test_every_start_of_the_setups_python_takes_them() -> None:
    bare = re.compile(r'\{\s*python\s*,(?!\s*SETUP_PY_FLAGS\b)')
    started = []
    for path in sorted((ROOT / "runtime").rglob("*.c*")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"\{\s*python\s*,", text):
            where = f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, m.start()) + 1}"
            started.append(where)
            assert not bare.match(text, m.start()), f"{where}: {{python, SETUP_PY_FLAGS, script, ...}}"
    assert len(started) > 8, started   # the pattern still finds them


def test_the_packages_ways_in_take_them() -> None:
    sys.path.insert(0, str(ROOT / "tools/build"))
    import json  # noqa: PLC0415

    import release  # noqa: PLC0415

    args = json.loads(release.launcher_manifest("0.1.0", windows=True))["prepare"]["args"]
    assert args[: len(flags())] == flags()
    assert args[len(flags())].endswith("prepare.py")
    assert json.loads(release.launcher_manifest("0.1.0", windows=False))["prepare"]["args"][0] == "--recomplauncher"
    runs = re.findall(r'bin/python3" (.*?) "\$here', (ROOT / "tools/build/release.py").read_text(encoding="utf-8"))
    assert runs
    assert all(r.split() == flags() for r in runs), runs
