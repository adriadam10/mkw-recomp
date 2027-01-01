"""The report of tools/analisis/windows/prof_win.py on a small profile, with llvm's tools faked: with MKW_PROFILE_CPU each
thread's exact time is shared out among its samples, in ms a frame; what was done in a job of the engine's goes under the
job, on whichever thread, and the rest under the thread by its name, its role in the frame and, when others have the same,
its number; samples of threads without a line are said; the functions of Windows are named from the exports of a library
made here, one that has none by name is no error; a profile without times (every thread at every tick) is told in shares of
its samples, and one with call chains says who was calling a function.

Usage: uv run pytest tests/tools/analisis/windows/test_prof_win_report.py
"""

from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tools/analisis/windows"))
import prof_win  # noqa: E402

NM = "180001000 T f_7000001000\n180001200 T f_7000001200\n"
LIST = "name main+0x400 module {1}\n"
JOBS = (
    'K\t3\tjob\tffffffff\t7001\tmain+0x400\tmain+0x1100\t"Race"\t0\t0\t0\t0\t0\t0\n'
    "T\t1\t11\tWorker1\n"
    "R\t1\t1000.0000\t3,10000,20000,20000\n"
)
# 2 s, 100 frames: the thread 11 ran 400 ms in 4 samples, 3 of them in the job 3; the thread 12 did 100 ms of the job in
# one sample; "vk replay" 300 ms in 3 samples, one of them in a system call; 14 ran 200 ms and was never sampled
CPU = r"""mkw-prof 1
base 140000000
samples 8
window 2000000 1000 100
thread 11 4 0 5 400000 guest
thread 12 1 0 5 100000 guest
thread 13 3 0 3 300000 vk replay
thread 14 0 0 0 200000 -
module 1000000 10000 C:\mkw\mkwgame.dll
module 7000000 10000 {system}
module 9000000 10000 C:\Windows\System32\DriverStore\nvoglv64.dll
rip 1001010 2 5 11 3
rip 1001210 1 5 11 3
rip 1001210 1 5 11 0
rip 1001210 1 5 12 3
rip 1001010 1 3 13 0
rip 7002014 1 3 13 0
rip 9000100 1 3 13 0
"""


def dll(path: Path, exports: dict[int, str]) -> Path:
    """A PE32+ with nothing but one section that holds its export table."""
    va, raw, n = 0x1000, 0x400, len(exports)
    names, strings = b"", b""
    at = va + 40 + 10 * n
    for name in exports.values():
        names += struct.pack("<I", at + len(strings))
        strings += name.encode() + b"\0"
    table = struct.pack("<10I", 0, 0, 0, 0, 1, n, n, va + 40, va + 40 + 4 * n, va + 40 + 8 * n)
    table += struct.pack(f"<{n}I", *exports) + names + struct.pack(f"<{n}H", *range(n)) + strings
    head = bytearray(raw)
    struct.pack_into("<I", head, 0x3C, 0x80)
    struct.pack_into("<4sHHIIIHH", head, 0x80, b"PE\0\0", 0x8664, 1, 0, 0, 0, 240, 0)
    struct.pack_into("<II", head, 0x80 + 24 + 112, va, len(table))
    struct.pack_into("<8s4I", head, 0x80 + 24 + 240, b".rdata", len(table), va, len(table), raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(head) + table)
    return path


@pytest.fixture
def report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    def tools(argv, input="", **_):
        out = {"llvm-nm": NM, "llvm-objdump": "ImageBase  0000000180000000\n"}.get(Path(argv[0]).name)
        return subprocess.CompletedProcess(argv, 0, out if out else "??\n??:0\n" * len(input.split()), "")

    monkeypatch.setattr(prof_win.subprocess, "run", tools)
    system = dll(tmp_path / "Windows/System32/ntdll.dll", {0x2000: "ZwYieldExecution", 0x2020: "ZwClose", 0x100: "A"})
    # as Windows writes it: the reader looks for \Windows\System32\ in the path
    monkeypatch.setattr(
        prof_win, "exports", lambda p, read=prof_win.exports: read(system) if "ntdll" in str(p) else 1 / 0
    )

    def run(profile: str, *args: str) -> dict[str, list[str]]:
        (tmp_path / "p.prof").write_text(
            profile.replace("{system}", r"C:\Windows\System32\ntdll.dll"), encoding="utf-8"
        )
        (tmp_path / "jobs.txt").write_text(LIST, encoding="utf-8")
        (tmp_path / "jobs.txt.out").write_text(JOBS, encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["prof_win.py", str(tmp_path / "p.prof"), "--bin-dir", str(tmp_path), *args])
        prof_win.main()
        blocks = [b.splitlines() for b in capsys.readouterr().out.split("\n\n")]
        return {b[0]: [" ".join(x.split()) for x in b[1:]] for b in blocks}

    run.jobs = str(tmp_path / "jobs.txt.out")
    return run


def test_ms_a_frame_by_job_and_thread(report) -> None:
    out = report(CPU, "--jobs", report.jobs)
    head = next(iter(out))
    assert head == "8 samples, 8 in the Rips, 4 threads"
    assert out[head] == [
        "window: 2.0 s, 100 frames of 20.00 ms, 0.50 processors busy; a tick every 2.00 ms, 0.01 threads running in each"
    ]
    assert out["threads (ms of processor a frame, samples):"] == [
        "11 4.000 4 guest Worker1",
        "13 3.000 3 vk replay",
        "14 2.000 0 other 14",
        "12 1.000 1 guest",
    ]
    # 3 of the 4 samples of Worker1, 1 ms each, and the whole of the other thread
    assert out["module Race: 4.000 ms a frame, 50.0%"] == [
        "2.000 ms 50.0% f_7000001000 [mkwgame.dll]",
        "2.000 ms 50.0% f_7000001200 [mkwgame.dll]",
    ]
    assert out["guest Worker1: 1.000 ms a frame, 12.5%"] == ["1.000 ms 100.0% f_7000001200 [mkwgame.dll]"]
    assert sorted(out["vk replay: 3.000 ms a frame, 37.5%"]) == [
        "1.000 ms 33.3% [ntdll.dll] ZwYieldExecution",
        "1.000 ms 33.3% [nvoglv64.dll]",  # the driver's own exports say nothing
        "1.000 ms 33.3% f_7000001000 [mkwgame.dll]",
    ]
    assert out["modules:"][0] == "6.000 ms 75.0% mkwgame.dll"


def test_threads_of_one_name(report) -> None:
    # the render thread is a guest thread like 96 others: its functions were in one block with theirs
    more = "thread 21 1 0 2 100000 guest\nthread 22 1 0 7 50000 guest\nthread 23 1 0 5 50000 guest\nthread 24 1 0 5 50000 guest\n"
    more += "thread 25 1 0 1 50000 guest main\nthread 23 1 0 5 50000 -\n"
    more += "".join(f"rip 1001010 1 {r} {t} 0\n" for r, t in ((2, 21), (7, 22), (5, 23), (5, 24), (1, 25), (5, 77)))
    out = report(
        CPU.replace("thread 12 1 0 5 100000 guest", "thread 12 1 0 5 100000 loader").replace(
            "module 1000000", more + "module 1000000", 1
        )
    )
    rows = {x.split(maxsplit=3)[0]: x.split(maxsplit=3)[1:] for x in out["threads (ms of processor a frame, samples):"]}
    assert {k: v[2] for k, v in rows.items() if k > "20"} == {
        "21": "guest (render)", "22": "guest (MKW_PROFILE_HANDLE)", "23": "guest 23", "24": "guest 24", "25": "guest main",
    }  # fmt: skip
    assert rows["23"][:2] == ["1.000", "2"], "a number used again: the two together"
    assert "guest (render): 1.000 ms a frame, 9.1%" in out and "guest 24: 0.500 ms a frame, 4.5%" in out
    assert "1 samples (7.1%) are of threads the profile has no line for: they have no time here" in next(
        iter(out.values())
    )
    assert [k for k in report(CPU + more, "--only", "render") if " a frame" in k and "render" in k]


def test_a_library_without_names(tmp_path: Path) -> None:
    # one that exports by ordinal only: the table of names is at 0, which is in no section
    lib = dll(tmp_path / "a.dll", {0x2000: "ZwClose"})
    assert prof_win.exports(lib) == [(0x2000, "ZwClose")]
    data = bytearray(lib.read_bytes())
    struct.pack_into("<I", data, 0x400 + 32, 0)
    lib.write_bytes(bytes(data))
    module = (0x7000000, 0x10000, "C:\\Windows\\System32\\a.dll")
    read = prof_win.exports
    prof_win.exports = lambda _: read(lib)
    try:
        assert prof_win.system_names([module], {0x7002014}) == {}
    finally:
        prof_win.exports = read


def test_only_what_is_asked_for(report) -> None:
    out = report(CPU, "--jobs", report.jobs, "--only", "replay", "--top", "1")
    assert [k for k in out if "ms a frame," in k] == ["vk replay: 3.000 ms a frame, 37.5%"]
    assert len(out["vk replay: 3.000 ms a frame, 37.5%"]) == 1
    # without the jobs' file, a job is its number
    assert "job 3: 4.000 ms a frame, 50.0%" in report(CPU)


def test_a_profile_without_times(report) -> None:
    old = "\n".join(x.rsplit(" ", 2)[0] if x.startswith("rip") else x for x in CPU.splitlines() if "window" not in x)
    old = (
        old.replace(" 400000 guest", "")
        .replace(" 100000 guest", "")
        .replace(" 300000 vk replay", "")
        .replace(" 200000 -", "")
    )
    out = report(old)
    assert out["threads (samples, of them in mkw.exe):"][0] == "11 4 0 guest 11"
    # the shares of the role: the older profiles have no thread at each address
    assert out["guest: 5 samples, 62.5%"] == ["60.0% f_7000001200 [mkwgame.dll]", "40.0% f_7000001000 [mkwgame.dll]"]
    assert out["modules:"] == ["75.0% mkwgame.dll", "12.5% ntdll.dll", "12.5% nvoglv64.dll"]


def test_who_calls_a_function(report) -> None:
    chains = "stack 3 7002014 1001010 1001210\nstack 2 7002014 1001210\nstack 4 1001010 1001210\nstack 1 7002014\n"
    out = report(CPU + chains, "--callers", "Yield", "--callers", "f_7000001000")
    assert out["chains: 10 samples, 6 outside our code; by function and first one of ours:"] == [
        "30.0% [ntdll.dll] ZwYieldExecution <- f_7000001000",
        "20.0% [ntdll.dll] ZwYieldExecution <- f_7000001200",
        "10.0% [ntdll.dll] ZwYieldExecution <- -",
    ]
    assert out["Yield, called by (60.0% of all the samples):"] == [
        "50.0% f_7000001000 < f_7000001200",
        "33.3% f_7000001200",
        "16.7% -",
    ]
    assert out["f_7000001000, called by (40.0% of all the samples):"] == ["100.0% f_7000001200"]
