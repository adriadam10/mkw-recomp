"""hdrumble_rows of runtime/ui/menu/hdrumble_rows.c: which rows of the HDrumble page each controller gets. A row nobody can
use (a speaker on an Xbox pad, the trigger sensitivity with the triggers at 0) is not shown. hdrumble_strength_key: the
strength slider changes the option the bridge (runtime/input/renhdrum_recomp_bridge_win.c) reads for that controller.

Usage: uv run pytest tests/runtime/ui/menu/test_hdrumble_rows.py
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]

MAIN = r"""
#include <stdio.h>
#include <stdlib.h>
#include "ui/menu/hdrumble_rows.h"
int main(int argc, char **argv) {
    if (argc == 2) return puts(hdrumble_strength_key(atoi(argv[1]))) < 0;
    HdrState s = {atoi(argv[1]), atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), atoi(argv[5]), 0};
    const HdrRow *rows[32];
    int n = hdrumble_rows(&s, atoi(argv[6]), rows, 32);
    for (int i = 0; i < n; i++) printf("%s ", rows[i]->code);
    return 0;
}
"""
DUALSENSE, XBOX, SWITCH = "0", "1", "3"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cc = shutil.which("gcc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    tmp = tmp_path_factory.mktemp("hdrumble_rows")
    (tmp / "main.c").write_text(MAIN, encoding="utf-8")
    out = tmp / "rows.exe"
    inc = [f"-I{ROOT / 'runtime'}", f"-I{ROOT / 'runtime/gfx/nvn/host'}"]
    subprocess.run([cc, *inc, str(tmp / "main.c"), str(ROOT / "runtime/ui/menu/hdrumble_rows.c"), "-o", str(out)], check=True)
    return out


@pytest.mark.parametrize(
    ("state", "advanced", "rows"),  # state: pad, vibration, HD Haptics+, trigger strength, speaker
    [
        ((DUALSENSE, "1", "1", "100", "1"), "0", "vibration strength hd trigger speaker volume test advanced"),
        ((DUALSENSE, "1", "1", "100", "0"), "0", "vibration strength hd trigger speaker test advanced"),
        ((DUALSENSE, "1", "0", "100", "1"), "0", "vibration strength hd test advanced"),
        ((XBOX, "1", "1", "100", "1"), "0", "vibration strength trigger test advanced"),
        ((SWITCH, "1", "1", "100", "1"), "0", "vibration strength test advanced"),
        ((DUALSENSE, "0", "1", "100", "1"), "0", "vibration"),
        ((DUALSENSE, "1", "1", "100", "1"), "1", "sensitivity low_boost reset"),
        ((DUALSENSE, "1", "1", "0", "1"), "1", "low_boost reset"),
        ((SWITCH, "1", "1", "100", "1"), "1", "low_boost reset"),
    ],
)
def test_rows_of_each_controller(exe: Path, state: tuple[str, ...], advanced: str, rows: str) -> None:
    out = subprocess.run([str(exe), *state, advanced], capture_output=True, text=True, check=True).stdout
    assert out.split() == rows.split()


@pytest.mark.parametrize(
    ("pad", "key"),  # HDR_PAD_*
    [("0", "dualsense_volume"), ("1", "xbox_strength"), ("5", "xbox_strength"), ("4", "ds4_strength"), ("2", "gain"), ("3", "gain"), ("6", "gain")],
)
def test_the_strength_slider_changes_what_the_bridge_reads(exe: Path, pad: str, key: str) -> None:
    assert subprocess.run([str(exe), pad], capture_output=True, text=True, check=True).stdout.strip() == key
