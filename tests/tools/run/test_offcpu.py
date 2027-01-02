"""tools/run/offcpu.py's wait census (waits) over a model `perf script` of context switches and their stacks:

- a wait is named by the stack of its own switch out; one whose thread has no stack sample in the 50 us before is
  "(no stack sample)", not the stack of an earlier switch of that thread (2ef89c86: without -c 1 perf sampled one
  switch in three and the census named waits that the lock and present counters did not show).
- a preempted switch is marked, --by-tid keeps threads apart, and the recording's length runs first to last event.

offcpu.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_offcpu.py
"""

from __future__ import annotations

import io
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/offcpu.py"

SCRIPT = """\
guest  101 100.000000: cs:
\t    7f0010 plat_cond_wait+0x10 (/opt/mkw/mkw)
\t    7f0020 gpu_fence_wait+0x8 (/opt/mkw/mkw)
\tffffffff81000000 schedule+0x0 ([kernel.kallsyms])

guest  101 100.000010: PERF_RECORD_SWITCH OUT
guest  101 100.001010: PERF_RECORD_SWITCH IN
guest  101 101.000000: PERF_RECORD_SWITCH OUT preempt
guest  101 101.002000: PERF_RECORD_SWITCH IN
guest  102 101.500000: cs:
\t    7f0030 [unknown] (/usr/lib/libc.so.6)

guest  102 101.500020: PERF_RECORD_SWITCH OUT
guest  102 101.503020: PERF_RECORD_SWITCH IN
"""


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = toolmod.load(SOURCE)
    fake = SimpleNamespace(stdout=io.StringIO(SCRIPT), wait=lambda: 0)
    monkeypatch.setattr(mod.subprocess, "Popen", lambda *_a, **_k: fake)
    return mod


def ms(out: dict) -> dict:
    return {k: [round(d * 1000, 3) for d in v] for k, v in out.items()}


def test_a_wait_without_its_own_stack_sample(tool: ModuleType) -> None:
    out, secs = tool.waits(Path("x.cs"), 4, False)
    assert ms(out) == {
        ("guest", "plat_cond_wait < gpu_fence_wait"): [1.0],
        ("guest", "(no stack sample) [preempted]"): [2.0],  # 2ef89c86
        ("guest", "libc.so.6"): [3.0],
    }
    assert round(secs, 6) == 1.50302


def test_by_tid_and_depth(tool: ModuleType) -> None:
    out, _ = tool.waits(Path("x.cs"), 1, True)
    assert ("guest 101", "plat_cond_wait") in out and ("guest 102", "libc.so.6") in out
