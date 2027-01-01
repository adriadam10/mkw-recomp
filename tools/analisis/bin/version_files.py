"""Where a game version's symbol database and exefs are, by its number: 100, 180 or 190.

100 is build/bindb.sqlite, the others build/bindb-<n>.sqlite (bindb.py --out); the game's copies are the folders
1.0.0, 1.8.0 and 1.9.0 of MKW_COPIES (~/Juegos/mkw-copias by default). Shared by the tools of this folder, which all
take `--game 190` (game_args, game_files): with two long paths instead, half of the questions to the binary carried
one (262 of 504 in two weeks, 01/01/2027).
"""

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
NAMES = {100: "1.0.0", 180: "1.8.0", 190: "1.9.0"}


def version_files(n: int) -> tuple[Path, Path]:
    """(database, exefs folder)"""
    db = ROOT / ("build/bindb.sqlite" if n == 100 else f"build/bindb-{n}.sqlite")
    return db, COPIES / NAMES[n] / "exefs"


def game_args(ap: argparse.ArgumentParser, exefs: bool = True) -> None:
    """--game N, and --db and --exefs, which win over it."""
    ap.add_argument("--game", type=int, choices=NAMES, help="a version's database and copy (default: game/, 1.0.0)")
    ap.add_argument("--db", type=Path, help="another symbol database")
    if exefs:
        ap.add_argument("--exefs", type=Path, help="another copy's exefs")


def game_files(a: argparse.Namespace) -> tuple[Path, Path]:
    """(database, exefs folder) of the parsed arguments."""
    if a.game:
        db, exefs = version_files(a.game)
    else:
        db, exefs = ROOT / "build/bindb.sqlite", Path(os.environ.get("MKW_GAME", ROOT / "game")) / "exefs"
    return a.db or db, getattr(a, "exefs", None) or exefs
