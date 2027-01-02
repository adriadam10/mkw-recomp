"""prepare.py from the first step to the last, as the package runs it, on a game of our own (tests/_lib/synthgame.py): the
library it builds runs and gives the right numbers, a second setup does nothing again, a code mod that changes one
instruction compiles that function's chunk alone, and the swap of an update set up beside does not check the copy again.

The runtime (mkw --verify, --gpu-key, --prewarm) and glslc are stand-ins, and the copy has no shaders, so those steps run
nearly empty.

Usage: uv run pytest tests/tools/prepare/test_prepare_synthetic.py
"""

from __future__ import annotations

import json
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys

import buildcache
import pytest
import srccut
import synthgame

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/build")]
import build  # noqa: E402
import dist  # noqa: E402
from nso import Nso  # noqa: E402

CC = synthgame.clang()
pytestmark = [
    pytest.mark.skipif(sys.platform != "linux" or platform.machine() != "x86_64", reason="runs the library: Linux x86-64"),
    pytest.mark.skipif(CC is None, reason="no clang with the AArch64 target"),
]
RUNTIME = """#!/bin/sh
echo "$1" >> "$(dirname "$0")/asked"
case $1 in
    --verify) echo "verify: 2 files, 0 damaged" ;;
    --prewarm) ;;
    --gpu-key) cat "$(dirname "$0")/gpu" || exit 1 ;;
    *) exit 1 ;;
esac
"""
# The runners have no glslc, and the setup compiles one shader of its own: any SPIR-V will do, since nothing draws
GLSLC = """#!/bin/sh
while [ "$1" != -o ]; do shift; done
printf '\\003\\002\\043\\007' > "$2"
"""


class Setup:
    """An installed package with the synthetic game's copy beside it."""

    def __init__(self, top: Path) -> None:
        self.src, self.game, self.top = top / "app/setup/src", top / "my games/mkw", top
        dist.copy_sources(self.src)
        synthgame.know_version(self.src)
        self.game.mkdir(parents=True)
        (self.game / "mkw").write_text(RUNTIME)
        (self.game / "mkw").chmod(0o755)
        self.glslc = top / "glslc"
        self.glslc.write_text(GLSLC)
        self.glslc.chmod(0o755)
        self.labels = synthgame.write(top / "dump", CC)

    def prepare(self, *more: str) -> list[str]:
        """The events the start screen reads; what was compiled, in self.log."""
        env = srccut.clean_env()
        env |= {"https_proxy": "http://127.0.0.1:9", "no_proxy": ""}  # offline: the gamepad list is optional
        p = subprocess.run(
            [sys.executable, str(self.src / "tools/prepare/prepare.py"), "--source", str(self.top / "dump"), "--game", str(self.game),
             "--cc", CC, "--glslc", str(self.glslc), "--jobs", "2", *more],
            capture_output=True, text=True, env=env, timeout=600,
        )  # fmt: skip
        self.log = (self.game / "logs/setup.log").read_text(encoding="utf-8")
        assert p.returncode == 0, f"{p.stdout[-2000:]}\n{p.stderr[-2000:]}\n{self.log[-4000:]}"
        return p.stdout.splitlines()

    def call(self, n: int, image_patch: tuple[int, bytes] | None = None) -> int:
        """main(n) of the library the setup left in the game folder."""
        image, base = bytearray(Nso(str(self.game / "exefs/main")).image), 0x7000000000
        if image_patch:
            image[image_patch[0] : image_patch[0] + len(image_patch[1])] = image_patch[1]
        for i, name in enumerate(synthgame.FUNCTIONS):  # the loader's part: the relocations
            struct.pack_into("<Q", image, synthgame.TABLE + 8 * i, base + self.labels[name])
        (self.top / "image.bin").write_bytes(image)
        host = self.top / "host"
        if not host.exists():
            flags = [f for f in build.GEN_FLAGS if f.startswith("-m")]
            buildcache.build([CC, "-std=gnu11", *flags, "-rdynamic", f"-I{ROOT / 'runtime/cpu'}", f"-I{ROOT / 'runtime/core/boot'}",
                            str(Path(__file__).with_suffix(".c")), "-ldl"], host)  # fmt: skip
        r = subprocess.run([str(host), str(self.game / "mkwgame.so"), str(self.top / "image.bin"), str(self.labels["main"]), str(n)],
                           capture_output=True, text=True, timeout=60)  # fmt: skip
        assert r.returncode == 0, r.stderr
        return int(r.stdout)


def test_the_whole_setup_then_nothing_then_one_chunk(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    events = s.prepare()
    assert events[-1] == "done"
    assert [e.split()[1] for e in events if e.startswith("step ")][:5] == ["check", "exefs", "romfs", "generate", "compile"]
    assert (s.game / "romfs/Data/b c.txt").read_text() == "a name with a space\n"
    for n in (1, 7, 1000):
        assert s.call(n) == synthgame.result(n)
    compiled = int(re.search(r"compile: (\d+) of \d+ units", s.log)[1])
    assert compiled >= 4  # the small functions, `big`, main's table and modules.c

    events = s.prepare()
    assert events[-1] == "done"
    assert {"skip generate", "skip compile", "skip romfs"} <= set(events)

    # `vectors` returns n + 7 instead of its sum: the `fmov w0, s0` before its `ret` becomes `add w0, w0, #7`
    at = s.labels["vectors"] + 6 * 4
    word = struct.pack("<I", 0x11001C00)
    mod = s.game / "mods/seven"
    mod.mkdir(parents=True)
    (mod / "mod.json").write_text(json.dumps({"name": "seven", "image": [{"module": "main", "off": hex(at), "bytes": word.hex()}]}))
    (s.game / "mkw.ini").open("a").write("\nmods = seven\n")
    events = s.prepare()
    assert "step compile" in events
    assert s.call(7, (at, word)) == synthgame.result(7, vectors=14)
    chunks = re.search(r"compile: (\d+) of (\d+) units", s.log)
    assert int(chunks[1]) == 2, chunks[0]  # the chunk with `vectors` and modules.c, which names the mod's bytes; not `big`


def test_the_swap_of_an_update_asks_the_runtime_nothing(tmp_path: Path) -> None:
    """The player waits for it: on Windows most of the swap was a check of the copy, and a question about the GPU, done
    already beside the version played."""
    s = Setup(tmp_path)
    gpu, other = f"10de:1c82:{'a' * 32}", f"10de:1c82:{'b' * 32}"
    (s.game / "gpu").write_text(gpu)

    def asked(*more: str) -> list[str]:
        (s.game / "asked").write_text("")
        events.append(s.prepare(*more))
        assert events[-1][-1] == "done"
        return (s.game / "asked").read_text().split()

    def warmed_for() -> str:
        return json.loads((s.game / "setup-state.json").read_text())["done"]["warm"].rpartition(" gpu ")[2]

    events: list[list[str]] = []
    assert {"--verify", "--gpu-key"} <= set(asked("--port", "1"))
    assert {"--verify", "--gpu-key"} <= set(asked("--next", "--port", "2"))
    assert asked("--port", "2") == []
    assert "is now in place" in s.log
    assert warmed_for() == gpu
    assert s.call(7) == synthgame.result(7)
    assert "checked" not in json.loads((s.game / "setup-state.json").read_text())
    (s.game / "gpu").write_text(other)
    assert asked("--port", "2").count("--verify") == 1, "a setup that swaps nothing checks the copy"
    assert "step warm" in events[-1], "and the GPU: its driver changed"
    assert warmed_for() == other
