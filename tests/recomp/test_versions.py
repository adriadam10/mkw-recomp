"""recomp/versions.py's check that a RomFS belongs to the executable's version (romfs_products, romfs_mismatch):
1.0.0's main with 1.8.0's RomFS passed the file count and crashed reading a Gyml parameter while warming up
(e731b43e, #315).

- the version numbers the RomFS names in its ResourceSizeTable.Product.<n> files.
- a RomFS of another version is refused with both names; one of the same version, or naming none, passes.
- detect_id knows each listed build id and refuses another.

versions.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/recomp/test_versions.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "recomp/versions.py"
versions = toolmod.load(SOURCE)

V100, V180 = (versions.detect_id(v.main_build_id) for v in versions.VERSIONS[:2])
R180 = ["Movie/Cup01Op.webm", "System/Resource/ResourceSizeTable.Product.180.rsizetable.zs", "System/x.zs"]


def test_the_romfs_names_its_version() -> None:
    assert versions.romfs_products(R180) == {180}
    assert versions.romfs_products(["System/Resource/ResourceSizeTable.Product.abc.rsizetable.zs", "a"]) == set()


def test_a_romfs_of_another_version_is_refused() -> None:
    assert versions.romfs_mismatch(V100, R180) == "RomFS 1.8.0, exefs/main 1.0.0"  # #315
    assert versions.romfs_mismatch(V180, R180) == ""
    assert versions.romfs_mismatch(V100, ["Movie/Cup01Op.webm"]) == ""  # names none: nothing to say
    other = ["System/Resource/ResourceSizeTable.Product.999.rsizetable.zs"]
    assert versions.romfs_mismatch(V180, other) == "RomFS Product.999, exefs/main 1.8.0"


def test_detect_id_knows_each_build() -> None:
    assert [versions.detect_id(v.main_build_id).name for v in versions.VERSIONS] == [v.name for v in versions.VERSIONS]
    with pytest.raises(ValueError):
        versions.detect_id("0123456789abcdef")
