"""tools/build/wt.py game does not make a second tree of a game version another tree has, and build leaves beside the
program the libraries this system lacks.

Why: six trees of 1.8.0 were built from nothing in three weeks, 20 min each, and a package's runtime opened by hand stopped
at libvpx.so.6 16 times in a week (02/01/2027).
Usage: uv run pytest tests/tools/build/test_wt_game.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
from types import ModuleType, SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "tools/build/wt.py"


@pytest.fixture
def wt_py(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("wt_game_py", SOURCE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    for version in ("1.0.0", "1.8.0"):
        (tmp_path / "copies" / version).mkdir(parents=True)
    (tmp_path / "game").symlink_to(tmp_path / "copies/1.0.0")
    for name in ("old", "other", "mine"):
        (tmp_path / f"scratchpad/wt-{name}").mkdir(parents=True)
    (tmp_path / "scratchpad/wt-old/game").symlink_to(tmp_path / "copies/1.8.0")
    (tmp_path / "scratchpad/wt-other/game").symlink_to(tmp_path / "copies/1.0.0")
    return module


def test_the_tree_that_has_the_version_is_named(wt_py: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match=r"wt-old already has 1\.8\.0: `update old`, then `game old`"):
        wt_py.game("mine", str(tmp_path / "copies/1.8.0"))
    assert not (tmp_path / "scratchpad/wt-mine/game").exists()


def test_the_tree_itself_and_the_main_version_are_not_others(wt_py: ModuleType, tmp_path: Path) -> None:
    assert wt_py.same_game("old", (tmp_path / "copies/1.8.0").resolve()) == []
    assert wt_py.same_game("mine", (tmp_path / "copies/1.0.0").resolve()) == []


def test_only_what_the_system_lacks_is_linked(wt_py: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = "\tlibvpx.so.6 => not found\n\tlibodd.so.1 => not found\n\tlibc.so.6 => /usr/lib/libc.so.6 (0x7f00)\n"
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=said))
    sysroot = tmp_path / "sysroot"
    sysroot.mkdir()
    for name in ("libvpx.so.6", "libc.so.6"):
        (sysroot / name).write_text(name)
    binary = tmp_path / "dist/mkw"
    binary.parent.mkdir()
    for _ in range(2):  # a second build finds the links there
        assert wt_py.libraries(binary, sysroot) == ["libvpx.so.6"]
    assert [p.name for p in (binary.parent / "lib").iterdir()] == ["libvpx.so.6"]
