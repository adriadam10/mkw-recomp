"""tools/i18n/devanagari.py against our Hindi texts (i18n/ui/hi.po, i18n/game/base/hi.tsv, i18n/game/1.8.0/hi.tsv): every
Devanagari run of every text cuts into syllables of i18n/syllables/hi.tsv. A text with a syllable the table lacks stops
build.py and the setup; on 07/12/2026 the first-person seat's texts (छूट) reached main that way and CI went red. Naming
those files here makes the pre-commit run this test whenever one of them is staged (tools/tests/affected.py).

Usage: uv run pytest tests/tools/i18n/test_devanagari.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/i18n"))
import catalog  # noqa: E402
import devanagari  # noqa: E402

GAME = ("i18n/game/base/hi.tsv", "i18n/game/1.8.0/hi.tsv")
UI = "i18n/ui/hi.po"


def texts() -> list[tuple[str, str]]:
    out = []
    for rel in GAME:
        for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
            if "\t" in line and not line.startswith("#"):
                out.append((rel, line.split("\t", 1)[1]))
    _, entries = catalog.parse(ROOT / UI)
    out += [(UI, e.msgstr) for e in entries if e.msgstr]
    return out


def test_every_hindi_text_has_its_syllables() -> None:
    missing = []
    for rel, text in texts():
        for deva, run in devanagari.runs(text):
            if not deva:
                continue
            try:
                devanagari.syllables(run)
            except KeyError as e:
                missing.append(f"{rel}: {e}")
    assert not missing, "run uv run tools/i18n/devanagari_font.py:\n" + "\n".join(missing[:10])
