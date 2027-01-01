"""tools/run/gamejobs.py over a small MKW_GAME_JOBS file: a job named by its function, by what its owner holds or by its
thread, a time without what ran inside it, however much that is, frames from the span or from the run's rows, whole ones
only between two moments, late frames against the others, the chain of jobs a frame waited for, one frame in order; records
lost and records without a kind are said and a last line cut short is left out.

Usage: uv run pytest tests/tools/run/test_gamejobs_report.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/run/gamejobs.py"

LIST = """# the engine
jobs main+0x100 awake
span main+0x200 frame
name main+0x400 module {1}
name main+0x500 {3}, phase {2}
name main+0x480 {4"}: {3"}
name main+0x1200 Actor
waits awake
waits module UI
"""
# Frames of 10 and 20 ms on the main thread, a worker that helps: in each the module Race (main, 2 ms), then the actors on
# the worker (3 ms, and 13 in the second, beside the module Water on another), then the module UI on main. After a while
# without recording, a frame of 7 ms
FILE = (
    "K\t1\tspan\tmain+0x200\tframe\t-\n"
    "K\t2\tspan\tmain+0x100\tawake\t-\n"
    'K\t3\tjob\tffffffff\t7001\tmain+0x400\tmain+0x1100\t"Race"\t0\t0\t0\t0\t0\t0\n'
    "K\t4\tjob\tffffffff\t7101\tmain+0x500\tmain+0x1180\t0\t5\t7200>main+0x1200\t0\t0\t0\t0\n"
    'K\t5\tjob\tffffffff\t7201\tmain+0x400\tmain+0x1100\t"UI"\t0\t0\t0\t0\t0\t0\n'
    'K\t6\tjob\tffffffff\t7301\tmain+0x480\tmain+0x1300\t0\t0\t7400>main+0x1200\t7500>main+0x1280="Kart"\t0\t0\t0\n'
    'K\t7\tjob\tffffffff\t7601\tmain+0x400\tmain+0x1100\t"Water"\t0\t0\t0\t0\t0\t0\n'
    "T\t1\t900\t-\nT\t2\t901\t-\nT\t2\t901\tWorker1\nT\t3\t902\t-\n"
    # kind,start,wall,cpu in 100 ns; the frame's own record comes after what ran inside it
    "R\t1\t1000.0000\t3,10000,20000,20000\t5,61000,20000,10000\t1,0,100000,50000\n"
    "R\t2\t1000.0000\t4,30500,30000,30000\t2,30000,31000,30500\n"
    "R\t1\t1010.0000\t3,10000,20000,20000\t5,161000,20000,10000\t1,0,200000,60000\n"
    "D\t2\t7\n"
    "R\t2\t1010.0000\t4,30500,130000,30000\t2,30000,131000,30500\t6,170500,10000,10000\n"
    "R\t3\t1015.0000\t7,0,50000,50000\n"
    "R\t1\t1100.0000\t1,0,70000,1000\n"
    "R\t1\t1107.0000\t1,0,9"
)
ACTORS, RACE, UI, KART = "Actor, phase 5", "module Race", "module UI (waits)", "Kart: ?"
WATER = "module Water"


def run(tmp_path: Path, *args: str | Path, text: str = FILE, check: bool = True) -> list[str]:
    (tmp_path / "jobs.txt").write_text(LIST, encoding="utf-8")
    (tmp_path / "jobs.txt.out").write_text(text, encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), str(tmp_path / "jobs.txt.out"), *map(str, args)]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert (r.returncode == 0) == check, r.stderr
    return (r.stdout if check else r.stderr).splitlines()


def rows(lines: list[str], cells: int) -> dict[str, list[str]]:
    return {" ".join(x.split()[cells:]): x.split()[:cells] for x in lines}


def test_ms_a_frame_of_each(tmp_path: Path) -> None:
    out = run(tmp_path)
    assert out[0] == "3 frames of 12.33 ms, 7 records LOST (Worker1)"
    gap = out.index("")
    # cpu, share, wall, median, p99, times: without what ran inside it, so a thread's add up to its own time
    assert rows(out[2:gap], 6) == {
        ACTORS: ["2.000", "25.9%", "5.333", "3.000", "13.000", "0.7"],
        "frame": ["1.700", "22.0%", "9.667", "7.000", "16.000", "1.0"],
        RACE: ["1.333", "17.2%", "1.333", "2.000", "2.000", "0.7"],
        UI: ["0.667", "8.6%", "1.333", "2.000", "2.000", "0.7"],
        WATER: ["1.667", "21.6%", "1.667", "0.000", "5.000", "0.3"],
        KART: ["0.333", "4.3%", "0.333", "0.000", "1.000", "0.3"],
        "awake (waits)": ["0.033", "0.4%", "0.067", "0.100", "0.100", "0.7"],
    }
    assert rows(out[gap + 2 :], 3) == {
        "thread 900": ["3.700", "12.333", "2.3"],
        "Worker1": ["2.367", "5.733", "1.7"],
        "thread 902": ["1.667", "1.667", "0.3"],
    }


def test_frames_of_the_run(tmp_path: Path) -> None:
    frames = tmp_path / "frames.tsv"
    # the presents, 2 ms after the game's frames; then one without a record and one past the last record: left out
    rows_ = "70\t1012.0\t10000\n71\t1032.0\t20000\n72\t1042.0\t10000\n73\t1108.0\t7500\n"
    frames.write_text("frame\thost_ms\tinterval_us\n" + rows_, encoding="utf-8")
    out = run(tmp_path, "--frames", frames, "--over", "15")
    assert out[0].startswith("2 frames of 15.00 ms")
    at = out.index("1 of 2 frames over 15 ms")
    # wall in it, in the others, more, cpu in it, in the others
    assert rows(out[at + 2 :], 5)[ACTORS] == ["13.000", "3.000", "+10.000", "3.000", "3.000"]
    assert run(tmp_path, "--over", "99")[-1] == "0 of 3 frames over 99 ms: nothing to compare"


def test_an_outer_record_with_more_jobs_than_a_line(tmp_path: Path) -> None:
    # 600 jobs of 0.1 ms over three lines, then what they ran inside of, which has 1 ms of its own
    jobs = [f"\t3,{1000 * i},1000,1000" for i in range(600)]
    lines = [f"R\t1\t1000.0000{''.join(jobs[i : i + 256])}" for i in (0, 256, 512)]
    out = run(tmp_path, text="\n".join([*FILE.splitlines()[:9], *lines]) + "\t1,0,610000,610000\n")
    assert out[0] == "1 frames of 61.00 ms"
    assert {k: v[2] for k, v in rows(out[2 : out.index("")], 6).items()} == {RACE: "60.000", "frame": "1.000"}


def test_whole_frames_between_two_moments(tmp_path: Path) -> None:
    # the worker's records of both frames in one line, that begins before the first moment
    ours = [x for x in FILE.splitlines() if x.startswith("R\t2")]
    joined = ours[0] + "\t4,130500,130000,30000\t2,130000,131000,30500\t6,270500,10000,10000"
    text = FILE.replace(ours[0], joined).replace(ours[1] + "\n", "")
    out = run(tmp_path, "--from", "1010", "--to", "1035", text=text)
    assert out[0].startswith("1 frames of 20.00 ms, 7 records LOST")
    assert run(tmp_path, "--from", "1090", text=text)[0] == "1 frames of 7.00 ms", "those lost before are not its own"
    table = rows(out[2 : out.index("")], 6)
    assert {k: table[k][2] for k in (ACTORS, RACE, KART)} == {ACTORS: "13.000", RACE: "2.000", KART: "1.000"}
    frames = tmp_path / "frames.tsv"
    frames.write_text("frame\thost_ms\tinterval_us\n70\t1012\t10000\n71\t1032\t20000\n72\t1042\t10000\n", encoding="utf-8")
    assert run(tmp_path, "--from", "1010", "--frames", frames, text=text)[0].startswith("1 frames of 20.00 ms")
    assert run(tmp_path, "--from", "1011", "--to", "1035", text=text, check=False) == ["no whole frame there"]


def test_a_kind_named_by_its_thread(tmp_path: Path) -> None:
    text = FILE.replace("K\t2\tspan\tmain+0x100\tawake", "K\t2\tspan\tmain+0x600\t{thread} at work")
    text = text.replace("6,170500,10000,10000", "2,170500,10000,10000")
    out = run(tmp_path, "--chain", text=text)
    assert sum(x.endswith(" Worker1 at work") for x in out) == 2, "in the table and in the chain"
    assert "3.000 3.100 0.100 0.050 Worker1 at work" in [" ".join(x.split()) for x in run(tmp_path, "--frame", "0", text=text)]


def test_records_without_a_kind_are_said(tmp_path: Path) -> None:
    out = run(tmp_path, text=FILE.replace("\t7,0,50000", "\t0,0,50000"))
    assert out[0].startswith("1 records have no kind") and out[1].startswith("3 frames")


def test_what_a_frame_waited_for(tmp_path: Path) -> None:
    out = run(tmp_path, "--chain")
    # back from the end, past UI that only waited: in the second frame Kart, which followed the actors; the actors, and Race
    # that ended just before them; not Water, which ended while the actors ran. The last frame has nothing but itself
    at = next(i for i, x in enumerate(out) if x.startswith("the chain"))
    assert out[at] == "the chain: 9.33 ms a frame of jobs, 2.33 between them"
    assert rows(out[at + 1 :], 1) == {ACTORS: ["5.333"], "frame": ["2.333"], RACE: ["1.333"], KART: ["0.333"]}


def test_one_frame_in_order(tmp_path: Path) -> None:
    assert [" ".join(x.split()) for x in run(tmp_path, "--frame", "0")] == [
        "at ms own own cpu",
        "thread 900:",
        "0.000 10.000 6.000 2.000 frame",
        "1.000 2.000 2.000 2.000 module Race",
        "6.100 2.000 2.000 1.000 module UI (waits)",
        "Worker1:",
        "3.000 3.100 0.100 0.050 awake (waits)",
        f"3.050 3.000 3.000 3.000 {ACTORS}",
    ]
