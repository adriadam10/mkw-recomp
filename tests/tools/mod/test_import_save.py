"""A saved game published as a mod is told apart from an archive that is not a mod, and a mod that carries one is a mod.

Why: #1537, GameBanana lists saves beside the mods and the import answered "no romfs/": the Mods page offers to import the
save when import.py says "error save". Run import.py on invented archives, without a game.
Usage: uv run pytest tests/tools/mod/test_import_save.py
"""

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SAVE = "Save (1.0)/0400C3F00006E000/Play/account.sav"


@pytest.mark.parametrize(
    ("names", "answer"),
    [
        ([SAVE], "error save 0400C3F00006E000"),
        (["Save/Play/readme.txt"], "error layout "),  # a Play folder, but nothing of the game's
        ([SAVE, "Mod/romfs/a.bin"], "done Mod "),
    ],
)
def test_what_an_archive_holds(tmp_path, names, answer):
    vanilla, archive = tmp_path / "vanilla", tmp_path / "pick.zip"
    vanilla.mkdir()
    with zipfile.ZipFile(archive, "w") as z:
        for name in names:
            z.writestr(name, b"x")
    command = [sys.executable, "-I", str(ROOT / "tools/mod/import.py"), "--game", str(tmp_path / "game")]
    command += ["--romfs", str(vanilla), "--build-id", "0123456789abcdef", "--zip", str(archive)]
    out = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=30)
    assert out.stdout.startswith(answer), out.stdout + out.stderr
