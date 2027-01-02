"""tools/run/framesim.py on a synthetic trace with a known answer: a serial pipeline (the game waits for the GPU to finish
its frame before the next) is given back as measured with nothing changed, and making the replay free or letting the
GPU start with the replay shortens it by what the arithmetic says.
Why: the simulator stands in for game runs; it must reproduce its own run before a variant from it means anything.

Usage: uv run pytest tests/tools/run/test_framesim.py
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/run"))

import framesim  # noqa: E402

MS = 1_000_000
GAME, REPLAY, GPU, DRAWS = 4 * MS, 6 * MS, 5 * MS, 1000   # GPU: 5 ms for 1000 draws


def serial_trace(path: Path, frames: int = 80) -> None:
    """Game: work, submit f, present f, wait for the GPU on f. Replay starts at the submit; the GPU after the replay."""
    rows = ["ns\tevent\ttid\ta\tb\tc"]
    t = 0
    for f in range(1, frames + 1):
        t += GAME
        rows.append(f"{t}\tsub\t1\t{f}\t1\t0")
        rows.append(f"{t}\trb\t2\t{f}\t1\t0")
        re = t + REPLAY
        rows.append(f"{re}\tre\t2\t{f}\t1\t0")
        ge = re + GPU
        rows.append(f"{re}\tgpu\t2\t{f}\t{re}\t{ge}")
        rows.append(f"{re}\tgpd\t2\t{f}\t{DRAWS}\t{GPU}")
        rows.append(f"{t + 1}\tpr\t1\t{f}\t0\t0")
        rows.append(f"{re + 1}\trp\t2\t{f}\t0\t0")
        rows.append(f"{t + 3}\twb\t1\t{f}\t0\t0")
        rows.append(f"{ge}\twe\t1\t{f}\t0\t0")
        t = ge
    rows.sort(key=lambda r: int(r.split("\t")[0]) if r[0].isdigit() else -1)
    path.write_text("\n".join(rows) + "\n")


@pytest.fixture
def trace(tmp_path: Path) -> framesim.Trace:
    p = tmp_path / "st.tsv"
    serial_trace(p)
    return framesim.read(str(p))


def median(xs):
    return sorted(xs)[len(xs) // 2]


def test_reproduces_its_run(trace):
    meas = framesim.intervals(framesim.measured_presents(trace), 5)
    base = framesim.intervals(framesim.simulate(trace, framesim.Opts()), 5)
    assert median(meas) == pytest.approx(15.0, abs=0.01)
    assert median(base) == pytest.approx(median(meas), abs=0.01)


def test_free_replay_and_overlap(trace):
    free = framesim.intervals(framesim.simulate(trace, framesim.Opts(replay_scale=0)), 5)
    assert median(free) == pytest.approx(9.0, abs=0.01)   # game 4 + GPU 5
    half_gpu = framesim.intervals(framesim.simulate(trace, framesim.Opts(gpu_ms=2.5)), 5)
    assert median(half_gpu) == pytest.approx(12.5, abs=0.01)
    no_wait = framesim.intervals(framesim.simulate(trace, framesim.Opts(no_wait=frozenset({0}))), 5)
    assert median(no_wait) < 15.0


def test_guest_wait_carries_the_change(tmp_path: Path):
    """The presenting thread (4) only waits for the main thread (1) to wake it after the GPU wait: the free replay must
    reach its presents through that guest wait."""
    rows = ["ns\tevent\ttid\ta\tb\tc"]
    t = 0
    for f in range(1, 60):
        t += GAME
        re, ge = t + REPLAY, t + REPLAY + GPU
        rows += [f"{t}\tsub\t1\t{f}\t1\t0", f"{t}\trb\t2\t{f}\t1\t0", f"{re}\tre\t2\t{f}\t1\t0",
                 f"{re}\tgpu\t2\t{f}\t{re}\t{ge}", f"{re}\tgpd\t2\t{f}\t{DRAWS}\t{GPU}",
                 f"{t + 1}\twb\t1\t{f}\t0\t0", f"{ge}\twe\t1\t{f}\t0\t0",
                 f"{t + 2}\tgwb\t4\t40\t0\t0", f"{ge + 10}\tgwk\t1\t40\t10\t0", f"{ge + 20}\tgwe\t4\t40\t10\t0",
                 f"{ge + 30}\tpr\t4\t{f}\t0\t0", f"{ge + 40}\trp\t2\t{f}\t0\t0"]
        t = ge + 10
    rows.sort(key=lambda r: int(r.split("\t")[0]) if r[0].isdigit() else -1)
    p = tmp_path / "g.tsv"
    p.write_text("\n".join(rows) + "\n")
    tr = framesim.read(str(p))
    base = framesim.intervals(framesim.simulate(tr, framesim.Opts()), 5)
    free = framesim.intervals(framesim.simulate(tr, framesim.Opts(replay_scale=0)), 5)
    assert median(base) == pytest.approx(15.0, abs=0.01)
    assert median(free) == pytest.approx(9.0, abs=0.01)


def test_polling_wake_does_not_anchor(tmp_path: Path):
    """A thread polling on a 1 ms timer (tid 5, guest 50: its waits time out) wakes the presenting thread once, at
    frame 30. Its wake is no fixed point: with a free replay that wait lasts as measured (one 15 ms frame) and the rest
    stay at 9 ms, instead of one frame catching back up to the measured time (st3, 28/11/2026: 837 ms in one frame
    and the mean unchanged)."""
    rows = ["ns\tevent\ttid\ta\tb\tc"]
    t = 0
    for f in range(1, 60):
        t += GAME
        re, ge = t + REPLAY, t + REPLAY + GPU
        waker = (5, 50) if f == 30 else (1, 10)
        rows += [f"{t}\tsub\t1\t{f}\t1\t0", f"{t}\trb\t2\t{f}\t1\t0", f"{re}\tre\t2\t{f}\t1\t0",
                 f"{re}\tgpu\t2\t{f}\t{re}\t{ge}", f"{re}\tgpd\t2\t{f}\t{DRAWS}\t{GPU}",
                 f"{t + 1}\twb\t1\t{f}\t0\t0", f"{ge}\twe\t1\t{f}\t0\t0",
                 f"{t + 2}\tgwb\t4\t40\t0\t0", f"{ge + 10}\tgwk\t{waker[0]}\t40\t{waker[1]}\t0",
                 f"{ge + 20}\tgwe\t4\t40\t{waker[1]}\t0",
                 f"{ge + 30}\tpr\t4\t{f}\t0\t0", f"{ge + 40}\trp\t2\t{f}\t0\t0"]
        t = ge + 10
    end = t
    for k in range(0, end // MS):   # the poller: timed waits of 1 ms, each one timing out
        rows += [f"{k * MS + 1}\tgwb\t5\t50\t0\t0", f"{(k + 1) * MS}\tgwe\t5\t50\t0\t1"]
    rows.sort(key=lambda r: int(r.split("\t")[0]) if r[0].isdigit() else -1)
    p = tmp_path / "poll.tsv"
    p.write_text("\n".join(rows) + "\n")
    tr = framesim.read(str(p))
    free = framesim.intervals(framesim.simulate(tr, framesim.Opts(replay_scale=0)), 5)
    assert max(free) < 15.1
    assert sum(free) / len(free) < 9.2


def test_core_given_up_by_a_timer_does_not_hold_the_game(tmp_path: Path):
    """The core the presenting thread (4) waits 20 us for comes from a timer's thread (3, every 15 ms on the measured
    clock): with a free replay the game runs ahead of that clock, and waiting for it would give the measured frame back
    (st6, 01/01/2027: no variant moved the mean). The trace starts in the middle of a wait, as one cut out does."""
    rows = ["ns\tevent\ttid\ta\tb\tc", "0\tgwe\t7\t70\t0\t1", "1\tcgk\t3\t99\t1\t0"]
    t = 0
    for f in range(1, 120):
        t += GAME
        re, ge = t + REPLAY, t + REPLAY + GPU
        rows += [f"{t}\tsub\t4\t{f}\t1\t0", f"{t}\trb\t2\t{f}\t1\t0", f"{re}\tre\t2\t{f}\t1\t0",
                 f"{re}\tgpu\t2\t{f}\t{re}\t{ge}", f"{re}\tgpd\t2\t{f}\t{DRAWS}\t{GPU}",
                 f"{t + 1}\twb\t4\t{f}\t0\t0", f"{ge}\twe\t4\t{f}\t0\t0",
                 f"{ge + 10}\tcwb\t4\t40\t0\t0", f"{ge + 20_000}\tcgk\t3\t40\t2\t0", f"{ge + 20_010}\tcwe\t4\t40\t2\t0",
                 f"{ge + 20_020}\tpr\t4\t{f}\t0\t0", f"{ge + 20_030}\trp\t2\t{f}\t0\t0"]
        t = ge + 20_020
    rows[1:] = sorted(rows[1:], key=lambda r: int(r.split("\t")[0]))
    p = tmp_path / "timer.tsv"
    p.write_text("\n".join(rows) + "\n")
    tr = framesim.read(str(p))
    free = framesim.intervals(framesim.simulate(tr, framesim.Opts(replay_scale=0)), 5)
    assert sum(free) / len(free) == pytest.approx(9.02, abs=0.05)


def test_core_wait_ends_with_its_holder(tmp_path: Path):
    """The presenting thread (4) wants the core the main thread (1) holds until its GPU wait is over: with a free replay
    the core comes 6 ms sooner and the frame is as much shorter, not as long as the wait was measured."""
    rows = ["ns\tevent\ttid\ta\tb\tc"]
    t = 0
    for f in range(1, 60):
        t += GAME
        re, ge = t + REPLAY, t + REPLAY + GPU
        rows += [f"{t}\tsub\t1\t{f}\t1\t0", f"{t}\trb\t2\t{f}\t1\t0", f"{re}\tre\t2\t{f}\t1\t0",
                 f"{re}\tgpu\t2\t{f}\t{re}\t{ge}", f"{re}\tgpd\t2\t{f}\t{DRAWS}\t{GPU}",
                 f"{t + 1}\twb\t1\t{f}\t0\t0", f"{ge}\twe\t1\t{f}\t0\t0",
                 f"{t + 2}\tcwb\t4\t40\t0\t0", f"{ge + 10}\tcgk\t1\t40\t2\t0", f"{ge + 20}\tcwe\t4\t40\t2\t0",
                 f"{ge + 30}\tpr\t4\t{f}\t0\t0", f"{ge + 40}\trp\t2\t{f}\t0\t0"]
        t = ge + 10
    rows.sort(key=lambda r: int(r.split("\t")[0]) if r[0].isdigit() else -1)
    p = tmp_path / "core.tsv"
    p.write_text("\n".join(rows) + "\n")
    tr = framesim.read(str(p))
    base = framesim.intervals(framesim.simulate(tr, framesim.Opts()), 5)
    free = framesim.intervals(framesim.simulate(tr, framesim.Opts(replay_scale=0)), 5)
    assert median(base) == pytest.approx(15.0, abs=0.01)
    assert median(free) == pytest.approx(9.0, abs=0.01)


def test_shared_cpu(trace):
    """CPU sharing (simulate_shared): with nothing changed the run is given back (its overlaps are the measured ones);
    with the game no longer waiting for the GPU its work overlaps the replay, so both take longer than without
    sharing (sim2-ahead35dry: the model's -8.8 ms against -4.18 measured)."""
    meas = framesim.intervals(framesim.measured_presents(trace), 5)
    same = framesim.intervals(framesim.simulate_shared(trace, framesim.Opts(share_game=1, share_replay=1)), 5)
    assert sum(same) / len(same) == pytest.approx(sum(meas) / len(meas), abs=0.01)
    free = framesim.Opts(no_wait=frozenset({0}))
    alone = framesim.intervals(framesim.simulate_shared(trace, free), 5)
    shared = framesim.intervals(framesim.simulate_shared(
        trace, framesim.Opts(no_wait=frozenset({0}), share_game=1, share_replay=1)), 5)
    assert sum(shared) / len(shared) > sum(alone) / len(alone) + 0.5


def test_fence_part(trace):
    """The game waits only for the part of the big submit that writes what it reads (--fence-frac): a fifth into the GPU,
    which starts after the replay here, leaves 4 + 6 + 1 ms; the copy at the submit (--submit-ms) adds its own time."""
    part = framesim.intervals(framesim.simulate(trace, framesim.Opts(fence_frac=0.2)), 5)
    copied = framesim.intervals(framesim.simulate(trace, framesim.Opts(fence_frac=0.2, submit_ms=1.5)), 5)
    assert median(part) == pytest.approx(11.0, abs=0.01)
    assert median(copied) == pytest.approx(12.5, abs=0.01)
