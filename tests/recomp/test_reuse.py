"""recomp/reuse.py, the chunks gen.py leaves out of an update: a digest that changes with all that decides a chunk's C
and with nothing else, and the cases in which a chunk may be left out.

Usage: uv run pytest tests/recomp/test_reuse.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

RECOMP = Path(__file__).resolve().parents[2] / "recomp"
sys.path.insert(0, str(RECOMP))
import reuse  # noqa: E402

FNS = [(0x1000, 0x1040), (0x1040, 0x1080)]


@pytest.fixture
def digest(tmp_path: Path):
    nso = tmp_path / "main"
    nso.write_bytes(b"NSO0")

    def one(
        code: str = "c", image: bytes = b"code", starts: tuple = (0x1000, 0x1040, 0x1080), number: int = 0, **sites
    ) -> str:
        mod = SimpleNamespace(name="main", base=0, lo=0x1000, hi=0x2000, image=image)
        tables = [sites.get(k, {}) for k in ("patched", "spins", "spanned")]
        return reuse.Inputs(code, mod, nso, np.array(starts), {"reg_locals": 8}, *tables).entry(number, FNS)

    return one


def test_a_patch_outside_the_chunk_leaves_it(digest) -> None:
    outside = {"patched": {0x1080: (3, [1])}, "spins": {0xFFC: 0xFF0}, "spanned": {0x1100: (2, 0x1110)}}
    assert digest(**outside) == digest()


@pytest.mark.parametrize("change", [
    {"patched": {0x1044: (3, [1])}}, {"spins": {0x1000: 0x1000}}, {"spanned": {0x1010: (2, 0x1020)}},
    {"spanned": {0xFF0: (2, 0x1004)}},  # one that reaches into it, which the emission refuses
    {"image": b"mod!"}, {"starts": (0x1000, 0x1040, 0x1080, 0x1F00)}, {"number": 1}, {"code": "d"},
])  # fmt: skip
def test_what_decides_the_text_changes_the_digest(digest, change: dict) -> None:
    assert digest(**change) != digest()


def test_a_patch_with_another_set_index_or_word_changes_the_digest(digest) -> None:
    assert len({digest(patched={0x1000: p}) for p in ((3, [1]), (4, [1]), (3, [2]), (3, [1, 1]))}) == 4


def test_every_module_the_emission_imports_is_in_the_code_digest() -> None:
    # one left out would let a change of it keep the old C; patches.py only raises its error there
    seen, todo = set(), ["emitter", "module"]
    while todo:
        name = todo.pop()
        if name in seen or not (RECOMP / f"{name}.py").is_file():
            continue
        seen.add(name)
        for node in ast.walk(ast.parse((RECOMP / f"{name}.py").read_text())):
            if isinstance(node, ast.Import):
                todo += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                todo.append(node.module)
    assert seen - {"patches"} == set(reuse.CODE)


def test_names_are_whole_words_without_addresses() -> None:
    assert reuse.names(b"void f_1a0(Cpu *c) { L_1a4:; x8 = lda64(a) + 0x1F; f_x(c); }") == [
        "Cpu", "a", "c", "f_x", "lda64", "void", "x8"]  # fmt: skip


def test_a_chunk_stands_on_its_file_or_on_its_object(tmp_path: Path) -> None:
    p = tmp_path / "main_0001.c"
    record = {"entry": "e", **reuse.describe(b"int x;")}
    assert not reuse.standing(record, "e", p, set())  # neither
    assert reuse.standing(record, "e", p, {"main_0001"})  # a good object: nobody needs the C
    p.write_bytes(b"int x;")
    assert reuse.standing(record, "e", p, set())
    assert not reuse.standing(record, "other", p, {"main_0001"})
    assert not reuse.standing(None, "e", p, {"main_0001"})
    p.write_bytes(b"int\0x;")  # damaged (#434), or another version's
    assert not reuse.standing(record, "e", p, set())
    assert reuse.standing(record, "e", p, {"main_0001"}) and not p.exists()


def test_records_that_cannot_be_read_are_none(tmp_path: Path) -> None:
    p = tmp_path / "chunks.json"
    assert reuse.load(p) == {}
    for text in ("{", "[]"):
        p.write_text(text)
        assert reuse.load(p) == {}
