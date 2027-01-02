"""tools/run/cpu_share.py's profile window and sample kinds, with `perf script` scripted:

- --last SECS takes the profile's last SECS seconds up to its last sample; a profile without samples says so and stops
  instead of failing on an empty list (45287e20).
- a sample's kind: translated code (f_7…), the kernel, the clock, the runtime, libc.

cpu_share.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_cpu_share.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/cpu_share.py"


@pytest.fixture
def tool() -> ModuleType:
    return toolmod.load(SOURCE)


def script(monkeypatch: pytest.MonkeyPatch, tool: ModuleType, stdout: str) -> None:
    monkeypatch.setattr(tool.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=stdout))


def test_the_last_seconds_end_at_the_last_sample(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, tool, "  10.000000:\n  70.250000:\n")
    assert tool.window(Path("r.perf"), 60) == ["--time", "10.250000,70.250000"]
    assert tool.window(Path("r.perf"), 0) == []


def test_a_profile_without_samples(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, tool, "")
    with pytest.raises(SystemExit, match="r.perf: no samples"):  # 45287e20
        tool.window(Path("r.perf"), 60)


@pytest.mark.parametrize(
    ("dso", "symbol", "kind"),
    [
        ("mkwgame.so", "f_7100123456", "translated"),
        ("[unknown]", "0xffffffff81000000", "kernel"),
        ("[vdso]", "__vdso_clock_gettime", "clock"),
        ("libc.so.6", "clock_gettime", "clock"),
        ("mkw", "vk_replay_one", "runtime"),
        ("libc.so.6", "memcpy", "libc"),
        ("libvulkan_radeon.so", "radv_cmd", "other"),
    ],
)
def test_kinds(tool: ModuleType, dso: str, symbol: str, kind: str) -> None:
    assert tool.kind(dso, symbol) == kind
