"""The critical path of a frame (tools/run/crit_path.py): a wait goes on in the thread that ended it, and --frames leaves
out the frames before and after, whose waits would pass for those of the ones asked for.

Usage: uv run pytest tests/tools/run/test_crit_path.py
"""

import struct
import sys
from pathlib import Path

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/crit_path.py"
crit_path = toolmod.load(SOURCE)

PRESENT, WORKER = 0x1004, 0x105C
RUN, HOST, ADDR = 1, 3, 8
MS = 1_000_000


def state(ms: float, thread: int, st: int) -> bytes:
    return struct.pack("<QQIIHHI", int(ms * MS), 0, thread, 0, crit_path.CRIT_STATE, st, 0)


def wake(ms: float, thread: int, waker: int) -> bytes:
    return struct.pack("<QQIIHHI", int(ms * MS), 0, thread, waker, crit_path.CRIT_WAKE, 0, 0)


def present(ms: float) -> bytes:
    return struct.pack("<QQIIHHI", int(ms * MS), 0, PRESENT, 0, crit_path.CRIT_FRAME, 0, 0)


@pytest.fixture
def crit(tmp_path: Path) -> Path:
    # a frame of 10 ms in a call of the host's; then one of 20 where the worker runs 15 and wakes the presenting thread
    ev = [
        state(0, PRESENT, HOST), state(0, WORKER, RUN), present(1), present(11),
        state(11, PRESENT, ADDR), wake(26, PRESENT, WORKER), state(26, PRESENT, RUN), present(31),
    ]  # fmt: skip
    head = b"CRIT" + struct.pack("<II", 2, len(ev))
    threads = struct.pack("<IiII", PRESENT, 30, 2, 1) + struct.pack("<IiII", WORKER, 44, 0, 2)
    p = tmp_path / "a.bin"
    p.write_bytes(head + threads + b"".join(ev))
    return p


def report(crit: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    monkeypatch.setattr(sys, "argv", ["crit_path.py", str(crit), *args])
    crit_path.main()
    return capsys.readouterr().out


def test_every_frame(crit: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    out = report(crit, monkeypatch, capsys)
    assert "2 frames, mean interval 15.00 ms" in out
    assert "by kind: run 10.00, host 5.00" in out


def test_only_the_frames_asked_for(
    crit: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = report(crit, monkeypatch, capsys, "--frames", "1-2")
    assert "1 frames, mean interval 20.00 ms" in out
    assert "0x105c p44 15.00, 0x1004 p30 present 5.00" in out
    assert "host" not in out.split("critical path")[1]
    with pytest.raises(SystemExit):
        report(crit, monkeypatch, capsys, "--frames", "5-9")
