"""Import a mod's folder with the real tools/mod/import.py, as the launcher does: no game, an empty romfs.

Usage: r = modkit.run_import(tmp_path, folder)     # the game folder is tmp_path / "game"
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def run_import(tmp: Path, source: Path, *more: str) -> subprocess.CompletedProcess[str]:
    vanilla = tmp / "vanilla"
    vanilla.mkdir(exist_ok=True)
    cmd = [sys.executable, "-I", "-X", "utf8", ROOT / "tools/mod/import.py", "--game", tmp / "game", "--romfs", vanilla,
           "--folder", source, "--build-id", "0123456789abcdef", *more]  # fmt: skip
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=30)
