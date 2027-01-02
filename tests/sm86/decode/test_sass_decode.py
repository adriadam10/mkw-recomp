"""The SASS decoder of sm86/decode/sass_decode.py (decode, read_values, reencode, selfcheck, format_decode) over a model
specification in instructions.json's format (the real one is generated from nvdisasm and not versioned):

- a class matches when every pinned value fits: constants, a field's declared type (its enum), a table call's outputs;
  starred values and tables can be left out. One primary match decodes, with the alternates that also match; two are
  ambiguous; none, unmatched; an opcode no class carries, unknown.
- an enum value gives every name it has, sorted, per specification (36d48dd5 indexes them once per type and spec); a
  table value its input row, marked when several rows give it; a value with no name or row is noted.
- the re-encoded word, through the names and the table's encode map, equals the decoded one on the bits the class
  covers; bits set outside them are reported apart.

sass_decode.py is loaded from its file (SOURCE), so a copy with a fix undone (tools/tests/undo_fix.py) is what runs;
sass_spec.py comes from the repo (its own test: test_sass_spec.py).

Usage: uv run pytest tests/sm86/decode/test_sass_decode.py
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "sm86/decode/sass_decode.py"

IMM = [*range(32, 40), *range(60, 64)]  # not consecutive: two runs


def spec_doc(reg_names: dict[str, int] | None = None) -> dict:
    def item(kind: str, slots: list[str], **kw: object) -> dict:
        return {"kind": kind, "bit_slot": slots, **kw}

    opcode = lambda v: item("constant", ["Op"], value=v)  # noqa: E731  (an int: the opcode index is by value)
    add = {
        "Opcode": opcode(0x10),
        "Rd": item("field", ["Rd"], format_type="Register"),
        "Mod": item("field", ["Mod"], format_type="MOD"),
        "Imm": item("field", ["Imm"], format_type="UImm"),
        "Tab": item("call", ["Tab"], call_name="TabCall"),
    }
    return {
        "meta": {"arch": "model"},
        "bit_slot_catalog": {
            "Op": {"bit_positions": list(range(12))},
            "Pred": {"bit_positions": [12, 13, 14]},
            "Rd": {"bit_positions": list(range(16, 24))},
            "Mod": {"bit_positions": [24, 25]},
            "Imm": {"bit_positions": IMM},
            "Tab": {"bit_positions": [40, 41]},
            "P1": {"bit_positions": [42]},
            "P2": {"bit_positions": [43]},
        },
        "enum_tables": {
            "Register": {"values": reg_names or {**{f"R{i}": i for i in range(8)}, "RZ": 255}},
            "MOD": {"values": {"NONE": 0, "SAT": 1, "ALIAS_SAT": 1}},
        },
        "tables": {"TabCall": {"decode": {"0": ["A"], "2": ["B", "C"]}, "encode": {"A": 0, "B": 2, "C": 2}}},
        "instructions": {
            "ADD": {"mnemonic": ["IADD"], "slot_values": add},
            "ADD_SAT_ALT": {
                "mnemonic": ["IADD"],
                "is_alternate": True,
                "slot_values": {**add, "Mod": item("constant", ["Mod"], value=1)},
            },
            "MOV_P7": {
                "mnemonic": ["MOV"],
                "slot_values": {
                    "Opcode": opcode(0x20),
                    "Rd": item("field", ["Rd"], format_type="Register"),
                    "Pg": item("constant", ["Pred"], value=7, is_starred=True),
                },
            },
            "MOV_P0": {
                "mnemonic": ["MOV"],
                "slot_values": {
                    "Opcode": opcode(0x20),
                    "Rd": item("field", ["Rd"], format_type="Register"),
                    "Pg": item("constant", ["Pred"], value=0, is_starred=True),
                },
            },
            "PAIR": {
                "mnemonic": ["PAIR"],
                "slot_values": {"Opcode": opcode(0x30), "P": item("call", ["P1", "P2"], call_name="PairCall")},
            },
            "ALT_ONLY": {"mnemonic": ["ALTO"], "is_alternate": True, "slot_values": {"Opcode": opcode(0x40)}},
        },
    }


def word(op: int, rd: int = 0, mod: int = 0, imm: int = 0, tab: int = 0, pred: int = 0, extra: int = 0) -> int:
    w = op | pred << 12 | rd << 16 | mod << 24 | tab << 40 | extra
    for i, p in enumerate(IMM):
        w |= (imm >> i & 1) << p
    return w


@pytest.fixture
def dec(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(ROOT / "sm86/decode"))  # sass_spec.py, from the repo
    return toolmod.load(SOURCE)


def load(tmp_path: Path, name: str = "a", **kw: object):  # noqa: ANN201
    import sass_spec

    path = tmp_path / name / "instructions.json"
    path.parent.mkdir()
    path.write_text(json.dumps(spec_doc(**kw)), encoding="utf-8")  # type: ignore[arg-type]
    return sass_spec.Spec(str(path))


def test_a_primary_and_the_alternates_that_also_fit(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    d = dec.decode(spec, word(0x10, rd=3, mod=0, imm=0xABC, tab=0))
    assert (d.status, d.cls.name, d.mnemonic, d.alternates) == ("ok", "ADD", "IADD", [])
    vals = {iv.item.name: iv for iv in d.values}
    assert vals["Rd"].symbols == ["R3"] and vals["Imm"].value == 0xABC and vals["Tab"].table_inputs == "A"
    d = dec.decode(spec, word(0x10, mod=1))
    assert d.status == "ok" and d.cls.name == "ADD" and [c.name for c in d.alternates] == ["ADD_SAT_ALT"]
    assert {iv.item.name: iv for iv in d.values}["Mod"].symbols == ["ALIAS_SAT", "SAT"]  # every name, sorted
    assert dec.format_decode(d).endswith("IADD  [ADD]  also spelled ADD_SAT_ALT")


def test_pinned_values_reject(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    d = dec.decode(spec, word(0x10, rd=9))  # no register 9
    assert d.status == "unmatched" and d.rejections["ADD"] == [("Rd", "Rd", 9, [0, 1, 2, 3, 4, 5, "..."])]
    d = dec.decode(spec, word(0x10, tab=1))  # no table row gives 1
    assert d.status == "unmatched"
    d = dec.decode(spec, word(0x10, tab=1), use_tables=False)
    assert d.status == "ok" and {iv.item.name: iv for iv in d.values}["Tab"].notes == ["no table row produces this value"]
    d = dec.decode(spec, word(0x10, tab=2))
    tab = {iv.item.name: iv for iv in d.values}["Tab"]
    assert tab.table_inputs == "B" and tab.table_ambiguous and tab.render() == "2 <- B [+more]"


def test_starred_values_and_ambiguity(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    assert dec.decode(spec, word(0x20, pred=7)).cls.name == "MOV_P7"
    d = dec.decode(spec, word(0x20, pred=7), use_starred=False)
    assert d.status == "ambiguous" and [c.name for c in d.matches] == ["MOV_P7", "MOV_P0"]
    assert dec.format_decode(d).splitlines()[1] == "    matches: MOV_P7, MOV_P0"
    assert dec.decode(spec, word(0x20, pred=3)).status == "unmatched"


def test_unknown_and_alternate_only(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    assert dec.decode(spec, word(0x99)).status == "unknown-opcode"
    d = dec.decode(spec, word(0x40))
    assert (d.status, d.cls.name) == ("alternate-only", "ALT_ONLY")


def test_reencode_and_residue(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    w = word(0x10, rd=255, mod=1, imm=0xFFF, tab=2, extra=1 << 100)  # bit 100 belongs to no slot of the class
    d = dec.decode(spec, w)
    assert d.unused_residue == 1 << 100
    stats: dict[str, int] = __import__("collections").Counter()
    assert dec.selfcheck(spec, d, stats) == (True, [], "")
    assert dec.reencode(spec, d) == w & ~(1 << 100)
    assert stats["enum symbol round trip"] == 2 and stats["TABLES row round trip"] == 1
    assert stats["field written back raw"] == 1  # the immediate
    assert "unassigned bits set: 0x" in dec.format_decode(d)


def test_pair_form_call_is_read_raw(dec: ModuleType, tmp_path: Path) -> None:
    spec = load(tmp_path)
    d = dec.decode(spec, word(0x30, extra=1 << 43))
    (p,) = [iv for iv in d.values if iv.item.name == "P"]
    assert [v for _, v in p.slot_values] == [0, 1] and p.notes == ["pair-form call, slots read raw"]


def test_names_per_specification(dec: ModuleType, tmp_path: Path) -> None:
    a = load(tmp_path, "a")
    b = load(tmp_path, "b", reg_names={"V0": 0, "V3": 3})  # the same type name, other names
    da, db = dec.decode(a, word(0x10, rd=3)), dec.decode(b, word(0x10, rd=3))
    assert {iv.item.name: iv for iv in da.values}["Rd"].symbols == ["R3"]
    assert {iv.item.name: iv for iv in db.values}["Rd"].symbols == ["V3"]

