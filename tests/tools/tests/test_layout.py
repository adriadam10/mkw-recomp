"""tools/tests/layout.py writes the paths of the READMEs it generates with / on every host: a Path prints with
backslashes on Windows, so the title, the link to the source folder and the subfolders' rows came out that way there,
every README of the mirror read as stale and the pre-commit hook refused every commit (08/12/2026).

These pass on Linux with or without the fix; on Windows they fail without it.

Usage: uv run pytest tests/tools/tests/test_layout.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/tests/layout.py"


@pytest.fixture(scope="module")
def layout() -> ModuleType:
    return toolmod.load(SOURCE)


def test_title_and_links_use_slashes(layout: ModuleType) -> None:
    head = layout.readme(ROOT / "tests/runtime/gfx/vk/exec").split("| File |")[0]
    assert head.startswith("# tests/runtime/gfx/vk/exec\n")
    assert "Tests of [`runtime/gfx/vk/exec/`](../../../../../runtime/gfx/vk/exec/)" in head
    assert "([tests/README.md](../../../../README.md))" in head
    assert "\\" not in head


def test_subfolder_rows_use_slashes(layout: ModuleType) -> None:
    assert "| [exec/](exec/) | Tests of `runtime/gfx/vk/exec/` |" in layout.readme(ROOT / "tests/runtime/gfx/vk")


def test_vulkan_header_without_a_skip_is_refused(layout: ModuleType, tmp_path: Path) -> None:
    folder = tmp_path / "tests/runtime"
    folder.mkdir(parents=True)
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime/a.c").touch()
    test = folder / "test_a.py"
    test.write_text('H = """\n#include <vulkan/vulkan.h>\n"""\n')
    assert ["Vulkan header" in e for e in layout.problems(["tests/runtime/test_a.py"], tmp_path)] == [True]
    test.write_text(test.read_text() + 'pytest.skip("no headers")\n')
    assert layout.problems(["tests/runtime/test_a.py"], tmp_path) == []
