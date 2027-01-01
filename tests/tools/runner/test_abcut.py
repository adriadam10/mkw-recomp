"""The A/B's automatic stop (tools/runner/abcut.py) on synthetic per-frame series: a clear effect stops the run on its
expectation and on MKW_AB_TARGET, a short run never stops before its least pairs, and nothing to decide on never stops.
Why: Windows runs ran their whole MKW_SEQ_EXIT with the answer already settled (wms1, 05/12/2026); a wrong stop ends a
measurement early with a wrong verdict.

Usage: uv run pytest tests/tools/runner
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/runner"))

import abcut  # noqa: E402
import expect  # noqa: E402
from test_abstat import factorial, from_ini, series  # noqa: E402


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "r.frames.tsv"
    p.write_text(text)
    return p


def test_effect_decided_by_expectation_and_target(tmp_path):
    f = write(tmp_path, series(240, effect_ms=-8, noise_ms=2))
    r = abcut.stop_reason(f, 5, None, "interval", 10, expect.Expect(-12, -4))
    assert r and "hit" in r
    r = abcut.stop_reason(f, 5, None, "interval", 10, expect.Expect(1, 3))
    assert r and "miss" in r
    assert "MKW_AB_TARGET" in abcut.stop_reason(f, 5, 2.0, "interval", 10, None)


def test_never_before_least_pairs_nor_without_a_rule(tmp_path):
    short = write(tmp_path, series(30, effect_ms=-8, noise_ms=2))   # ~7 pairs
    assert abcut.stop_reason(short, 5, 5.0, "interval", 10, expect.Expect(-12, -4)) is None
    f = write(tmp_path, series(240, effect_ms=-8, noise_ms=2))
    assert abcut.stop_reason(f, 5, None, "interval", 10, None) is None
    assert abcut.stop_reason(tmp_path / "none.tsv", 5, 2.0, "interval", 10, None) is None


def test_alternate_stop_waits_for_complete_cycles_and_its_column(tmp_path):
    f = write(tmp_path, factorial(31))
    assert abcut.stop_reason(f, 5, 1, "gpu", 4, None, ("ab3",)) is None
    f.write_text(factorial(32))
    assert "ab3 gpu" in abcut.stop_reason(f, 5, 1, "gpu", 4, None, ("ab3",))
    f.write_text(factorial(32, perf=False))
    assert abcut.stop_reason(f, 5, 1, "gpu", 4, None, ("ab3",)) is None
    f.write_text(series(180))
    assert abcut.stop_reason(f, 5, 100, "interval", 4, None, ("ab", "ab3")) is None


def test_stop_uses_the_ini_schedule_and_waits_for_every_requested_switch(tmp_path):
    f = write(tmp_path, from_ini())
    assert "ab2 interval" in abcut.stop_reason(f, 5, 1, "interval", 4, None)
    assert "ab3 interval" in abcut.stop_reason(f, 5, 1, "interval", 4, None, env={"MKW_AB_SWITCH": "ab3"})
    f.write_text(from_ini(missing=True))
    assert abcut.stop_reason(f, 5, 1, "interval", 4, None) is None
