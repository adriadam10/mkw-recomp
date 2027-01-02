"""tools/build/windeps.py apply_sdl_patches: RenHDrum's HD Rumble patches are the pinned ones (the newer 0002 is for SDL
3.4.22 and would not fit 3.4.18), and build_sdl applies them before it configures, so no stock SDL3.dll ships again.

Usage: uv run pytest tests/tools/build/test_windeps_sdl.py
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))

import windeps  # noqa: E402


def test_another_patch_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tools/sdl3-patches").mkdir(parents=True)
    for name in windeps.SDL_PATCHES:
        data = (ROOT / "tools/sdl3-patches" / name).read_bytes()
        (tmp_path / "tools/sdl3-patches" / name).write_bytes(data + (b"x" if name.startswith("0002") else b""))
    monkeypatch.setattr(windeps, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="0002-hdrumble-idle-write.patch: sha256"):
        windeps.apply_sdl_patches(tmp_path)


def test_sdl_is_patched_before_it_is_configured() -> None:
    body = inspect.getsource(windeps.build_sdl)
    assert 0 < body.index("apply_sdl_patches(src)") < body.index("subprocess.run(configure")


def test_the_built_dll_exports_the_controls() -> None:
    dll = ROOT / "build/win/deps/bin/SDL3.dll"
    if not dll.is_file():
        pytest.skip("no build/win/deps (uv run tools/build/windeps.py)")
    data = dll.read_bytes()
    assert [fn for fn in windeps.SDL_EXPORTS if fn.encode() + b"\0" not in data] == []
