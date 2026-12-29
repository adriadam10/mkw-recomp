"""Where a game version's symbol database and exefs are, by its number: 100, 180 or 190.

100 is build/bindb.sqlite, the others build/bindb-<n>.sqlite (bindb.py --out); the game's copies are the folders
1.0.0, 1.8.0 and 1.9.0 of MKW_COPIES (~/Juegos/mkw-copias by default). Shared by twin.py and disasm.py.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
NAMES = {100: "1.0.0", 180: "1.8.0", 190: "1.9.0"}


def version_files(n: int) -> tuple[Path, Path]:
    """(database, exefs folder)"""
    db = ROOT / ("build/bindb.sqlite" if n == 100 else f"build/bindb-{n}.sqlite")
    return db, COPIES / NAMES[n] / "exefs"
