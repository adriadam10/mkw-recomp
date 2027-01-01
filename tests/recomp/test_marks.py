"""recomp/marks.py, the page marks of the lifted stores (plan), over lifted C and over random rows of stores:

- every page a store writes has its mark after that store and before the row's end, whatever the offsets, the
  writebacks and the changes of the base register between them; only stores to the stack go without one.
- a row marks once, its lowest and its highest byte, after its last store; it ends at a label, a control transfer, a
  barrier, an atomic or a store-release, and before it spans more than a page.
- X29 counts as the stack only in a function that keeps it as its frame pointer.

marks.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/recomp/test_marks.py
"""

from __future__ import annotations

import importlib.util
import random
import re
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "recomp/marks.py"
ACCESS = re.compile(r"(U?)ST(\d+)\((ea[^,]*), |RT_MARK\((ea[^)]*)\)")


@pytest.fixture(scope="module")
def marks() -> ModuleType:
    spec = importlib.util.spec_from_file_location("marks_under_test", SOURCE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def store(reg: str, off: int, bits: int = 64, tail: str = "") -> str:
    return f"{{ uint64_t ea = {reg} {'-' if off < 0 else '+'} {abs(off)}; ST{bits}(ea, c->x[9]);{tail} }}"


X1, X2, SP = "c->x[1]", "c->x[2]", "c->sp"


def test_a_row_marks_its_first_and_last_byte_after_its_last_store(marks: ModuleType) -> None:
    codes = [store(X1, 16), "c->x[3] = (uint64_t)(c->x[4] + 1ull);", store(X1, 0, 32)]
    out = marks.plan(codes, set())
    assert out[0] == "{ uint64_t ea = c->x[1] + 16; UST64(ea, c->x[9]); }"
    assert out[2] == "{ uint64_t ea = c->x[1] + 0; UST32(ea, c->x[9]); RT_MARK(ea); RT_MARK(ea + 23); }"


def test_the_marks_come_before_the_writeback(marks: ModuleType) -> None:
    code = "{ uint64_t ea = c->x[1]; ST64(ea, c->x[2]); ST64(ea + 8, (uint64_t)(c->x[3])); c->x[1] = ea + 32; }"
    out = marks.plan([code], set())[0]
    assert out.endswith("UST64(ea + 8, (uint64_t)(c->x[3])); RT_MARK(ea); RT_MARK(ea + 15); c->x[1] = ea + 32; }")


def test_the_stack_marks_nothing(marks: ModuleType) -> None:
    assert "RT_MARK" not in marks.plan([store(SP, 8)], set())[0]
    fp = "c->x[29] = (uint64_t)(c->sp + 0x10ull);"
    restore = "{ uint64_t ea = c->sp; uint64_t a = LD64(ea), b = LD64(ea + 8); c->x[29] = a; c->x[30] = b; }"
    x29 = store("c->x[29]", -8)
    assert "RT_MARK" not in marks.plan([fp, x29, restore], set())[1]
    assert "RT_MARK" in marks.plan([x29], set())[0]
    assert "RT_MARK" in marks.plan([fp, x29, "c->x[29] = (uint64_t)(0ull | c->x[4]);"], set())[1]


@pytest.mark.parametrize(
    "between",
    [
        None,
        "__atomic_thread_fence(__ATOMIC_SEQ_CST);",
        "stl32(c->x[5], (uint32_t)1);",
        "{ uint64_t e = ldx64(c, c->x[4]); c->x[3] = e; }",
        "rt_svc(c, 0x1u, 0x7000000000ull);",
        "c->x[1] = (uint64_t)(c->x[7]);",
    ],
)
def test_what_ends_a_row(marks: ModuleType, between: str | None) -> None:
    out = marks.plan([store(X1, 0), between, store(X1, 8)], set())
    assert "RT_MARK" in out[0] and "RT_MARK" in out[2]


def test_a_label_or_a_page_ends_a_row(marks: ModuleType) -> None:
    assert "RT_MARK" in marks.plan([store(X1, 0), store(X1, 8)], {1})[0]
    assert "RT_MARK" in marks.plan([store(X1, 0), store(X1, 4096)], set())[0]
    assert "RT_MARK" not in marks.plan([store(X1, 0), store(X1, 4088)], set())[0]


def run(codes: list[str], regs: dict[str, int]) -> tuple[set[int], set[int]]:
    """The pages written and, of those, the ones without a mark after their last store."""
    written, open_ = set(), set()
    for code in codes:
        ea_text, body = re.fullmatch(r"\{ uint64_t ea = ([^;]*); (.*) \}", code).groups()
        env = {"R1": regs[X1], "R2": regs[X2]}
        names = lambda t: t.replace(X1, "R1").replace(X2, "R2").replace("c->x[9]", "0")  # noqa: E731
        env["ea"] = eval(names(ea_text), {}, env)
        for m in ACCESS.finditer(body):
            if m[4]:
                open_.discard(eval(m[4], {}, env) >> 12)
                continue
            a, n = eval(m[3], {}, env), int(m[2]) // 8
            pages = {a >> 12, (a + n - 1) >> 12}
            written |= pages
            open_ |= pages if m[1] else set()
        for reg, value in re.findall(r"(c->x\[\d\]) = ([^;]*);", body):
            regs[reg] = eval(names(value), {}, env)
    return written, open_


def test_every_written_page_is_marked(marks: ModuleType) -> None:
    rng, rows = random.Random(1), 0
    for _ in range(3000):
        codes = []
        for _ in range(rng.randrange(1, 9)):
            reg, off, kind = rng.choice([X1, X2]), rng.randrange(-2100, 2100), rng.randrange(4)
            step = rng.choice([-512, -16, 8, 32, 3000])
            if kind == 0:
                codes.append(store(reg, off, rng.choice([8, 16, 32, 64, 128])))
            elif kind == 1:  # pre-index
                codes.append(store(reg, off, 64, f" {reg} = ea;"))
            elif kind == 2:  # post-index, as ldst_reg writes it
                codes.append(
                    f"{{ uint64_t ea = {reg}; ST64(ea, c->x[9]); {reg} = {reg} {'-' if step < 0 else '+'} {abs(step)}; }}"
                )
            else:  # a pair, post-index, as ldst_pair writes it
                codes.append(
                    f"{{ uint64_t ea = {reg}; ST64(ea, c->x[9]); ST64(ea + 8, c->x[9]); {reg} = ea + {abs(step)}; }}"
                )
        merged = marks.plan(codes, set())
        new = [merged.get(i, c) for i, c in enumerate(codes)]
        start = {X1: 0x10000 + rng.randrange(4096), X2: 0x90000 + rng.randrange(4096)}
        written, unmarked = run(new, dict(start))
        assert written == run(codes, dict(start))[0]
        assert not unmarked, new
        rows += sum("UST" in c and "RT_MARK" not in c for c in new)
    assert rows > 1000  # rows of more than one store did occur
