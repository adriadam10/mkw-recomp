"""The decoding model of sm86/decode/sass_spec.py (Slot, InstructionClass, Spec) over a model instructions.json:

- a slot reads and writes its bits in runs of consecutive positions, also when they are not consecutive (36d48dd5: a
  run at a time instead of a bit at a time, the same values).
- what each assignment allows: a constant its value, a field of a declared type the type's values, a field of a
  built-in type anything, a table call the outputs its rows list (anything when a row's output is not a number).
- a class's covered bits and the rest; classes indexed by their opcode; a class without an Opcode constant, or
  opcodes in two layouts, refused.

sass_spec.py is loaded from its file (SOURCE), so a copy with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/sm86/decode/test_sass_spec.py
"""

from __future__ import annotations

import json
from pathlib import Path
import random
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "sm86/decode/sass_spec.py"

IMM = [*range(32, 40), *range(60, 64)]  # two runs


def doc() -> dict:
    def item(kind: str, slots: list[str], **kw: object) -> dict:
        return {"kind": kind, "bit_slot": slots, **kw}

    return {
        "meta": {},
        "bit_slot_catalog": {
            "Op": {"bit_positions": list(range(12))},
            "Op2": {"bit_positions": [*range(12), 91]},
            "Rd": {"bit_positions": list(range(16, 24))},
            "Imm": {"bit_positions": IMM},
            "Tab": {"bit_positions": [40, 41]},
            "Odd": {"bit_positions": [42, 43]},
        },
        "enum_tables": {"Register": {"values": {"R0": 0, "R1": 1, "RZ": 255}}},
        "tables": {
            "TabCall": {"decode": {"0": ["A"], "0x2": ["B"]}},
            "OddCall": {"decode": {"1": ["A"], "X": ["B"]}},  # an output that is not a number
        },
        "instructions": {
            "ADD": {
                "mnemonic": ["IADD"],
                "slot_values": {
                    "Opcode": item("constant", ["Op"], value=0x10),
                    "Rd": item("field", ["Rd"], format_type="Register"),
                    "Imm": item("field", ["Imm"], format_type="UImm"),
                    "Tab": item("call", ["Tab"], call_name="TabCall"),
                    "Odd": item("call", ["Odd"], call_name="OddCall"),
                },
            },
            "MOV": {"mnemonic": ["MOV"], "slot_values": {"Opcode": item("constant", ["Op"], value=0x20)}},
            "MOV2": {"mnemonic": ["MOV"], "slot_values": {"Opcode": item("constant", ["Op"], value=0x20)}},
        },
    }


@pytest.fixture
def mod() -> ModuleType:
    return toolmod.load(SOURCE)


def load(mod: ModuleType, tmp_path: Path, d: dict):  # noqa: ANN201
    path = tmp_path / "instructions.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    return mod.Spec(str(path))


def test_slots_read_and_write_in_runs(mod: ModuleType) -> None:
    imm = mod.Slot("Imm", IMM)
    assert [(p, m.bit_length(), i) for p, m, i in imm.runs] == [(32, 8, 0), (60, 4, 8)]
    assert imm.width == 12 and imm.mask == sum(1 << p for p in IMM)
    rng = random.Random(7)
    for _ in range(300):
        w = rng.getrandbits(128)
        assert imm.extract(w) == sum((w >> p & 1) << i for i, p in enumerate(IMM))
        v = rng.getrandbits(12)
        out = imm.deposit(w, v)
        assert imm.extract(out) == v and out & ~imm.mask == w & ~imm.mask


def test_what_each_assignment_allows(mod: ModuleType, tmp_path: Path) -> None:
    spec = load(mod, tmp_path, doc())
    add = {i.name: i for i in next(c for c in spec.classes if c.name == "ADD").items}
    assert add["Opcode"].allowed == {0x10}
    assert add["Rd"].allowed == {0, 1, 255}
    assert add["Imm"].allowed is None  # a built-in type: any value
    assert add["Tab"].allowed == {0, 2}  # the rows' outputs, "0x2" read as a number
    assert add["Odd"].allowed is None  # a row that is not a number: no constraint rather than a wrong one


def test_coverage_and_the_opcode_index(mod: ModuleType, tmp_path: Path) -> None:
    spec = load(mod, tmp_path, doc())
    add = next(c for c in spec.classes if c.name == "ADD")
    covered = sum(1 << p for p in [*range(12), *range(16, 24), *IMM, 40, 41, 42, 43])
    assert add.covered_mask == covered and add.unused_mask == (1 << 128) - 1 & ~covered
    assert [c.name for c in spec.by_opcode[0x20]] == ["MOV", "MOV2"]
    assert spec.opcode_of(0xFFFF_0020 | 1 << 100) == 0x20


def test_a_class_without_opcode_is_refused(mod: ModuleType, tmp_path: Path) -> None:
    d = doc()
    del d["instructions"]["MOV"]["slot_values"]["Opcode"]
    with pytest.raises(ValueError, match="1 classes carry no Opcode constant, starting with 'MOV'"):
        load(mod, tmp_path, d)


def test_opcodes_in_two_layouts_are_refused(mod: ModuleType, tmp_path: Path) -> None:
    d = doc()
    d["instructions"]["MOV"]["slot_values"]["Opcode"]["bit_slot"] = ["Op2"]
    with pytest.raises(ValueError, match="more than one layout"):
        load(mod, tmp_path, d)
