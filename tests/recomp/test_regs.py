"""recomp/regs.py, the function-local registers of the generated C (plan, Plan.resolve, Plan.decl), over model
functions:

- the most used registers become locals, loaded at entry; the others stay in the Cpu.
- a sync point (a call, an SVC, a return) stores only the locals written since the last one on some path, including
  around a loop's back edge; an instruction the plan's flow does not reach stores every written local.
- after a call only the registers a call may change are reloaded (X19-X29 and SP are the callee's to keep), after an
  SVC all of them.

regs.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/recomp/test_regs.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "recomp/regs.py"


@pytest.fixture(scope="module")
def regs() -> ModuleType:
    return toolmod.load(SOURCE)


def test_a_call_stores_what_changed_and_reloads_what_it_may_change(regs: ModuleType) -> None:
    S, C = regs.SPILL, regs.RELOAD_CALL
    texts = [
        "c->x[1] = c->x[2] + 1;",
        f"{S}call(c);{C}",
        "c->x[19] = c->x[1] + c->sp;",
        f"{S}return;",
    ]
    p = regs.plan(texts, [[1], [2], [3], []], clean={1}, n_locals=4)
    assert p.regs == [1, 2, 19, 31]
    assert p.decl() == "uint64_t x1 = c->x[1], x2 = c->x[2], x19 = c->x[19], sp_ = c->sp;"
    assert p.resolve(0, texts[0]) == "x1 = x2 + 1;"
    assert p.resolve(1, texts[1]) == "c->x[1] = x1; call(c); x1 = c->x[1]; x2 = c->x[2];"
    assert p.resolve(3, texts[3]) == "c->x[19] = x19; return;"  # x1 was stored at the call


def test_an_svc_reloads_every_local(regs: ModuleType) -> None:
    texts = ["c->x[0] = 5;", f"{regs.SPILL}rt_svc(c, 1);{regs.RELOAD}"]
    p = regs.plan(texts, [[1], []], clean={1}, n_locals=2, kept=regs.CALLEE_SAVED)
    assert p.resolve(1, texts[1]) == "c->x[0] = x0; rt_svc(c, 1); x0 = c->x[0];"


def test_a_loop_carries_its_writes_back(regs: ModuleType) -> None:
    S = regs.SPILL
    # 0: x3 = 0; 1: sync (a call that does not clean: a tail exit); 2: x4 = x3 + 1, back to 1; 3: unreachable
    texts = ["c->x[3] = 0;", f"{S}maybe_exit(c);", "c->x[4] = c->x[3] + 1;", f"{S}c->x[5] = 1;"]
    p = regs.plan(texts, [[1], [2], [1], []], clean=set(), n_locals=3)
    assert p.spill[1] == {3, 4}  # x4 written on the back edge
    assert p.spill[3] == {3, 4, 5}  # not reached: every written local
    assert p.spill[0] == set() and p.spill[2] == set()  # no sync point there


def test_the_most_used_registers_become_locals(regs: ModuleType) -> None:
    texts = ["c->x[7] = c->x[7] + c->x[8];", "c->x[7] = c->x[9];", "c->x[8] = 1;"]
    p = regs.plan(texts, [[1], [2], []], clean=set(), n_locals=2)
    assert p.regs == [7, 8]
    assert p.resolve(1, texts[1]) == "x7 = c->x[9];"
    assert regs.written("c->x[3] == 1 && (c->sp = 4)") == {regs.SP}  # a comparison is not a write
