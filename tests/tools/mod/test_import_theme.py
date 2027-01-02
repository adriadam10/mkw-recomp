"""A mod that is only a theme of the new interface (theme.ini, or a Base16 theme.yaml) imports like any other.

Why: the importer took a mod only with romfs/, exefs/ or plugin/ inside, so a theme from GameBanana was refused as
"layout". Runs the real tools/mod/import.py on a folder; no game or SDL. Usage: uv run pytest tests/tools/mod/test_import_theme.py
"""


import modkit
import pytest


@pytest.mark.parametrize("file", ["theme.ini", "Theme.INI", "theme.yaml"])
def test_a_theme_alone_is_a_mod(tmp_path, file):
    source = tmp_path / "pack" / "Midnight"
    source.mkdir(parents=True)
    (source / file).write_text("[colors]\naccent = #FF5C7A\n", encoding="utf-8")
    r = modkit.run_import(tmp_path, tmp_path / "pack")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "game/mods/Midnight" / file.lower()).is_file()   # under the name the runtime reads


def test_a_folder_with_nothing_is_still_refused(tmp_path):
    source = tmp_path / "empty"
    (source / "notes").mkdir(parents=True)
    r = modkit.run_import(tmp_path, source)
    assert r.returncode != 0 and "theme" in r.stdout + r.stderr
