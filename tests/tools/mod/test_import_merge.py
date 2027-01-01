"""import.py records a mod's merge/merge.py hook in mod.json's has_merge, so the Mods page can warn and the launcher
does not enable it before the player has seen that warning.

Usage: uv run pytest tests/tools/mod/test_import_merge.py
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def run_import(tmp_path: Path, source: Path) -> subprocess.CompletedProcess:
    vanilla = tmp_path / "vanilla"
    vanilla.mkdir(exist_ok=True)
    return subprocess.run([sys.executable, "-I", "-X", "utf8", str(ROOT / "tools/mod/import.py"),
                           "--game", str(tmp_path / "game"), "--romfs", str(vanilla), "--folder", str(source),
                           "--build-id", "0123456789abcdef"],
                          capture_output=True, text=True, timeout=30)  # fmt: skip


@pytest.mark.parametrize(("hook", "want"), [(True, True), (False, False)])
def test_has_merge_is_written_from_the_hook_file(tmp_path: Path, hook: bool, want: bool) -> None:
    source = tmp_path / "pack" / "Cells"
    (source / "romfs").mkdir(parents=True)
    (source / "romfs" / "cell.bin").write_bytes(b"cell")
    if hook:
        (source / "merge").mkdir()
        (source / "merge" / "merge.py").write_text("print('hook')\n", encoding="utf-8")
    result = run_import(tmp_path, source)
    assert result.returncode == 0, result.stdout + result.stderr
    meta = json.loads((tmp_path / "game/mods/Cells/mod.json").read_text(encoding="utf-8"))
    assert meta["has_merge"] is want


def test_a_merge_only_mod_imports(tmp_path: Path) -> None:
    source = tmp_path / "pack" / "DriverMerge"
    (source / "merge").mkdir(parents=True)
    (source / "merge" / "merge.py").write_text("print('hook')\n", encoding="utf-8")
    result = run_import(tmp_path, source)
    assert result.returncode == 0, result.stdout + result.stderr
    meta = json.loads((tmp_path / "game/mods/DriverMerge/mod.json").read_text(encoding="utf-8"))
    assert meta["has_merge"] is True and meta["has_romfs"] is False
