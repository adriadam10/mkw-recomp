"""tools/run/races.py against a model game that answers its commands and writes its log on a clock of its own: it waits for
the game to open, presses A only once the mode's page is there, takes each race's pictures, ends it, and goes on to the
next; it stops, and says where, when the game stays on a page or closes.

Usage: uv run pytest tests/tools/run/test_races.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tools/run"), str(ROOT / "tools/runner")]
import ctl  # noqa: E402
from paths import Run  # noqa: E402
import races  # noqa: E402


class Game:
    """A cup whose pages each take one A; a race lasts until `finish`, and the A after it opens the next one."""

    def __init__(self, run: Run, pages: int = 3, opens: float = 20, closes: float = 1e9) -> None:
        self.run, self.pages, self.opens, self.closes = run, pages, opens, closes
        self.now, self.racing, self.sent, self.early = 0.0, False, [], 0
        run.dir.mkdir(parents=True, exist_ok=True)

    def say(self, *lines: str) -> None:
        with self.run.log.open("a") as f:
            f.writelines(f"[host] {line}\n" for line in lines)

    def sleep(self, s: float) -> None:
        was, self.now = self.now, self.now + s
        if was < self.opens <= self.now:
            self.say("seq: enter TitleMenuMain frame 300 at 12.0 s")
        if was < self.opens + 6 <= self.now:
            self.say("seq: enter PartsSelectEx frame 600 at 18.0 s")

    def send(self, _run: Run, args: list[str]) -> str:
        if not self.opens <= self.now < self.closes:
            raise ctl.NotRunning("gone")
        self.sent.append(args[0])
        if args[0] == "press" and not self.racing:
            self.early += self.now < self.opens + 6
            self.pages -= 1
            if self.pages == 0:
                self.racing = True
                self.say("seq: enter IsSequenceFlag frame 900 at 30.0 s", "race: in a race at the start of IsSequenceFlag")
            elif self.pages > 0:
                self.say(f"seq: enter Page{self.pages} frame 700 at 20.0 s")
        elif args[0] == "finish":
            self.racing, self.pages = False, 2
            self.say("race: out of the race at the start of ChatUIReady")
        return "ctl: ok"


def driven(game: Game, out: Path, count: int = 2) -> tuple[races.Races, str]:
    r = races.Races(game.run, out, game.send, game.sleep, lambda: game.now)
    return r, races.drive(r, count, 12)


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run("r", tmp_path / "run")


def test_each_race_is_pictured_and_ended(run: Run, tmp_path: Path) -> None:
    game = Game(run)
    r, why = driven(game, tmp_path)
    assert why == "" and r.races == 2 and game.early == 0
    assert game.sent.count("finish") == 2 and game.sent.count("shot") == 8


def test_a_game_that_takes_long_to_open_is_waited_for(run: Run, tmp_path: Path) -> None:
    assert driven(Game(run, opens=70), tmp_path)[1] == ""
    assert "no title menu" in driven(Game(Run("s", run.dir), opens=500), tmp_path)[1]


def test_a_page_that_stays_stops_the_run(run: Run, tmp_path: Path) -> None:
    game = Game(run, pages=10**6)
    game.say = lambda *lines, say=game.say: say(*[s for s in lines if "Page" not in s])  # no screen after the first
    _, why = driven(game, tmp_path)
    assert why == "90 s on PartsSelectEx before race 1" and game.now < 200 and game.sent[-1] == "shot"


def test_a_game_that_closes_says_where(run: Run, tmp_path: Path) -> None:
    assert "the game ended on" in driven(Game(run, closes=60), tmp_path)[1]


def test_a_race_the_game_cannot_end_stops_the_run(run: Run, tmp_path: Path) -> None:
    """Game 1.0.0 has no order to end a race: the next one was waited for 90 s while the first went on."""
    game = Game(run)
    send = game.send
    answer = "race hacks: finish the race: not known for this game version"
    game.send = lambda r, args: (game.say(answer), "ctl: ok")[1] if args[0] == "finish" else send(r, args)
    _, why = driven(game, tmp_path)
    assert why == "race 1 cannot be ended: not known for this game version" and game.now < 100


def test_a_mode_that_drives_itself_is_left_alone_until_its_first_race(run: Run, tmp_path: Path) -> None:
    game = Game(run)

    def sleep(s: float) -> None:
        game.sleep(s)
        if not game.racing and "finish" not in game.sent and game.now > 60:   # the press script's own way there
            game.racing = True
            game.say("race: in a race at the start of IsSequenceFlag")

    r = races.Races(run, tmp_path, game.send, sleep, lambda: game.now, drives_itself=True)
    assert races.drive(r, 2, 12, end=6) == "" and r.races == 2
    assert "press" not in game.sent[:game.sent.index("finish")]
    assert game.sent.count("shot") == 8 + 6


def test_a_series_shorter_than_asked_is_said(run: Run, tmp_path: Path) -> None:
    """02/01/2027, e190teams: a VS series has 3 races; the fourth was the free roam behind the title menu."""
    game = Game(run)
    say = game.say

    def ends(*lines: str) -> None:
        say(*lines, *["race: in a race at the start of ChatUIReady"] * any("out of the race" in s for s in lines))

    game.say = ends
    assert driven(game, tmp_path)[1].startswith("the series ended after race 1")
