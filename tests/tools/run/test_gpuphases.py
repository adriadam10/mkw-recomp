"""tools/run/gpuphases.py over a small MKW_GPU_PHASES file: each phase's time a frame, idle and gaps apart, what the GPU
did during the run's late frames against the others (those the timer was off for left out), a frame's marks in order, phases
given one name added up; the draws of =draw are inside their passes and a last line cut short is left out.

Usage: uv run pytest tests/tools/run/test_gpuphases.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/run/gpuphases.py"
SPEC = importlib.util.spec_from_file_location("gpuphases", SCRIPT)
assert SPEC and SPEC.loader
gpuphases = importlib.util.module_from_spec(SPEC)
sys.modules["gpuphases"] = gpuphases
SPEC.loader.exec_module(gpuphases)

KEY = "c1020304" + "0" * 56
MS = 1000000
FILE = (
    "P\t7\tpass 640x360 layers 1 colour R8 depth -\n"
    f"P\t9\tcompute {KEY}\n"
    f"P\t11\tdraw vs {KEY} fs -\n"
    f"F\t10\t1000.000\t7,{4 * MS},30\t11,{3 * MS},1\t9,{MS},0,{MS // 2}\n"
    "P\t8\tpass 320x180 layers 1 colour R8 depth -\n"
    f"F\t11\t1005.500\t7,{4 * MS},30,0,{10 * MS}\t8,{2 * MS}\t9,{MS}\n"
    f"F\t12\t1022.500\t7,{4 * MS},30\t8,{20 * MS}\t9,{MS}\n"
    "F\t13\t1047.500\t7,40"
)


def file(tmp_path: Path, text: str = FILE) -> Path:
    p = tmp_path / "gpu.tsv"
    p.write_text(text, encoding="utf-8")
    return p


def run(*args: str | Path) -> list[str]:
    r = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, check=True)
    return r.stdout.splitlines()


def refused(*args: str | Path) -> str:
    r = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, check=False)
    assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
    return r.stderr


def test_ms_a_frame_by_phase(tmp_path: Path) -> None:
    out = run(file(tmp_path))
    # frames of 5.5, 7 and 25 ms, the second after 10 of nothing; frame 13 was being written when the run was killed
    assert out[0] == "3 frames: GPU busy 12.50 ms a frame (median 7.00, p99 25.00), idle 3.33"
    rows = {" ".join(x.split()[6:]): x.split()[:6] for x in out[2:]}
    assert rows == {
        "pass 640x360 layers 1 colour R8 depth -": ["4.000", "32.0%", "4.000", "4.000", "1.0", "30.0"],
        "pass 320x180 layers 1 colour R8 depth -": ["7.333", "58.7%", "2.000", "20.000", "0.7", "0.0"],
        "compute c1020304": ["1.000", "8.0%", "1.000", "1.000", "1.0", "0.0"],
        "between marks": ["0.167", "1.3%", "0.000", "0.500", "0.3", "0.0"],
    }


def test_late_frames_against_the_others(tmp_path: Path) -> None:
    # the slow pass of frame 12 is on the GPU while the game waits for it, in frame 13; rows 10 and 14 reach past the
    # file's time, and row 13 begins 1 ms before the pass's frame does
    frames = tmp_path / "frames.tsv"
    frames.write_text("frame\thost_ms\tinterval_us\n10\t1000\t16000\n11\t1006\t6000\n12\t1021.5\t15500\n13\t1047.5\t26000\n"
                      "14\t1064\t16500\n", encoding="utf-8")  # fmt: skip
    out = run(file(tmp_path), "--frames", frames, "--over", "20")
    at = out.index("1 of 3 frames over 20 ms (their interval): GPU busy 26.00 ms against 5.75")
    rows = {" ".join(x.split()[3:]): x.split()[:3] for x in out[at + 2 :]}
    assert rows == {
        "pass 320x180 layers 1 colour R8 depth -": ["20.000", "1.000", "+19.000"],
        "idle until the next part": ["0.000", "5.000", "-5.000"],
        "compute c1020304": ["2.000", "0.500", "+1.500"],
        "between marks": ["0.000", "0.250", "-0.250"],
        "pass 640x360 layers 1 colour R8 depth -": ["4.000", "4.000", "+0.000"],
    }
    frames.write_text("frame\thost_ms\tinterval_us\n10\t90000\t16000\n11\t90030\t30000\n", encoding="utf-8")
    assert "no moment in common" in refused(file(tmp_path), "--frames", frames, "--over", "20")


def test_a_frame_the_timer_was_off_for_is_left_out(tmp_path: Path) -> None:
    # MKW_PASS_TIMING=ab: frames 13 to 51 of the game were not timed; rows 14 and 52 lie partly there, row 30 wholly
    whole = FILE[: FILE.rindex("F\t13")]
    gpu = file(tmp_path, whole + f"F\t52\t2000.000\t7,{4 * MS},30\t9,{MS}\nF\t53\t2005.000\t7,{4 * MS},30\t9,{MS}\n")
    frames = tmp_path / "frames.tsv"
    frames.write_text("frame\thost_ms\tinterval_us\n12\t1021.5\t15500\n13\t1047.5\t26000\n14\t1064\t16500\n"
                      "30\t1500\t16000\n52\t2004\t16000\n53\t2010\t6000\n", encoding="utf-8")  # fmt: skip
    out = run(gpu, "--frames", frames, "--over", "20")
    assert "1 of 3 frames over 20 ms (their interval): GPU busy 26.00 ms against 6.00" in out


def test_late_frames_by_the_gpus_own_time(tmp_path: Path) -> None:
    assert "1 of 3 frames over 14 ms (of GPU)" in "\n".join(run(file(tmp_path), "--over", "14"))
    assert run(file(tmp_path), "--over", "99")[-1] == "0 of 3 frames over 99 ms (of GPU): nothing to compare"


def test_a_whole_race_against_its_late_frames(tmp_path: Path) -> None:
    # each phase added up once, not once a frame: with 10,658 frames of 60 phases that never ended (30/12/2026)
    reads = 0

    class Counted(dict):
        def get(self, *a):
            nonlocal reads
            reads += 1
            return super().get(*a)

    sums = [gpuphases.Sum(n, Counted({f"phase {k}": MS for k in range(20)})) for n in range(300)]
    out = gpuphases.late(sums, lambda s: s.number % 3 == 0, "late", 40)
    assert out[0] == "100 of 300 frames late: GPU busy 20.00 ms against 20.00" and len(out) == 22
    assert reads == 300 * 20


def test_one_frame_in_order(tmp_path: Path) -> None:
    assert [x.split(maxsplit=2) for x in run(file(tmp_path), "--frame", "11")[2:]] == [
        ["0.000", "10.000", "idle until the next part"],
        ["10.000", "4.000", "30  pass 640x360 layers 1 colour R8 depth -"],
        ["14.000", "2.000", "pass 320x180 layers 1 colour R8 depth -"],
        ["16.000", "1.000", "compute c1020304"],
    ]


def test_a_frame_the_file_does_not_have(tmp_path: Path) -> None:
    assert refused(file(tmp_path), "--frame", "1858").strip().endswith("which has 10 to 12")


@pytest.mark.parametrize("line", ["pass .*", "pass .*\t", "pass .*\t ", "pass (\tthe picture"])
def test_a_name_that_names_nothing_is_refused(tmp_path: Path, line: str) -> None:
    # every phase it matched was left out of the busy time, without a word
    names = tmp_path / "names.tsv"
    names.write_text(f"# what they are\n{line}\n", encoding="utf-8")
    assert f"{names}:2: " in refused(file(tmp_path), "--names", names)


def test_phases_of_one_name_are_added_up(tmp_path: Path) -> None:
    names = tmp_path / "names.tsv"
    names.write_text("# what they are\npass \\d+x\\d+\tthe picture\n", encoding="utf-8")
    sums = [gpuphases.add_up(f) for f in gpuphases.read(file(tmp_path), gpuphases.namer(names), 11, 12)]
    assert [(s.number, s.ns["the picture"], s.marks["the picture"]) for s in sums] == [(11, 6 * MS, 2), (12, 24 * MS, 2)]
