"""tools/run/screens.sh: shots from a screen on, the screens it went through, and a run that never gets there, against
the fake runtime (tests/_lib/fake_mkw.py).

Usage: uv run pytest tests/tools/run/test_screens.py
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
RUNNER = """#!/usr/bin/env bash
mode=$1; shift 2
if [ "$mode" = start ]; then nohup "$@" > /dev/null 2>&1 < /dev/null & exit 0; fi
exec "$@"
"""


def screens(tmp_path: Path, *args: str, **fake: float) -> subprocess.CompletedProcess[str]:
    if os.name == "nt":
        pytest.skip("FIFOs and /proc: the run layer is Linux's")
    runner = tmp_path / "runner.sh"
    runner.write_text(RUNNER)
    runner.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "RACE_", "FAKE_")) and k != "CLAUDECODE"}
    env |= {"MKW_RUN_DIR": str(tmp_path / "run"), "JOB_RUNNER": str(runner), "FAKE_MKW": json.dumps({"fps": 60} | fake),
            "MKW_RUN_BIN": str(ROOT / "tests/_lib/fake_mkw.py"), "STEP": "0.1", "SECS": "20"}  # fmt: skip
    return subprocess.run([ROOT / "tools/run/screens.sh", "s1", "none", *args], env=env, capture_output=True, text=True,
                          timeout=100, check=False)  # fmt: skip


def test_shots_from_a_screen_on(tmp_path: Path) -> None:
    r = screens(tmp_path, "WaitIntroMovie", "4", "IsSequenceFlag", race_frame=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(list((tmp_path / "run/s1-shots").glob("*.png"))) == 4 and (tmp_path / "run/s1-sheet.png").is_file()
    assert "  WaitIntroMovie\n  IsSequenceFlag\n" in r.stdout and "TitleMenuMain" not in r.stdout


def test_a_screen_it_never_reaches(tmp_path: Path) -> None:
    r = screens(tmp_path, "WaitIntroMovie", "2", "NoSuchNode", race_frame=60)
    assert r.returncode == 1 and "never reached NoSuchNode" in r.stderr
