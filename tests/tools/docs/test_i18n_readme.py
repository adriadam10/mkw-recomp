"""tools/docs/i18n_readme.py over a model docs/i18n folder: the translated READMEs' shared parts and their stamps.

- every language's link row names every link, so no label slides onto the next link (0a2a6311, #872: German lacked
  "Discord" and each label after it pointed at the link before).
- a rebuild keeps the README.md hash a translation names while its body is unchanged (an old stamp without a body
  hash counts as unchanged) and takes the current one for an edited body (9d42a9a1).
- --check names the stale translations in one note line (33a6bc50).
- a body's relative links move two folders up, and a right-to-left language is wrapped in dir="rtl".

i18n_readme.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/docs/test_i18n_readme.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/docs/i18n_readme.py"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = toolmod.load(SOURCE)
    (tmp_path / "docs/i18n").mkdir(parents=True)
    (tmp_path / "README.md").write_bytes(b"# readme v1\n")  # bytes: Windows' text mode writes \r\n
    for code, _, _ in mod.LANGS:
        (tmp_path / f"docs/i18n/{code}.body.md").write_text(f"Body {code}: [guide](docs/x.md)\n", encoding="utf-8")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "I18N", tmp_path / "docs/i18n")
    return mod


def h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def test_every_link_row_names_every_link(tool: ModuleType) -> None:
    for code, strings in tool.STRINGS.items():
        assert len(strings[5]) == len(tool.LINKS), code  # #872


def test_the_stamp_follows_the_body(tool: ModuleType, tmp_path: Path) -> None:
    v1 = h("# readme v1\n")
    body = "Body es: [guide](docs/x.md)"
    assert tool.source_stamp("es", body) == f"<!-- translated from README.md {v1} body {h(body)} -->"
    (tmp_path / "docs/i18n/README.es.md").write_text(tool.source_stamp("es", body), encoding="utf-8")
    (tmp_path / "README.md").write_bytes(b"# readme v2\n")  # bytes: Windows' text mode writes \r\n
    assert v1 in tool.source_stamp("es", body)  # unchanged body: still from v1 (9d42a9a1)
    assert h("# readme v2\n") in tool.source_stamp("es", body + " edited")
    (tmp_path / "docs/i18n/README.es.md").write_text(f"<!-- translated from README.md {v1} -->", encoding="utf-8")
    assert v1 in tool.source_stamp("es", body)  # an old stamp counts as unchanged


def test_check_names_the_stale_ones_in_one_line(
    tool: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["i18n_readme.py"])
    assert tool.main() == 0
    capsys.readouterr()
    (tmp_path / "README.md").write_bytes(b"# readme v2\n")  # bytes: Windows' text mode writes \r\n
    monkeypatch.setattr(sys, "argv", ["i18n_readme.py", "--check"])
    assert tool.main() == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].startswith("note: README translations older than README.md (zh-CN, es, ar,")


def test_links_move_up_and_rtl_is_wrapped(tool: ModuleType) -> None:
    es = tool.build("es", False)
    assert "[guide](../../docs/x.md)" in es and 'dir="rtl"' not in es
    assert "<b>Español</b>" in es and '<a href="README.de.md">Deutsch</a>' in es
    assert '<div dir="rtl">' in tool.build("ar", True)
