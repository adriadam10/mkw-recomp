"""translate.py put(): the file written under a name of its own and renamed over, so two workers writing one key
(two sha1s with the same control section and code, #1108) both finish instead of one losing its .tmp.

Usage: uv run pytest tests/tools/shaders/test_translate_put.py
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/shaders"))
import translate  # noqa: E402


def test_a_second_writer_of_the_same_key_mid_write_does_not_lose_the_first_ones_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "k.glsl"
    replace = os.replace
    nested = []

    def other_worker_first(src: str | Path, dst: str | Path) -> None:
        if not nested:  # another worker writes and renames the same key between this one's write and rename
            nested.append(1)
            translate.put(out, "second")
        replace(src, dst)

    monkeypatch.setattr(translate.os, "replace", other_worker_first)
    translate.put(out, "first")
    assert out.read_text() == "first"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["k.glsl"]  # no .tmp left behind
