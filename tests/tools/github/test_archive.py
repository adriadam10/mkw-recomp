"""The daily Wayback run of tools/github/archive.py, with urlopen, the clock and the changed pages stood in:

- save_page tries a page again after each of WAYBACK_RETRY_WAITS_S when the network drops it, not when archive.org
  answers with an HTTP error; the daily cap is its own error, and a page saved within a day counts as saved
  (ecca48ab: since 13/11 archive.org refused 30-60 % of the requests and the job failed every day).
- wayback goes on past a refused page, stops after WAYBACK_BLOCKED_AFTER refusals in a row or at the daily cap, and
  fails only when nothing was saved.

The reading of gh's JSON as UTF-8 (3ea0f0a3) is in test_moderate_encoding.py.

Usage: uv run pytest tests/tools/github/test_archive.py
"""

from __future__ import annotations

from email.message import Message
import io
import json
from pathlib import Path
import sys
import types
import urllib.error

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/github/archive.py"


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    monkeypatch.setitem(sys.modules, "internetarchive", types.ModuleType("internetarchive"))  # not needed here
    monkeypatch.syspath_prepend(str(ROOT / "tools/github"))  # its helpers (ghapi), also for a copy of it elsewhere
    mod = toolmod.load(SOURCE)
    monkeypatch.setattr(mod.time, "sleep", SLEPT.append)
    SLEPT.clear()
    return mod


SLEPT: list[float] = []  # the waits of the test running


def answers(archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch, *replies: object) -> list[str]:
    """urlopen gives the replies in order: an exception is raised, a dict is the JSON answer. Returns the pages asked."""
    asked, left = [], list(replies)

    def urlopen(req, timeout: float):  # noqa: ANN001, ANN202
        del timeout
        asked.append(dict(x.split("=", 1) for x in req.data.decode().split("&"))["url"])
        r = left.pop(0)
        if isinstance(r, BaseException):
            raise r
        return io.BytesIO(json.dumps(r).encode())

    monkeypatch.setattr(archive.urllib.request, "urlopen", urlopen)
    return asked


DROP = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
JOB = {"job_id": "spn2-1"}


def test_a_dropped_request_is_tried_again(archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answers(archive, monkeypatch, DROP, TimeoutError(), JOB)
    archive.save_page("https://github.com/o/r", "LOW k:s")
    assert len(asked) == 3 and SLEPT == list(archive.WAYBACK_RETRY_WAITS_S)  # ecca48ab


def test_the_last_try_raises(archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    answers(archive, monkeypatch, DROP, DROP, DROP)
    with pytest.raises(urllib.error.URLError):
        archive.save_page("p", "a")


def test_an_http_refusal_is_not_tried_again(archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answers(archive, monkeypatch, urllib.error.HTTPError("u", 429, "Too Many Requests", Message(), None))
    with pytest.raises(urllib.error.HTTPError):
        archive.save_page("p", "a")
    assert len(asked) == 1 and not SLEPT


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"message": "The same snapshot had been made 3 hours ago."}, None),
        ({"message": "github.com has already been captured 100000 times today."}, "DayCapReached"),
        ({"message": "You have already reached the limit of active sessions."}, "RuntimeError"),
    ],
)
def test_what_a_reply_without_a_job_means(
    archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch, reply: dict, error: str | None
) -> None:
    answers(archive, monkeypatch, reply)
    if error is None:
        archive.save_page("p", "a")
    else:
        with pytest.raises(getattr(archive, error) if error == "DayCapReached" else RuntimeError):
            archive.save_page("p", "a")


def run_wayback(archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch, outcomes: str) -> tuple[list[str], str]:
    """outcomes, one letter a page: s saved, r refused, c the daily cap. Returns the pages tried and how it ended."""
    pages = [f"p{i}" for i in range(len(outcomes))]
    monkeypatch.setattr(archive, "changed_pages", lambda *_: pages)
    tried = []

    def save(page: str, *_: str) -> None:
        tried.append(page)
        o = outcomes[int(page[1:])]
        if o == "r":
            raise RuntimeError("refused")
        if o == "c":
            raise archive.DayCapReached("times today")

    monkeypatch.setattr(archive, "save_page", save)
    try:
        archive.wayback(74, 120, apply=True)
    except SystemExit as e:
        return tried, str(e)
    return tried, "ok"


@pytest.mark.parametrize(
    ("outcomes", "tried", "end"),
    [
        ("srsrs", 5, "ok"),  # a refused page does not stop the others (ecca48ab)
        ("srrrrrss", 6, "ok"),  # five refusals in a row: the address looks blocked
        ("rrrrs", 5, "ok"),
        ("scss", 2, "ok"),  # the daily cap
        ("rrr", 3, "no page saved"),  # nothing saved: the run fails
        ("", 0, "ok"),
    ],
)
def test_the_wayback_run(
    archive: types.ModuleType, monkeypatch: pytest.MonkeyPatch, outcomes: str, tried: int, end: str
) -> None:
    got, how = run_wayback(archive, monkeypatch, outcomes)
    assert (len(got), how) == (tried, end)
