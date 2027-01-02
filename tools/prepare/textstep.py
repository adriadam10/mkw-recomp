"""prepare.py's texts: <dest>/lang/, the languages the game does not ship, built from this version's translations
(tools/i18n/game_texts.py) under a key of their own, and only when one of their sources changed.

Why: the cleanup step built them at every setup, one language after another, and an update's cleanup runs at the new
version's first start, with the player waiting: 4 to 6 s with nothing to do, 32 to 58 s when fonts had to be composed
again (8 setup.log of 02/01/2027, Windows, 12 to 32 threads). Now --next builds them beside the version played.
Not run on its own."""

import hashlib
import shutil
import sys
from pathlib import Path

from machine import run
from shaderstep import shipped

ROOT = Path(__file__).resolve().parents[2]  # the repository, or the package's setup/src
LANG = "lang"


def texts_key(version: str) -> str:
    """Every file the texts depend on besides the player's copy, whose version names it."""
    h = hashlib.sha256()
    files = [*(ROOT / "i18n/game").rglob("*.tsv"), *(ROOT / "i18n/syllables").glob("*"), *(ROOT / "tools/i18n").glob("*.py"),
             *(ROOT / "runtime/ui/fonts").glob("Noto*")]  # fmt: skip  (the Arabic and Hindi letters)
    for f in shipped(sorted(files)):
        h.update(f.relative_to(ROOT).as_posix().encode() + b"\0" + f.read_bytes())
    return f"{version} {h.hexdigest()[:16]}"


def texts(game: Path, romfs: Path, dest: Path, jobs: int) -> None:
    """dest/lang/ built, from a copy of the played one's when dest is an update's setup-next/: a font whose letters did
    not change is kept (game_fonts.build's key), and composing one takes seconds."""
    out = dest / LANG
    if dest != game and (game / LANG).is_dir():
        shutil.copytree(game / LANG, out, dirs_exist_ok=True)
    run([sys.executable, str(ROOT / "tools/i18n/game_texts.py"), "setup", "--exefs", str(game / "exefs"),
         "--romfs", str(romfs), "--out", str(out), "--jobs", str(jobs)])  # fmt: skip
