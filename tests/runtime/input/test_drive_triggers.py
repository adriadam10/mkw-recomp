"""The force triggers' choice in a race (runtime/input/drive_triggers.h): which trigger plays the accelerator, the brake
and a drift, how strongly, and that menus and pauses let go.

Usage: uv run pytest tests/runtime/input/test_drive_triggers.py
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_drive_triggers(tmp_path: Path) -> None:
    cc = shutil.which("gcc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    exe = tmp_path / "drive_triggers.exe"
    subprocess.run(
        [cc, "-O1", "-Wall", "-Wextra", "-Werror", f"-I{ROOT / 'runtime/input'}",
         str(Path(__file__).with_suffix(".c")), "-lm", "-o", str(exe)],
        check=True,
    )  # fmt: skip
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=False, timeout=30)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stdout + out.stderr
