"""tools/i18n/fill_recent_strings.py's texts against the catalog (i18n/ui/mkw.pot and the <lang>.po files):

- the 19 recent menu, launcher and setup strings are filled in every catalog language (9c05bb9e: left empty in 17),
  each language the tool lists is a catalog's, and each list names every id once, in order.
- each text keeps the printf placeholders of its English msgid (a %s lost or added prints the wrong thing or reads
  past the arguments), and none is empty.

fill_recent_strings.py runs as if from its place in the repo (it imports fill_mod_strings beside it), also a copy with
a fix undone (tools/tests/undo_fix.py).

Usage: uv run pytest tests/tools/i18n/test_fill_recent_strings.py
"""

from __future__ import annotations

from pathlib import Path
import re
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/i18n/fill_recent_strings.py"
PLACEHOLDER = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?(?:ll|l|z)?[sdiuxXfgc%]")


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return toolmod.load(SOURCE, at=ROOT / "tools/i18n/fill_recent_strings.py")


def entries(po: Path, field: str) -> dict[str, str]:
    """msgctxt -> that entry's msgid or msgstr (field), its quoted pieces joined."""
    out, ctx, reading, parts = {}, None, False, []
    for line in po.read_text(encoding="utf-8").splitlines() + [""]:
        if line.startswith('"') and reading:
            parts.append(line[1:-1])
            continue
        if reading and ctx:
            out[ctx] = "".join(parts)
        reading = False
        if line.startswith("msgctxt "):
            ctx = line[9:-1]
        elif line.startswith(field + " "):
            reading, parts = True, [line[len(field) + 2 : -1]]
    return out


def test_every_catalog_language_has_them(tool: ModuleType) -> None:
    pos = {p.stem: p for p in (ROOT / "i18n/ui").glob("*.po")}
    assert set(tool.L) <= set(pos)
    for lang, po in pos.items():
        have = entries(po, "msgstr")
        assert [ctx for ctx in tool.IDS if not have.get(ctx)] == [], lang  # 9c05bb9e
    assert len(set(tool.IDS)) == len(tool.IDS) == 19
    assert all(len(texts) == len(tool.IDS) for texts in tool.L.values())


def test_texts_keep_their_placeholders(tool: ModuleType) -> None:
    english = entries(ROOT / "i18n/ui/mkw.pot", "msgid")
    for lang, texts in tool.L.items():
        for ctx, text in zip(tool.IDS, texts):
            if text is None:
                continue
            assert text.strip(), (lang, ctx)
            assert sorted(PLACEHOLDER.findall(text)) == sorted(PLACEHOLDER.findall(english[ctx])), (lang, ctx, text)
