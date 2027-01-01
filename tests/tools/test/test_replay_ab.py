"""tools/test/replay_ab.py: the runs' order, what it reads of a replay's log and its verdict.

Usage: uv run pytest tests/tools/test/test_replay_ab.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[3] / "tools/test/replay_ab.py"
spec = importlib.util.spec_from_file_location("replay_ab", SOURCE)
assert spec and spec.loader
ab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ab)


def test_each_pair_starts_with_the_other_side() -> None:
    assert ab.order(3) == list("ABBAAB")


def test_verdict_with_its_noise() -> None:
    a = [10.0, 10.2, 9.9, 10.1]
    assert "B faster" in ab.verdict(a, [x - 1 + d for x, d in zip(a, (0, 0.1, -0.1, 0))])
    assert "no difference past the noise" in ab.verdict(a, [10.3, 9.8, 10.1, 9.9])
    assert "too few to judge" in ab.verdict([10.0], [9.0])


def test_reads_the_times_of_a_log() -> None:
    log = (
        "[host] cap: frame 1857: submits 23024.9 ms (CPU 18208.8 ms)\n"
        "[host] cap: frame 1858: submits 534.6 ms (CPU 286.0 ms)\n[host] cap: frame 1859: submits 448.1 ms (CPU 270.0 ms)\n"
        "[host] vk: GPU ms per frame by pass size and compute program at frame 1857 (all 9000.00; compute 1.74 in 119.0 "
        "dispatches); outside 3000.00; uploads 5900.00 (60.0)\n"
        "[host] vk: GPU ms per frame by pass size and compute program at frame 1860 (all 3211.01; compute 1.74 in 119.0 "
        "dispatches); outside 3199.95; 1280x720 5.25 (11.5 passes)\n"
        "replay: f: state 7.7 s (4160 MiB of memory), 8 submits replayed in 200.0 ms, 4 presents, 0 validation errors\n"
    )
    assert ab.times(log) == {"cpu": 278.0, "wall": 491.35, "gpu": 11.06}
    assert ab.times("FATAL") == {}


@pytest.mark.parametrize("mode", ["serial", "par"])
def test_both_recordings_have_the_gpus_time_by_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str) -> None:
    envs: list[dict[str, str]] = []
    monkeypatch.setattr(
        ab.subprocess, "run", lambda *a, **k: envs.append(k["env"]) or ab.subprocess.CompletedProcess(a, 0, "", "")
    )
    monkeypatch.delenv("MKW_PASS_TIMING", raising=False)
    (tmp_path / "ab-A").mkdir()
    (tmp_path / f"ab-A/{mode}.log").write_text(
        "[host] perf: replay in chunks: 4 submissions (9.0 chunks, 700 draws each)\n"
        "replay: f: 8 submits replayed in 200.0 ms, 3 presents\n"
    )
    ab.replay(tmp_path, "ab-A", [], None, mode)
    ab.replay(tmp_path, "ab-A", ["MKW_PASS_TIMING=0"], None, mode)
    assert [e["MKW_PASS_TIMING"] for e in envs] == ["1", "0"] and envs[0]["MODES"] == mode


def test_a_replay_that_stayed_serial_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    line = "[host] perf: replay in chunks: {} submissions (0.0 chunks, 0 draws each)\n"
    end = "replay: f: 8 submits replayed in 200.0 ms, 3 presents\n"
    (tmp_path / "ab-A").mkdir()
    monkeypatch.setattr(ab.subprocess, "run", lambda *a, **k: ab.subprocess.CompletedProcess(a, 0, "", ""))
    log = tmp_path / "ab-A/par.log"
    log.write_text(line.format(0) + end)
    with pytest.raises(SystemExit, match="no submission went in chunks"):
        ab.replay(tmp_path, "ab-A", [], None, "par")
    log.write_text(line.format(4) + line.format(0) + end)  # the count starts again after each line
    assert ab.replay(tmp_path, "ab-A", [], None, "par").endswith(end)


@pytest.mark.parametrize("mode", ["serial", "par"])
def test_a_timer_that_measured_something_else_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str) -> None:
    # before 30/12/2026: the first frame in the mean, no copies nor uploads. Against it B was "faster" with a narrow interval
    old = (
        "[host] vk: GPU ms per frame by pass size and compute program at frame 3 (all 9.10; compute 1.74 in 119.0 dispatches); "
        "outside 2.00; 1280x720 5.25 (11.5 passes)\n"
    )
    new = (
        "[host] vk: GPU ms per frame outside passes and programs at frame 3: idle until the next part 1.50 (2.0); between "
        "marks 0.50 (3.0)\n"
    )
    end = "[host] perf: replay in chunks: 4 submissions\nreplay: f: 8 submits replayed in 200.0 ms, 3 presents\n"
    (tmp_path / "ab-B").mkdir()
    monkeypatch.setattr(ab.subprocess, "run", lambda *a, **k: ab.subprocess.CompletedProcess(a, 0, "", ""))
    log = tmp_path / f"ab-B/{mode}.log"
    log.write_text(old + end)
    with pytest.raises(SystemExit, match="another measure"):
        ab.replay(tmp_path, "ab-B", [], None, mode)
    for text in (old + new + end, end):
        log.write_text(text)
        assert ab.replay(tmp_path, "ab-B", [], None, mode) == text


def test_a_serial_replay_refuses_the_settings_of_chunks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[str] = []
    monkeypatch.setattr(ab, "replay", lambda *a: ran.append(a[-1]) or "")
    monkeypatch.setattr("sys.argv", ["replay_ab.py", "race", "--b", "MKW_REPLAY_PAR_COST=1", "--pairs", "0"])
    with pytest.raises(SystemExit):
        ab.main()
    assert not ran and "add --par" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", ["replay_ab.py", "race", "--par", "--b", "MKW_REPLAY_PAR_COST=1", "--pairs", "0"])
    ab.main()
    assert ran == ["par", "par"]


def test_a_repeated_side_keeps_every_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(ab, "replay", lambda *a: seen.append(a[2]) or "")
    argv = ["replay_ab.py", "race", "--a", "MKW_X=1", "--a", "MKW_Y=0", "--b", "MKW_X=1", "MKW_Y=1", "--pairs", "0"]
    monkeypatch.setattr("sys.argv", argv)
    ab.main()
    assert seen == [["MKW_X=1", "MKW_Y=0"], ["MKW_X=1", "MKW_Y=1"]]
