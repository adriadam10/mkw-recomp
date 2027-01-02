"""The compile step's answer to a compiler crash (tools/prepare/gamecode.py compile_one), with a fake compiler: a crash
(ICE) is tried once more and its first lines go to the log, a plain error is not retried (#506: clang crashed on a
different chunk each time on an i7-13700KF). And an update's chunks whose C was not generated (compile_game, with a
small library). Seconds, no game.

Usage: uv run pytest tests/tools/prepare/test_gamecode.py
"""

import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/prepare"))
import gamecode  # noqa: E402

# A compiler that answers from a script of outcomes, one per call: "ice", "error" or "ok" (writes the object).
FAKE_CC = """
import sys
from pathlib import Path
calls = Path(sys.argv[1])
n = len(calls.read_text()) if calls.exists() else 0
calls.write_text("x" * (n + 1))
plan = sys.argv[2].split(",")
outcome = plan[min(n, len(plan) - 1)]
if outcome == "ice":
    sys.stderr.write("Stack dump:\\n0. Program arguments: clang\\nPLEASE submit a bug report\\nFILES TO THE BUG REPORT:\\n")
    sys.exit(1)
if outcome == "cache":
    sys.stderr.write("error: unable to build: checking cache failed: manifest_create Unexpected\\n")
    sys.exit(1)
if outcome == "error":
    sys.stderr.write("main_0001.c:1:1: error: unknown type name 'uint6'\\n")
    sys.exit(1)
Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(b"obj")
"""


def compile_with(tmp_path: Path, plan: str) -> tuple[str, int, Path]:
    fake = tmp_path / "fakecc.py"
    fake.write_text(FAKE_CC)
    calls = tmp_path / "calls"
    src, out, stamp = tmp_path / "main_0001.c", tmp_path / "main_0001.o", tmp_path / "main_0001.key"
    src.write_text("int x;\n")
    err = gamecode.compile_one([sys.executable, str(fake), str(calls), plan], [], src, out, stamp, "k")
    return err, len(calls.read_text()), stamp


@pytest.mark.parametrize(
    ("plan", "ok", "runs"),
    [("ok", True, 1), ("ice,ok", True, 2), ("ice,ice", False, 2), ("error,ok", False, 1)],
)
def test_crash_retried_once(tmp_path: Path, capsys: pytest.CaptureFixture[str], plan: str, ok: bool, runs: int) -> None:
    err, n, stamp = compile_with(tmp_path, plan)
    assert n == runs
    assert (err == "") == ok
    assert stamp.is_file() == ok
    if plan.startswith("ice"):
        assert "Program arguments" in capsys.readouterr().err  # the crash's head, which the 300-character tail lost


def test_zig_cache_failure_says_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#406: zig's own "checking cache failed" (its cache folder on a drive it cannot use) told the
    player nothing; the message names the cause and the way out, and the compile is not retried."""
    cache = str(tmp_path / "player cache")
    monkeypatch.setenv("ZIG_GLOBAL_CACHE_DIR", cache)
    err, n, stamp = compile_with(tmp_path, "cache")
    assert n == 1
    assert not stamp.is_file()
    assert "cache folder" in err
    assert "ZIG_GLOBAL_CACHE_DIR" in err
    assert cache in err


def test_link_cache_failure_names_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = str(tmp_path / "player cache")
    monkeypatch.setenv("ZIG_GLOBAL_CACHE_DIR", cache)
    monkeypatch.setattr(gamecode.build, "gen_modules", lambda _: [])
    monkeypatch.setattr(gamecode.build, "module_glue", lambda *args: "int x;")
    monkeypatch.setattr(gamecode.build, "game_id", lambda v2=None: "test")
    monkeypatch.setattr(gamecode.fastcc, "setup", lambda *args: None)
    monkeypatch.setattr(gamecode.objkeys, "common_key", lambda *args: "key")
    monkeypatch.setattr(gamecode, "compile_one", lambda *args: "")
    monkeypatch.setattr(gamecode, "probe_link", lambda *args: None)
    monkeypatch.setattr(
        gamecode.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", "checking cache failed"),
    )
    with pytest.raises(gamecode.Failed, match="linking the game code failed") as exc:
        gamecode.compile_game(tmp_path, tmp_path, tmp_path / "work", ["clang"], "linux", 1)
    assert cache in str(exc.value)
    assert "ZIG_GLOBAL_CACHE_DIR" in str(exc.value)


def test_cpu_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """MKW_SETUP_CPU picks the x86-64 level (CPUs without AVX2, discussion #82): v3 by default, v2 on request, and
    anything else stops the setup instead of building for a CPU nobody asked for."""
    monkeypatch.delenv("MKW_SETUP_CPU", raising=False)
    assert gamecode.cpu_level() == "v3"
    monkeypatch.setenv("MKW_SETUP_CPU", "v2")
    assert gamecode.cpu_level() == "v2"
    monkeypatch.setenv("MKW_SETUP_CPU", "v4")
    with pytest.raises(SystemExit):
        gamecode.cpu_level()


def test_cpu_level_from_the_package_marker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The -noavx2 package carries setup/cpu-level = v2 (release.py), so its setup builds for v2 with no variable; the
    environment still wins."""
    (tmp_path / "cpu-level").write_text("v2\n")
    monkeypatch.setattr(gamecode, "__file__", str(tmp_path / "src" / "tools" / "prepare" / "gamecode.py"))
    monkeypatch.delenv("MKW_SETUP_CPU", raising=False)
    assert gamecode.cpu_level() == "v2"
    monkeypatch.setenv("MKW_SETUP_CPU", "v3")
    assert gamecode.cpu_level() == "v3"


def test_the_shipped_profile_is_used_where_it_was_measured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The trained profile of the dump's version, on Windows and Linux x86-64; MKW_PGO=0 leaves it out, 1 takes it on
    AArch64 too; a version with none, or a folder that is no dump, compiles as before."""
    monkeypatch.delenv("MKW_PGO", raising=False)
    monkeypatch.setattr(gamecode.build, "ROOT", tmp_path)
    monkeypatch.setattr(gamecode.build, "ARCH", "x86_64")
    profile = tmp_path / "tools/pgo/mkw-100.profdata.zst"
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b"x")
    version = types.SimpleNamespace(number=100)
    monkeypatch.setattr(gamecode.build, "detect_version", lambda exefs: version)
    assert gamecode.game_profile(tmp_path, "linux") == profile
    assert gamecode.game_profile(tmp_path, "windows") == profile
    monkeypatch.setattr(gamecode.build, "ARCH", "aarch64")
    assert gamecode.game_profile(tmp_path, "linux") is None
    monkeypatch.setenv("MKW_PGO", "1")
    assert gamecode.game_profile(tmp_path, "linux") == profile
    monkeypatch.setattr(gamecode.build, "ARCH", "x86_64")
    monkeypatch.setenv("MKW_PGO", "0")
    assert gamecode.game_profile(tmp_path, "linux") is None
    assert gamecode.game_profile(tmp_path, "windows") is None
    monkeypatch.delenv("MKW_PGO")
    version.number = 180
    assert gamecode.game_profile(tmp_path, "linux") is None

    def no_dump(exefs: Path) -> None:
        raise FileNotFoundError(exefs)

    monkeypatch.setattr(gamecode.build, "detect_version", no_dump)
    assert gamecode.game_profile(tmp_path, "linux") is None


def test_a_packed_profile_is_unpacked_once(tmp_path: Path) -> None:
    from compression import zstd

    packed, plain = tmp_path / "mkw-100.profdata.zst", tmp_path / "mkw-100.profdata"
    packed.write_bytes(zstd.compress(b"counts" * 100))
    plain.write_bytes(b"counts" * 100)
    out = gamecode.build.unpack_profile(packed, tmp_path / "work/pgo")
    assert out.read_bytes() == b"counts" * 100 and out.suffix == ".profdata"
    before = out.stat().st_mtime_ns
    assert gamecode.build.unpack_profile(plain, tmp_path / "work/pgo") == out and out.stat().st_mtime_ns == before


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("clang"), reason="links a library with clang")
def test_an_update_compiles_without_the_c_of_the_chunks_it_keeps(tmp_path: Path, monkeypatch, capsys) -> None:
    exefs, work = tmp_path / "exefs", tmp_path / "work"
    gen, records = work / "generated/main", work / "obj" / gamecode.RECORDS
    exefs.mkdir()
    gen.mkdir(parents=True)
    monkeypatch.setenv("MKW_PGO", "0")
    monkeypatch.setattr(gamecode.build, "gen_modules", lambda _: ["main"])
    monkeypatch.setattr(gamecode.build, "module_glue", lambda *args: "int glue;")
    texts = {"main_0000": "int a;", "main_0001": "int b;", "main_table": "int t;"}

    def generated(*left_out: str) -> None:
        names = [f"{s}.c" for s in texts]
        (gen / "manifest.json").write_text(json.dumps({"chunks": names[:-1], "table": names[-1]}))
        for s, text in texts.items():
            (gen / f"{s}.c").unlink(missing_ok=True)
            if s not in left_out:
                (gen / f"{s}.c").write_text(text)
        made = {s: gamecode.reuse.describe(t.encode()) for s, t in texts.items()}
        records.parent.mkdir(exist_ok=True)
        records.write_text(json.dumps({s: r if s == "main_table" else r | {"module": "main"} for s, r in made.items()}))

    def compiled() -> str:
        gamecode.compile_game(tmp_path, exefs, work, ["clang"], "linux", 2)
        return capsys.readouterr().err

    def reusable() -> list[str]:
        return gamecode.reusable(exefs, work, ["clang"], "linux")

    assert reusable() == []
    generated()
    assert "4 of 4 units compiled" in compiled() and (tmp_path / "mkwgame.so").is_file()
    assert reusable() == ["main_0000", "main_0001"]
    texts["main_0001"] = "int b2;"  # the update: one chunk changed, the other's C not written
    generated("main_0000")
    assert "1 of 4 units compiled" in compiled()
    symbols = subprocess.run(["nm", tmp_path / "mkwgame.so"], capture_output=True, text=True, check=True).stdout
    assert {"a", "b2", "t"} <= {ln.split()[-1] for ln in symbols.splitlines()}
    # a setup cut after generate, and then one with other flags: the C left out is needed after all
    monkeypatch.setattr(gamecode.build, "GEN_FLAGS", [*gamecode.build.GEN_FLAGS, "-DOTHER"])
    assert reusable() == []
    with pytest.raises(gamecode.MissingSource, match="main_0000"):
        gamecode.compile_game(tmp_path, exefs, work, ["clang"], "linux", 2)
