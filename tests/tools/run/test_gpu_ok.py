"""tools/run/gpu_ok.sh on the kernel's lines of the resets of 28/10 to 25/12/2026, with journalctl faked: runs go on
after a full GPU reset that worked, and stop after one that failed, never ended, or whose ring hung again at once.

Usage: uv run pytest tests/tools/run/test_gpu_ok.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]

TIMEOUT = "ring gfx_0.0.0 timeout, signaled seq=1, emitted seq=2"
RING = "[drm] device wedged, but no recovery needed"
FAILED_RING = "Ring gfx_0.0.0 reset failed"
BEGIN = "GPU reset begin!. Source:  1"
DONE = "GPU reset(1) succeeded!"

CASES = {
    "no fault": ([], 0),
    "ring only": ([(10, TIMEOUT), (10, RING), (500, TIMEOUT), (500, RING)], 0),
    "25/12: full reset": ([(10, TIMEOUT), (10, FAILED_RING), (10, BEGIN), (11, DONE), (11, RING)], 0),
    "31/10: another half an hour later": (
        [(10, TIMEOUT), (10, FAILED_RING), (10, BEGIN), (11, DONE), (1900, TIMEOUT), (1900, BEGIN), (1901, DONE)],
        0,
    ),
    "08/11 13:43: hangs again": ([(10, TIMEOUT), (10, BEGIN), (11, DONE), (13, TIMEOUT), (13, RING)], 1),
    "08/11 04:13: failed": (
        [(10, TIMEOUT), (10, BEGIN), (33, "Mode2 reset failed!"), (33, "GPU mode2 reset failed")],
        1,
    ),
    "never ended": ([(10, TIMEOUT), (10, BEGIN)], 1),
    "VRAM lost": ([(10, TIMEOUT), (10, BEGIN), (11, "VRAM is lost due to GPU reset!"), (12, DONE)], 1),
}


@pytest.mark.skipif(os.name == "nt", reason="amdgpu's kernel log is Linux only")
@pytest.mark.parametrize("name", CASES)
def test_only_a_reset_that_did_not_work_stops_runs(tmp_path: Path, name: str) -> None:
    lines, code = CASES[name]
    log = "".join(f"17982{t:05d}.100000 pc kernel: amdgpu 0000:04:00.0: {what}\n" for t, what in lines)
    (tmp_path / "log").write_text("1798200001.0 pc kernel: usb 1-1: new device\n" + log, encoding="utf-8")
    fake = tmp_path / "journalctl"
    fake.write_text(f"#!/bin/sh\ncat '{tmp_path}/log'\n", encoding="utf-8")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "MKW_GPU_TAINTED_OK": "0"}
    r = subprocess.run([str(ROOT / "tools/run/gpu_ok.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == code, r.stderr
