"""tools/run/memwatch.py, the memory census by zone of a running game, over a model /proc/PID/smaps, fdinfo and run log:

- each mapping's zone from its label or file: the runtime's "[anon:mkw ...]", glibc's malloc arenas and the heap, thread
  stacks, unlabelled memory below 2^39 (the game's) or above it, GPU mappings, driver libraries apart from the rest.
- Rss, Pss, Anonymous and Swap summed per zone; with --detail, that zone's mappings with their VmFlags and the mapping
  just below each.
- the amdgpu GTT and VRAM of the process, each DRM client once however many descriptors share it.
- the run's phase, the last "seq: enter" of its log read from where the previous sample stopped.
- --idle: of each zone's RAM, what the accessed bits say nobody touched since they were cleared, and its report by phase.
- --report: the process's peak (rss+swap, "=" rows left out) and per zone its value then, its max and its last.

memwatch.py is run from its text with __file__ in the repo (it finds tools/runner from there), so a copy with a fix
undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_memwatch.py
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import types

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/memwatch.py"


@pytest.fixture
def tool() -> dict:
    ns: dict = {"__file__": str(ROOT / "tools/run/memwatch.py"), "__name__": "memwatch_under_test"}
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), ns)
    return ns


@pytest.mark.parametrize(
    ("start", "path", "zone"),
    [
        (0x1000, "[anon:mkw guest heap]", "guest heap"),
        (0x1000, "[anon:mkw rt jit]", "rt jit"),
        (0x1000, "[anon:glibc: malloc arena]", "malloc"),
        (0x1000, "[anon:glibc: malloc]", "malloc"),
        (0x1000, "[anon:thread stack: 1234]", "thread stacks"),
        (0x1000, "[anon:radv bo 17]", "anon radv bo"),
        (0x1000, "[heap]", "malloc"),
        (0x1000, "[stack:42]", "thread stacks"),
        (0x1000, "[vdso]", "kernel vdso"),
        (0x1000, "", "guest unlabelled"),
        (1 << 39, "", "anon unlabelled"),
        (0x1000, "/dev/dri/renderD128", "gpu mapped"),
        (0x1000, "/memfd:xshmfence (deleted)", "gpu mapped"),
        (0x1000, "/usr/lib/libvulkan_radeon.so", "driver libvulkan_radeon"),
        (0x1000, "/usr/lib/libLLVM.so.20.1 (deleted)", "driver libLLVM"),
        (0x1000, "/usr/lib/libSDL3.so.0", "lib libSDL3"),
        (0x1000, "/home/u/mkw/build/mkw", "file mkw"),
        (0x1000, "/home/u/.cache/mesa_shader_cache/index (deleted)", "file index"),
    ],
)
def test_zones(tool: dict, start: int, path: str, zone: str) -> None:
    assert tool["zone_of"](start, path) == zone


SMAPS = """\
00001000-00003000 rw-p 00000000 00:00 0    [anon:mkw guest heap]
Rss:                8 kB
Pss:                8 kB
Anonymous:          8 kB
Swap:               0 kB
VmFlags: rd wr mr mw me ac
8000000000-8000400000 rw-p 00000000 00:00 0
Rss:             4096 kB
Referenced:      1024 kB
Pss:             2048 kB
Anonymous:       4096 kB
Swap:            1024 kB
VmFlags: rd wr mr mw me nr
8000400000-8000500000 r-xp 00000000 08:01 77    /usr/lib/libvulkan_radeon.so
Rss:              512 kB
Pss:              512 kB
Anonymous:          0 kB
Swap:               0 kB
VmFlags: rd ex mr mw me
8000500000-8000600000 rw-p 00000000 00:00 0
Rss:              100 kB
Pss:              100 kB
Anonymous:        100 kB
Swap:               0 kB
VmFlags: rd wr
8000600000-8000700000 rw-p 00000000 00:00 0
Rss:               20 kB
Pss:               20 kB
Anonymous:         20 kB
Swap:               0 kB
VmFlags: rd wr
00004000-00005000 rw-p 00000000 00:00 0    [anon:mkw guest heap]
Rss:                4 kB
Pss:                4 kB
Anonymous:          4 kB
Swap:               0 kB
VmFlags: rd wr
"""


def test_smaps_sums_per_zone_and_details_one(tool: dict) -> None:
    def fake_open(path: str, *a: object, **k: object) -> io.StringIO:
        assert path == "/proc/42/smaps"
        return io.StringIO(SMAPS)

    tool["open"] = fake_open
    maps: list = []
    zones = tool["smaps"](42, "anon unlabelled", maps)
    assert dict(zones) == {
        "guest heap": [12, 12, 12, 0, 0],
        "anon unlabelled": [4216, 2168, 4216, 1024, 1024],
        "driver libvulkan_radeon": [512, 512, 0, 0, 0],
    }
    # the second unlabelled one sits just above the driver: its "below" says whose it likely is
    assert maps == [
        [0x8000000000, 0x8000400000, 4096, 1024, "rd wr mr mw me nr", "[anon:mkw guest heap]"],
        [0x8000500000, 0x8000600000, 100, 0, "rd wr", "/usr/lib/libvulkan_radeon.so"],
        [0x8000600000, 0x8000700000, 20, 0, "rd wr", "/usr/lib/libvulkan_radeon.so"],  # the last named one below
    ]


def test_idle_memory_by_zone_and_phase(tool: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def sample(heap: int, malloc: int) -> dict[str, list[int]]:  # MiB touched, of 900 and 100 in RAM
        return {
            "guest heap": [900 << 10, 0, 0, 0, heap << 10],
            "malloc": [100 << 10, 0, 0, 0, malloc << 10],
            "gone": [0] * 5,
        }

    rows = tool["idle_rows"](sample(100, 90), 2, "Load")
    assert rows == "2\tLoad\tguest heap\t900\t800\n2\tLoad\tmalloc\t100\t10\n"
    rows += tool["idle_rows"](sample(300, 95), 8, "Load") + tool["idle_rows"](sample(700, 99), 30, "Race")
    tsv = tmp_path / "m.idle.tsv"
    tsv.write_text("since\tphase\tzone\trss\tidle\n" + rows, encoding="utf-8")
    tool["report"](tsv)
    out = capsys.readouterr().out.splitlines()
    assert "Load (8 s), Race (30 s)" in out[0]
    assert [line.split() for line in out[1:]] == [
        ["guest", "heap", "900", "in", "RAM", "600", "200"],
        ["total", "605", "201"],
    ]


def test_gpu_counts_each_client_once(tool: dict) -> None:
    fds = {
        "3": "drm-client-id: 7\ndrm-memory-gtt: 100 KiB\ndrm-memory-vram: 2000 KiB\n",
        "4": "drm-client-id: 7\ndrm-memory-gtt: 100 KiB\ndrm-memory-vram: 2000 KiB\n",  # the same client again
        "5": "drm-client-id: 9\ndrm-memory-gtt: 50 KiB\n",
        "6": "pos: 0\nflags: 02\n",  # not a DRM client
    }
    tool["os"] = types.SimpleNamespace(listdir=lambda d: list(fds) + ["8"], path=os.path)

    class FakePath:
        def __init__(self, p: str) -> None:
            self.fd = p.rsplit("/", 1)[1]

        def read_text(self) -> str:
            if self.fd not in fds:
                raise OSError("closed since the listing")
            return fds[self.fd]

    tool["Path"] = FakePath
    assert tool["gpu"](42) == (150, 2000)


def test_phase_follows_the_log(tool: dict, tmp_path: Path) -> None:
    log = tmp_path / "r.log"
    log.write_bytes(b"[host] seq: enter Title frame 1\n[host] seq: enter Menu frame 9\n[host] seq: enter Ra")
    state: dict = {}
    assert tool["phase_of"](log, state) == "Menu"  # the half-written line waits
    with log.open("ab") as f:
        f.write(b"ce frame 30\n[host] perf: frame 60\n")
    assert tool["phase_of"](log, state) == "Race"
    assert tool["phase_of"](log, state) == "Race"
    assert tool["phase_of"](tmp_path / "none.log", state) == "Race"
    assert state["seen"] == {"Title", "Menu", "Race"}  # one that began and ended between two samples was seen too


def test_report_peak_and_zones(tool: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tsv = tmp_path / "m.tsv"
    rows = [
        "t\tphase\tzone\trss\tpss\tanon\tswap",
        "0\tTitle\tguest heap\t100\t100\t100\t0",
        "0\tTitle\tmalloc\t50\t50\t50\t0",
        "0\tTitle\t=system\t9000\t0\t0\t0",  # left out of the process's total
        "5\tRace\tguest heap\t300\t300\t300\t20",
        "5\tRace\tmalloc\t40\t40\t40\t0",
        "5\tRace\tlib libtiny\t2\t2\t0\t0",  # under 8 MiB: not shown
        "10\tRace\tguest heap\t200\t200\t200\t0",
        "10\tRace\tmalloc\t60\t60\t60\t0",
    ]
    tsv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    tool["report"](tsv)
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "process peak (rss+swap) 362 MiB at 5 s (Race); last 260 MiB"
    body = [line.split() for line in out[2:-1]]
    assert body == [
        ["=system", "0", "9000", "9000", "0", "0", "s", "Title"],
        ["guest", "heap", "320", "300", "200", "20", "5", "s", "Race"],
        ["malloc", "40", "60", "60", "0", "10", "s", "Race"],
    ]


def test_report_without_samples(tool: dict, tmp_path: Path) -> None:
    tsv = tmp_path / "m.tsv"
    tsv.write_text("t\tphase\tzone\trss\tpss\tanon\tswap\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        tool["report"](tsv)
