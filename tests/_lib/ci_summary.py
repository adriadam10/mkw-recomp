"""A pytest plugin for every run (`-p ci_summary` in pyproject.toml): in the CI, the tests that failed and the end of each
one's error go to the job's summary page, with the command that runs them on a PC.

Why: of 92 finished runs of main, 17 were red, all of them by this step (02/01/2027), and a contributor had to open the log
of thousands of lines to learn which test it was. Without $GITHUB_STEP_SUMMARY (a run on a PC) it writes nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

MAX_TESTS = 20
MAX_LINES = 40  # of each error, its end: where the assertion or the compiler's message is


def _block(nodeid: str, error: str) -> str:
    lines = error.rstrip().splitlines()
    cut = ["..."] if len(lines) > MAX_LINES else []
    fence = "`" * 4  # an error may quote a ``` block itself
    return f"### {nodeid}\n\n{fence}text\n" + "\n".join([*cut, *lines[-MAX_LINES:]]) + f"\n{fence}\n"


def summary(failed: list[tuple[str, str]]) -> str:
    """The page for the failed tests, (node id, error) each."""
    files = sorted({nodeid.split("::")[0] for nodeid, _ in failed})
    more = f"\nAnd {len(failed) - MAX_TESTS} more, in the log.\n" if len(failed) > MAX_TESTS else ""
    return "\n".join([
        f"## {len(failed)} failed\n",
        f"On your PC: `uv run pytest {' '.join(files[:MAX_TESTS])}`\n",
        *(_block(*f) for f in failed[:MAX_TESTS]),
    ]) + more  # fmt: skip


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    page = os.environ.get("GITHUB_STEP_SUMMARY")
    stats = terminalreporter.stats
    failed = [(r.nodeid, str(r.longrepr)) for kind in ("failed", "error") for r in stats.get(kind, [])]
    if page and failed:
        with Path(page).open("a", encoding="utf-8") as out:
            out.write(summary(failed))
