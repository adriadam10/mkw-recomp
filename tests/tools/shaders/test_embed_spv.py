"""The SPIR-V headers of runtime/gfx/vk/spv are those of the shaders in the tree: each names its source and the source's
sha256 (tools/shaders/embed_spv.py), so a shader changed without its header, or a header made from another copy, shows.

Usage: uv run pytest tests/tools/shaders/test_embed_spv.py
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
HEAD = re.compile(r"from (\S+\.(?:comp|vert|frag|mesh|task))\b.*\n// source sha256 ([0-9a-f]{64})")
HEADERS = [h for h in sorted((ROOT / "runtime/gfx/vk/spv").glob("*_spv.h")) if "embed_spv.py" in h.open().readline()]


@pytest.mark.parametrize("header", HEADERS, ids=lambda h: h.name)
def test_the_header_is_its_sources(header: Path) -> None:
    m = HEAD.search(header.read_text(encoding="utf-8")[:600])
    assert m, f"{header.name} does not name its source: make it again with tools/shaders/embed_spv.py"
    source = (ROOT / m[1].replace("\\", "/")).read_bytes().replace(b"\r\n", b"\n")
    assert m[2] == hashlib.sha256(source).hexdigest(), f"{m[1]} changed after {header.name} was made"
