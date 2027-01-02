"""The run defaults and checks of tools/runner/launch.py, without starting a game:

- make_plan: race kinds and measuring runs (A/B, simulated GPU) at MKW_FPS=60 (a288b754: only A/B runs had it, and a
  race under `auto` changed its interval 218 times a minute), frame generation off, WORLD_SECS past MKW_SEQ_EXIT;
  a value the caller set is kept.
- common_env: another binary (MKW_RUN_BIN) writes its own resolution overlay instead of build/'s (61301495).
- ini_inherited: what a run takes from the mkw.ini beside its binary, the launcher's section and the keys the run sets
  left out, so nothing is inherited unseen (e247246e: framegen = auto measured 108 ms frames).
- prepare: the log of the run before with that name goes, as its other files do.
- race_env, default, cpu_ticks, and refusals for a script binary (the questions asked before any host check).

Usage: uv run pytest tests/tools/runner/test_launch.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/runner"))
import launch  # noqa: E402
from paths import Run  # noqa: E402

FAKE = str(ROOT / "tests/_lib/fake_mkw.py")


@pytest.fixture(autouse=True)
def run_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MKW_RUN_DIR", str(tmp_path / "run"))


def test_default_like_the_shell() -> None:
    env = {"A": "", "B": "x"}
    launch.default(env, "A", "1")
    launch.default(env, "B", "2")
    launch.default(env, "C", "3")
    assert env == {"A": "1", "B": "x", "C": "3"}
    env = {"A": ""}
    launch.default(env, "A", "1", if_empty=False)  # ${A-1}: set but empty stays
    assert env == {"A": ""}


@pytest.mark.parametrize("kind", ["race", "tt", "gp"])
def test_race_runs_at_60_fps(kind: str) -> None:
    plan = launch.make_plan(f"t-{kind}", kind, None, {"MKW_RUN_BIN": FAKE})
    assert plan.env["MKW_FPS"] == "60" and plan.env["MKW_FRAMEGEN"] == "off"
    assert int(plan.env["WORLD_SECS"]) == int(plan.env["MKW_SEQ_EXIT"]) + 30
    assert plan.seconds >= 240


def test_measuring_runs_at_60_and_live_free() -> None:
    assert launch.make_plan("t-ab", "live", None, {"MKW_RUN_BIN": FAKE, "MKW_AB": "30"}).env["MKW_FPS"] == "60"
    assert launch.make_plan("t-sim", "live", None, {"MKW_RUN_BIN": FAKE, "MKW_GPU_SIM": "1"}).env["MKW_FPS"] == "60"
    live = launch.make_plan("t-live", "live", None, {"MKW_RUN_BIN": FAKE})
    assert "MKW_FPS" not in live.env and live.seconds == 900 and not live.perf
    kept = launch.make_plan("t-kept", "race", None, {"MKW_RUN_BIN": FAKE, "MKW_FPS": "30", "MKW_FRAMEGEN": "2x"})
    assert kept.env["MKW_FPS"] == "30" and kept.env["MKW_FRAMEGEN"] == "2x"


def test_race_env_kinds() -> None:
    tt: dict[str, str] = {}
    launch.race_env(tt, "tt")
    assert tt["MKW_QUICK_RACE"] == "tt" and tt["MKW_SEQ_UNTIL"] == "ReadyRace" and tt["MKW_SEED"] == "1"
    gp: dict[str, str] = {}
    launch.race_env(gp, "gp")
    assert gp["MKW_SEQ_UNTIL"] == "-WaitIntroMovie,IsSequenceFlag" and "MKW_INPUT_SCRIPT" not in gp
    race: dict[str, str] = {"RACE_SECS": "45"}
    launch.race_env(race, "race")
    assert race["MKW_INPUT_SCRIPT"] == "tools/run/press-race.txt" and race["MKW_SEQ_EXIT"] == "45"


def test_another_binary_writes_its_own_overlay() -> None:
    own: dict[str, str] = {}
    launch.common_env(own, Run("t-own"))
    assert own["MKW_ROMFS_PATCHES"] == "build/romfs-res" and own["MKW_RESOLUTION"] == "720"
    other = {"MKW_RUN_BIN": "/opt/setup-1.9.0/mkw"}
    launch.common_env(other, Run("t-other"))
    assert other["MKW_ROMFS_PATCHES"] == "0"  # romfs_res.c writes it from MKW_RESOLUTION (g190b)
    same = {"MKW_RUN_BIN": str(ROOT / "build/mkw")}
    launch.common_env(same, Run("t-same"))
    assert same["MKW_ROMFS_PATCHES"] == "build/romfs-res"
    for asked in ({"MKW_RESOLUTION": "1080"}, {"MKW_VR_RESOLUTION": "headset"}):  # build/'s holds 720 lines (vrhead)
        lines = dict(asked)
        launch.common_env(lines, Run("t-lines"))
        assert lines["MKW_ROMFS_PATCHES"] == "0"


def test_ini_inherited(tmp_path: Path) -> None:
    (tmp_path / "mkw.ini").write_text(
        "# comment\nframegen = auto\nfps=30\n; also\n[launcher]\nwindow = big\n[game]\nresolution = 1080\n"
    )
    got = launch.ini_inherited(tmp_path / "mkw", {"MKW_FPS": "60"})
    assert got == {"framegen": "auto", "resolution": "1080"}  # fps set by the run, the launcher's own left out
    assert launch.ini_inherited(tmp_path / "none" / "mkw", {}) == {}


def test_cpu_ticks() -> None:
    assert launch.cpu_ticks("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4\n") == (150, 1000)


def test_windows_is_asked_without_a_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    def signal(*_: int) -> None:
        raise AssertionError("os.kill(pid, 0) is a Ctrl+C on Windows")

    with monkeypatch.context() as m:
        m.setattr(launch.os, "name", "nt")
        m.setattr(launch.os, "kill", signal)
        m.setattr(launch, "windows_process_alive", lambda pid: pid == 7)
        said = launch.alive(7), launch.alive(8)
    assert said == (True, False)


def test_a_held_machine_refuses_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hold = tmp_path / "build/run/hold"
    hold.parent.mkdir(parents=True)
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    monkeypatch.setattr(launch.need, "refusals", lambda *_a, **_k: [])
    hold.write_text(f"{os.getpid()} a queue of merges would stop\n")
    said = launch.refusals(Run("t-hold"), Path(FAKE), {})
    assert said == ["a queue of merges would stop; MKW_RUN_ANYWAY=1 starts the run all the same"]
    assert not launch.refusals(Run("t-hold"), Path(FAKE), {"MKW_RUN_ANYWAY": "1"})
    hold.write_text("999999999 ended long ago\n")
    assert launch.held(hold) is None and launch.held(tmp_path / "none") is None


def test_refusals_for_a_script_binary(tmp_path: Path) -> None:
    run = Run("t-ref")
    base = {"MKW_RUN_NEED": "race: a test of the refusals"}
    out = launch.refusals(run, Path(FAKE), {**base, "CLAUDECODE": "1"})
    assert any("MKW_RUN_WHY" in x for x in out)
    out = launch.refusals(run, Path(FAKE), {**base, "CLAUDECODE": "1", "MKW_RUN_WHY": "w", "MKW_AB": "30"})
    assert any("expect=LO..HI" in x for x in out)
    out = launch.refusals(run, Path(FAKE), {**base, "MKW_AB": "2", "MKW_REPORT_AT_SUBMIT": "ab"})
    assert any("MKW_REPORT_AT_SUBMIT" in x for x in out)
    assert not launch.is_runtime(Path(FAKE)) and not launch.is_runtime(tmp_path / "missing")


UNITS = ["job-build.service loaded active running [systemd-run] uv run tools/build/build.py", "job-race.scope loaded active running race",
         "job-winbuild.service loaded active running [remote] job"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="a run's control FIFO: launch.py starts games on Linux only")
def test_a_run_starts_without_the_log_of_the_one_before() -> None:
    plan = launch.make_plan("t-again", "live", None, {"MKW_RUN_BIN": FAKE})
    plan.run.dir.mkdir(parents=True)
    plan.run.log.write_text("[host] seq: enter PartsSelectEx frame 524 at 16.0 s\n")
    launch.prepare(plan)
    assert not plan.run.log.exists()   # empty, it told watch.py that the game had started (test_doomed.py)


# a run beside other jobs: refused from a shell, let through inside its own job, where the queue gave it the turn
def test_a_shell_waits_for_the_jobs() -> None:
    cgroup = "0::/user.slice/user-1000.slice/session.scope\n"
    assert launch.other_jobs(UNITS, cgroup) == ["job-build.service", "job-race.scope"]


def test_a_queued_run_has_its_turn() -> None:
    assert launch.other_jobs(UNITS, "0::/user.slice/app.slice/job-build.service\n") == []


def test_stop_checks_the_runtime_schedule_when_ab_is_only_in_ini(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_abstat import from_ini, series

    plan = launch.make_plan("t-ini", "live", None, {"MKW_AB_TARGET": "1", "MKW_AB_MIN_PAIRS": "4"})
    plan.run.dir.mkdir(parents=True, exist_ok=True)
    send = Mock()
    monkeypatch.setattr(launch.ctl, "send", send)
    done = Mock()
    done.wait.side_effect = [False, True]
    plan.run.frames.write_text(series(180, noise_ms=0))
    launch.ab_stop(plan, done)
    send.assert_not_called()
    done.wait.side_effect = [False, True]
    plan.run.frames.write_text(from_ini())
    launch.ab_stop(plan, done)
    send.assert_called_once_with(plan.run, ["exit"], timeout=5)
    assert "ab2 interval" in plan.stop_note[0]
