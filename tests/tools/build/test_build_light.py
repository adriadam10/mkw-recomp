"""The game code compiled at -O1 without LLVM's module passes (tools/build/build.py LIGHT_PASSES): the flags apply only
at -O1 and with MKW_LIGHT_PASSES not 0, a compiler that does not take -opt-disable (an LLVM older than 22) gets none,
and every helper of runtime/cpu/cpu.h stays expanded without the inliner: before they were plain static inline and
clz32, sdiv32, subs32, lda8 ... became calls (07/12/2026, ~1 000 in 24 chunks). Seconds, needs clang 22 or newer.

Usage: uv run pytest tests/tools/build/test_build_light.py
"""

import shutil
import subprocess
import sys
from pathlib import Path

import buildcache
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
import build  # noqa: E402

CLANG = shutil.which("clang")
HELPERS = ("clz32", "clz64", "sdiv32", "udiv64", "subs32", "adds64", "logic32", "rbit32", "rev16_32", "lda8", "stl8")


def test_flags_only_at_o1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build, "_takes_light", lambda cc: True)
    monkeypatch.delenv("MKW_LIGHT_PASSES", raising=False)
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O1"])
    assert build.light_flags(["clang"]) == build.LIGHT_FLAGS
    monkeypatch.setenv("MKW_LIGHT_PASSES", "0")
    assert build.light_flags(["clang"]) == []
    monkeypatch.delenv("MKW_LIGHT_PASSES")
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O2"])  # a profile (--pgo) or --gen-opt 2 keeps every pass
    assert build.light_flags(["clang"]) == []


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script as the compiler")
def test_compiler_without_opt_disable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "oldcc"
    fake.write_text("#!/bin/sh\necho 'clang: Unknown command line argument -opt-disable' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.delenv("MKW_LIGHT_PASSES", raising=False)
    monkeypatch.setattr(build, "GEN_FLAGS", ["-O1"])
    assert build.light_flags([str(fake)]) == []


def test_a_profile_keeps_every_pass_and_the_game_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The release's runtime and the player's game code are built apart: the id both carry cannot follow the profile."""
    monkeypatch.setattr(build, "_takes_light", lambda cc: True)
    monkeypatch.setattr(build, "PROFILE_USE", [])
    monkeypatch.setattr(build, "ROOT", tmp_path)
    before = build.game_id()
    profile = tmp_path / "p.profdata"
    profile.write_bytes(b"x")
    build.pgo_flags(str(profile), build.LINUX, True)
    assert any(f.startswith("-fprofile-instr-use=") for f in build.PROFILE_USE)
    assert build.light_flags(["clang"]) == []
    assert build.game_id() == before


def test_game_id_without_light_flags() -> None:
    assert not any("opt-disable" in f for f in build.GEN_FLAGS)  # game_id() hashes GEN_FLAGS: the setting stays out


@pytest.mark.skipif(CLANG is None or sys.platform == "win32", reason="needs clang on Linux")
def test_cpu_helpers_inlined_without_inliner(tmp_path: Path) -> None:
    if not build._takes_light((CLANG,)):
        pytest.skip("clang older than 22: no -opt-disable")
    src = tmp_path / "chunk.c"
    src.write_text(
        '#include "cpu.h"\n'
        "void f_1(Cpu *c) {\n"
        "    c->x[0] = clz32((uint32_t)c->x[1]) + clz64(c->x[2]) + sdiv32((uint32_t)c->x[3], (uint32_t)c->x[4]);\n"
        "    c->x[5] = udiv64(c->x[6], c->x[7]) + subs32(c, (uint32_t)c->x[8], 3) + adds64(c, c->x[9], 1);\n"
        "    c->x[10] = logic32(c, (uint32_t)c->x[11]) + rbit32((uint32_t)c->x[12]) + rev16_32((uint32_t)c->x[13]);\n"
        "    c->x[14] = lda8(c->x[15]);\n"
        "    stl8(c->x[16], c->x[17]);\n"
        "}\n"
    )
    obj = tmp_path / "chunk.o"
    flags = [*build.GEN_BASE_FLAGS, "-march=x86-64-v3", "-fPIC", *build.LIGHT_FLAGS]
    buildcache.build([CLANG, *flags, f"-I{ROOT / 'runtime/cpu'}", "-c", str(src)], obj)
    syms = subprocess.run(["nm", str(obj)], capture_output=True, text=True, check=True).stdout.split()
    assert [h for h in HELPERS if h in syms] == []
