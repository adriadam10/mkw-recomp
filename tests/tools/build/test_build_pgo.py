"""--pgo FILE (tools/build/build.py pgo_flags): in one executable the game code stays in one piece, apart from the runtime.
Otherwise clang's .text.hot. sections and lld's call graph sort put game functions on both sides of the runtime, and
kernel_preempt.c turns preemption and priority inheritance off (every profiled run until 28/12/2026).

Usage: uv run pytest tests/tools/build/test_build_pgo.py
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
import build  # noqa: E402

TOOLS = [shutil.which(t) for t in ("clang", "ld.lld", "llvm-profdata", "readelf")]
GAME = "void h(void); int g; void f_1(void) { g++; }\nvoid f_2(void) { for (int i = 0; i < 9; i++) f_1(); h(); }\n"


def flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dist: bool) -> tuple[list[str], list[str]]:
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O1"])
    monkeypatch.setattr(build, "PROFILE_USE", [])
    profile = tmp_path / "p.profdata"
    if not profile.exists():
        profile.write_bytes(b"x")
    ld, _ = build.pgo_flags(str(profile), build.LINUX, dist)
    return build.GEN_FLAGS + build.PROFILE_USE, ld  # as ninja_file joins them; the runtime takes PROFILE_USE too


def test_one_executable_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gen, ld = flags(tmp_path, monkeypatch, dist=False)
    assert "-profile-guided-section-prefix=false" in gen and ld == ["-Wl,--call-graph-profile-sort=none"]
    gen, ld = flags(tmp_path, monkeypatch, dist=True)  # the game code in a library of its own: nothing to keep apart
    assert "-profile-guided-section-prefix=false" not in gen and ld == []


@pytest.mark.skipif(not all(TOOLS) or sys.platform != "linux", reason="needs clang, lld and llvm-profdata")
def test_a_hot_function_stays_in_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real profile, compiled with and without the flags: only without them does the hot function leave .text."""
    def run(*cmd: str) -> str:
        return subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    (tmp_path / "game.c").write_text(GAME)
    ir = run("clang", "-O1", "-fprofile-instr-generate", "-S", "-emit-llvm", "-o", "-", "game.c")
    data = dict(re.findall(r"@__profd_(f_\d) = .*?\{ i64 -?\d+, i64 (-?\d+),", ir))
    text = "".join(f"{name}\n{int(h) % 2**64}\n{n}\n" + "9000000\n" * n + "\n"
                   for name, h, n in (("f_1", data["f_1"], 1), ("f_2", data["f_2"], 2)))
    (tmp_path / "p.txt").write_text(text)
    run("llvm-profdata", "merge", "-o", "p.profdata", "p.txt")
    gen, _ = flags(tmp_path, monkeypatch, dist=False)
    cut = gen.index("-profile-guided-section-prefix=false") - 1
    for name, use in (("with", gen), ("without", gen[:cut] + gen[cut + 2:])):
        run("clang", *use, "-c", "-o", f"{name}.o", "game.c")
    assert ".text.hot." in run("readelf", "-SW", "without.o"), "the case no longer shows the fault"
    assert ".text.hot." not in run("readelf", "-SW", "with.o")


@pytest.mark.skipif(not shutil.which("clang") or not shutil.which("llvm-profdata"), reason="needs clang and llvm-profdata")
def test_windows_names_the_hot_functions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In the package's library (dist) for Windows the hot functions get sections lld puts together; in the one
    executable they must not, for the reason above."""
    def run(*cmd: str) -> str:
        return subprocess.run(cmd, cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    (tmp_path / "game.c").write_text(GAME)
    win = "--target=x86_64-w64-mingw32"
    ir = run("clang", win, "-O1", "-fprofile-instr-generate", "-S", "-emit-llvm", "-o", "-", "game.c")
    data = dict(re.findall(r"@__profd_(f_\d) = .*?\{ i64 -?\d+, i64 (-?\d+),", ir))
    text = "".join(f"{name}\n{int(h) % 2**64}\n{n}\n" + "9000000\n" * n + "\n"
                   for name, h, n in (("f_1", data["f_1"], 1), ("f_2", data["f_2"], 2)))
    (tmp_path / "p.txt").write_text(text)
    run("llvm-profdata", "merge", "-o", "p.profdata", "p.txt")
    for dist in (True, False):
        flags(tmp_path, monkeypatch, dist)
        monkeypatch.setattr(build, "PROFILE_USE", [])
        build.pgo_flags(str(tmp_path / "p.profdata"), build.WINDOWS, dist)
        run("clang", win, "-O1", *build.PROFILE_USE, "-c", "-o", "game.o", "game.c")
        assert (b".text$hot$f_2" in (tmp_path / "game.o").read_bytes()) == dist


def test_each_cpu_level_has_its_own_objects() -> None:
    """The release builds the AVX2 runtime and then the -noavx2 one, both with the profile: in one folder, the second
    compiled over the first's."""
    outs = [build.pgo_out(pgo, windows, nov) for pgo in ("gen", "p.profdata") for windows in (False, True)
            for nov in ("", "-noavx2")]  # fmt: skip
    assert len(set(outs)) == len(outs)


def test_every_x86_runtime_of_the_release_takes_the_profile() -> None:
    """The -noavx2 ones went without it until 28/12/2026. AArch64 has not been measured."""
    lines = [line for line in (ROOT / ".github/workflows/release.yml").read_text().splitlines()
             if "build.py --" in line and "aarch64" not in line]  # fmt: skip
    assert len(lines) == 4
    assert all("--pgo tools/pgo/" in line for line in lines)
