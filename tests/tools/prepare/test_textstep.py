"""tools/prepare/textstep.py: the texts built for an update beside the version played start from a copy of the played
ones, which stay as they were, and their key follows the translations.

Usage: uv run pytest tests/tools/prepare/test_textstep.py
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/prepare"))
import textstep


def test_an_update_builds_over_a_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    game, out = tmp_path / "game", tmp_path / "game/setup-next"
    (game / "lang/tr").mkdir(parents=True)
    (game / "lang/tr/manifest.tsv").write_text("played")
    seen = []

    def run(cmd: list[str]) -> None:
        at = Path(cmd[cmd.index("--out") + 1])
        seen.append((at, (at / "tr/manifest.tsv").read_text()))
        (at / "tr/manifest.tsv").write_text("new")

    monkeypatch.setattr(textstep, "run", run)
    textstep.texts(game, tmp_path / "romfs", out, 4)
    assert seen == [(out / "lang", "played")]
    assert (game / "lang/tr/manifest.tsv").read_text() == "played"


def test_the_key_follows_the_translations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "i18n/game/base").mkdir(parents=True)
    tsv = tmp_path / "i18n/game/base/ca.tsv"
    tsv.write_text("a\tb\n")
    monkeypatch.setattr(textstep, "ROOT", tmp_path)
    monkeypatch.setattr(textstep, "shipped", lambda files: files)
    key = textstep.texts_key("1.9.0")
    assert textstep.texts_key("1.9.0") == key != textstep.texts_key("1.8.0")
    tsv.write_text("a\tc\n")
    assert textstep.texts_key("1.9.0") != key
