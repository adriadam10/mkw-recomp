"""tools/shaders/spv_fnv.py: the program key of a dump's shader hash, from an index that hashes each file once.

- a hash, bare or as the dump's file name, gives its key; an unknown one is said and exits 1.
- a second question hashes nothing; a changed file is hashed again and a removed one leaves the index.

Usage: uv run pytest tests/tools/shaders/test_spv_fnv.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/shaders"))
import spv_fnv  # noqa: E402

A = "af63dc4c8601ec8c"  # FNV-1a 64 of b"a"


def ask(monkeypatch: pytest.MonkeyPatch, folder: Path, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["spv_fnv.py", "--dir", str(folder), *args])
    return spv_fnv.main()


def test_the_key_of_a_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "spirv"
    folder.mkdir()
    (folder / "k1.spv").write_bytes(b"a")
    (folder / "k1.glsl").write_bytes(b"a")
    assert ask(monkeypatch, folder, A, f"sh_{A}.spv") == 0
    assert capsys.readouterr().out.splitlines() == [f"{A} k1", f"{A} k1"]
    assert ask(monkeypatch, folder, "00") == 1
    assert "not in" in capsys.readouterr().out


def test_only_what_changed_is_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "spirv"
    folder.mkdir()
    for n in ("k1", "k2"):
        (folder / f"{n}.spv").write_bytes(n.encode())
    first = spv_fnv.hashes(folder)
    with monkeypatch.context() as m:
        m.setattr(spv_fnv, "ProcessPoolExecutor", lambda: pytest.fail("hashed again"))
        assert spv_fnv.hashes(folder) == first
    (folder / "k1.spv").write_bytes(b"longer")
    (folder / "k2.spv").unlink()
    assert list(spv_fnv.hashes(folder)) == ["k1.spv"] and spv_fnv.hashes(folder)["k1.spv"] != first["k1.spv"]
    assert len((tmp_path / "spirv.fnv.tsv").read_text().splitlines()) == 1
