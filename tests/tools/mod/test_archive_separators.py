"""A zip whose names use Windows separators unpacks into folders (tools/mod/archive.py).

Why: #1537, one of the saves GameBanana lists names its file 0400C3F00006E000\\Play\\account.sav, which Linux took for one
file with that whole name: no save, nor a mod's romfs/, was found in such an archive.
Usage: uv run pytest tests/tools/mod/test_archive_separators.py
"""

import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("mod_archive", ROOT / "tools/mod/archive.py")
mod_archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod_archive)


def zipped(path: Path, names: list[str]) -> str:
    with zipfile.ZipFile(path, "w") as z:
        for name in names:
            entry = zipfile.ZipInfo("x")
            entry.filename = name  # past ZipInfo's own conversion, which Windows does
            z.writestr(entry, b"" if name.endswith("\\") else b"x")
    return str(path)


def test_windows_separators_give_folders(tmp_path):
    archive, dst = zipped(tmp_path / "pick.zip", ["Mod\\empty\\", "Mod\\romfs\\a.bin"]), tmp_path / "out"
    dst.mkdir()
    assert mod_archive.unpack(archive, str(dst)) is None
    assert [p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()] == ["Mod/romfs/a.bin"]


def test_windows_separators_cannot_leave_the_folder(tmp_path):
    archive, dst = zipped(tmp_path / "pick.zip", ["Mod\\..\\..\\out.bin"]), tmp_path / "out"
    dst.mkdir()
    assert mod_archive.unpack(archive, str(dst)) == ("layout", "unsafe name Mod/../../out.bin")
    assert not list(dst.iterdir())
