"""tools/prepare/nup.py list with a prefix: each file under it with its size, then their count and total, the static
census of a game resource before any run (08/12/2026: the .bars sound archives of discussion #834 were found by a
game run instead).

Usage: uv run pytest tests/tools/prepare/test_nup_list.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from nupkit import layered_nup

ROOT = Path(__file__).resolve().parents[3]
TOOL = ROOT / "tools/prepare/nup.py"


def test_list_prefix_gives_files_and_total(tmp_path: Path) -> None:
    pkg = tmp_path / "game.nup"
    layered_nup(
        pkg,
        [
            (
                0x0400C3F00006E000,
                0,
                {
                    "exefs/main": b"\0" * 8,
                    "romfs/Sound/Resource/BgmAll.bars.zs": b"x" * 40,
                    "romfs/Sound/Resource/Stream/BGM_A.bwav": b"y" * 7,
                    "romfs/Layout/Title.bflyt": b"z" * 3,
                },
            )
        ],
    )
    out = subprocess.run([sys.executable, str(TOOL), "list", str(pkg), "Sound/"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[1:3] == [f"{40:12} Sound/Resource/BgmAll.bars.zs", f"{7:12} Sound/Resource/Stream/BGM_A.bwav"]
    assert lines[3] == "2 files, 47 bytes under 'Sound/'"
    plain = subprocess.run([sys.executable, str(TOOL), "list", str(pkg)], capture_output=True, text=True)
    assert plain.stdout.splitlines() == lines[:1]
