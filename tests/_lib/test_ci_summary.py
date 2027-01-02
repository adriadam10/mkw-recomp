"""ci_summary.py, the plugin every run loads: a failed run names its tests and their errors in the job's summary page, also
from pytest-xdist's workers; a run that passes, or one on a PC, writes nothing.

Usage: uv run pytest tests/_lib/test_ci_summary.py
"""

from __future__ import annotations

import os
from pathlib import Path

import ci_summary
import pytest

pytest_plugins = ["pytester"]
LIB = str(Path(__file__).resolve().parent)


def _run(pytester, monkeypatch, body: str, *args: str, page: bool = True) -> str | None:
    monkeypatch.setenv("PYTHONPATH", LIB + os.pathsep + os.environ.get("PYTHONPATH", ""))
    out = pytester.path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out)) if page else monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    pytester.makepyfile(test_w=body)
    pytester.runpytest_subprocess("-p", "ci_summary", "-p", "no:cacheprovider", *args)
    return out.read_text(encoding="utf-8") if out.exists() else None


@pytest.mark.parametrize("workers", ["0", "2"])
def test_a_failed_test_and_its_error_are_in_the_page(pytester, monkeypatch, workers: str) -> None:
    body = "def test_good():\n    pass\ndef test_bad():\n    assert 'ñ' == 'seen', 'why it broke'\n"
    text = _run(pytester, monkeypatch, body, "-n", workers)
    assert "1 failed" in text
    assert "test_w.py::test_bad" in text
    assert "why it broke" in text
    assert "uv run pytest test_w.py" in text
    assert "test_good" not in text


def test_an_error_of_a_fixture_counts(pytester, monkeypatch) -> None:
    body = "import pytest\n@pytest.fixture\ndef f():\n    raise OSError('no disk')\ndef test_f(f):\n    pass\n"
    assert "no disk" in _run(pytester, monkeypatch, body, "-n", "0")


def test_nothing_without_failures_or_without_a_page(pytester, monkeypatch) -> None:
    assert _run(pytester, monkeypatch, "def test_good():\n    pass\n", "-n", "0") is None
    assert _run(pytester, monkeypatch, "def test_bad():\n    assert 0\n", "-n", "0", page=False) is None


def test_a_long_error_keeps_its_end_and_many_tests_are_counted() -> None:
    text = ci_summary.summary([(f"t.py::test_{i}", "\n".join(f"line {n}" for n in range(200))) for i in range(25)])
    assert "line 199" in text
    assert "line 100\n" not in text
    assert "And 5 more" in text
