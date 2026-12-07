"""tools/github/symbolize.py's module download (module_file) over a model release, its zip and its AppImage:

- the module is found in the release's asset by its file name in any folder and case, copied out once and then read
  from the cache.
- a crash in mkwgame says that no release holds it (it is built on the player's PC) and which FATAL line to read
  instead, not only that the zip lacks it (eac8d5e5); another missing module or asset says which.
- a Linux module (#1068: `mkw+0x5bac6e`) comes from the AppImage asset, downloaded once, read from the squashfs that
  starts where the ELF runtime's section headers end (PySquashfsImage stood in for).

symbolize.py runs as if from its place in the repo (its ROOT finds ghapi.py), also a copy with a fix undone
(tools/tests/undo_fix.py).

Usage: uv run pytest tests/tools/github/test_symbolize.py
"""

from __future__ import annotations

import io
from pathlib import Path
import struct
import sys
from types import ModuleType
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/github/symbolize.py"


@pytest.fixture
def tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = ModuleType("symbolize_under_test")
    mod.__file__ = str(ROOT / "tools/github/symbolize.py")
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mkw-v0.1.20/SDL3.dll", b"MZ sdl")
        z.writestr("mkw-v0.1.20/mkw.exe", b"MZ mkw")
    assets = [{"name": "mkw-v0.1.20-windows-x64.zip", "browser_download_url": "https://example.invalid/w.zip"}]
    monkeypatch.setattr(mod.ghapi, "api", lambda _path: {"assets": assets})
    monkeypatch.setattr(mod, "HttpRange", lambda _url: io.BytesIO(buf.getvalue()))
    monkeypatch.setattr(mod, "CACHE", tmp_path / "cache")
    return mod


def test_a_module_is_found_by_name_and_cached(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tool.module_file("o/r", "v0.1.20", "windows-x64.zip", "sdl3.dll")
    assert path.read_bytes() == b"MZ sdl"
    monkeypatch.setattr(tool.ghapi, "api", lambda _path: pytest.fail("read from GitHub again"))
    assert tool.module_file("o/r", "v0.1.20", "windows-x64.zip", "sdl3.dll") == path


def test_mkwgame_is_not_in_any_release(tool: ModuleType) -> None:
    with pytest.raises(SystemExit) as e:
        tool.module_file("o/r", "v0.1.20", "windows-x64.zip", "mkwgame.dll")
    assert "built on the player's PC" in str(e.value) and "main+0x" in str(e.value)  # eac8d5e5


def test_another_missing_module_or_asset(tool: ModuleType) -> None:
    with pytest.raises(SystemExit, match="no vulkan-1.dll in mkw-v0.1.20-windows-x64.zip"):
        tool.module_file("o/r", "v0.1.20", "windows-x64.zip", "vulkan-1.dll")
    with pytest.raises(SystemExit, match="no asset ending in linux-x64.tar.gz"):
        tool.module_file("o/r", "v0.1.20", "linux-x64.tar.gz", "SDL3.dll")


def test_a_linux_module_comes_from_the_appimage(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    elf = bytearray(64)
    elf[:5] = b"\x7fELF\x02"
    struct.pack_into("<Q", elf, 0x28, 0x1000)  # section headers at 0x1000: 3 of 0x40 bytes
    struct.pack_into("<HH", elf, 0x3A, 0x40, 3)
    image = bytes(elf) + b"\0" * (0x10C0 - 64) + b"squashfs"
    assets = [{"name": "mkw-recomp-0.1.23-x86_64.AppImage", "browser_download_url": "https://example.invalid/a"}]
    monkeypatch.setattr(tool.ghapi, "api", lambda _path: {"assets": assets})
    downloads = []

    def urlopen(url: str, timeout: int) -> io.BytesIO:
        downloads.append(url)
        return io.BytesIO(image)

    monkeypatch.setattr(tool.urllib.request, "urlopen", urlopen)
    opened = []

    class Entry:
        def __init__(self, name: str, data: bytes) -> None:
            self.name, self.is_file, self.data = name, True, data

        def read_bytes(self) -> bytes:
            return self.data

    class Image:
        @classmethod
        def from_file(cls, path: str, offset: int = 0) -> "Image":
            opened.append((Path(path).read_bytes()[offset:], offset))
            return cls()

        def __enter__(self) -> "Image":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def __iter__(self):  # noqa: ANN204
            return iter([Entry("AppRun", b"#!"), Entry("mkw", b"\x7fELF mkw")])

    monkeypatch.setitem(sys.modules, "PySquashfsImage", ModuleType("PySquashfsImage"))
    sys.modules["PySquashfsImage"].SquashFsImage = Image
    path = tool.module_file("o/r", "v0.1.23", "x86_64.AppImage", "mkw")
    assert path.read_bytes() == b"\x7fELF mkw"
    assert opened == [(b"squashfs", 0x10C0)]  # the image after 0x1000 + 3 * 0x40
    assert tool.module_file("o/r", "v0.1.23", "x86_64.AppImage", "mkw") == path and len(downloads) == 1
    with pytest.raises(SystemExit, match="no libfoo.so in mkw-recomp-0.1.23-x86_64.AppImage"):
        tool.module_file("o/r", "v0.1.23", "x86_64.AppImage", "libfoo.so")
    assert len(downloads) == 1  # the AppImage itself is cached too
