"""tools/build/tuned.py checks reused sources and keeps both builds clear of the ordinary distribution.

Only synthetic module metadata and a stand-in for Ninja are needed. The runtime goes through tools/build/build.py
so the test checks the actual link target and ID file, including on a failed build.

Usage: uv run pytest tests/tools/build/test_tuned.py
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/build"))
import tuned  # noqa: E402

build = tuned.build


@pytest.fixture
def out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(tuned, "ROOT", tmp_path)
    monkeypatch.setattr(tuned, "OUT", tmp_path / "build/tuned")
    monkeypatch.setattr(build, "ROOT", tmp_path)
    tuned.OUT.mkdir(parents=True)
    return tuned.OUT


@pytest.mark.parametrize("what", ["train", "build"])
@pytest.mark.parametrize("fail", [True, False])
def test_runtime_isolated(out: Path, monkeypatch: pytest.MonkeyPatch, what: str, fail: bool):
    ordinary = tuned.ROOT / "build/dist/linux"
    ordinary.mkdir(parents=True)
    (ordinary / "mkw").write_bytes(b"normal")
    (ordinary / "mkwgame.id").write_bytes(b"old id")
    dest = out / "train" if what == "train" else out
    obj = out / ("rt-train" if what == "train" else "rt")
    (out / "runtime.profdata").write_bytes(b"counts")
    if what == "build":
        (dest / "mkwgame.so").write_bytes(b"previous library")
        (dest / "mkwgame.id").write_bytes(b"previous id")

    def ninja(cmd: list[str]) -> int:
        assert cmd[-2:] == ["-j", "3"]
        text = (obj / "build.ninja").read_text()
        assert f"build {obj / 'dist/mkw'}: link" in text
        assert ("-fprofile-generate" in text) == (what == "train")
        assert ("-flto=thin" in text) == (what == "build")
        (obj / "dist/mkw").write_text(what)
        return int(fail)

    def runtime(cmd, env, cwd):
        monkeypatch.setattr(sys, "argv", cmd[1:])
        for key in ("MKW_RT_CFLAGS", "MKW_RT_LDFLAGS"):
            monkeypatch.setenv(key, env[key])
        with pytest.raises(SystemExit) as result:
            build.main()
        assert result.value.code == int(fail)
        if fail:
            sys.exit("link failed")

    (tuned.ROOT / "vk_mem_alloc.h").touch()
    monkeypatch.setattr(build, "LINUX", replace(build.LINUX, vma=tuned.ROOT))
    monkeypatch.setattr(build, "HOST_WINDOWS", False)
    for name in ("GEN_BASE_FLAGS", "GEN_FLAGS", "RT_FLAGS", "PROFILE_USE"):
        monkeypatch.setattr(build, name, getattr(build, name).copy())
    monkeypatch.setattr(build.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(build, "light_flags", lambda cc: [])
    monkeypatch.setattr(build.catalog, "generate", lambda path: None)
    monkeypatch.setattr(build, "run_ninja", ninja)
    monkeypatch.setattr(tuned, "run", runtime)
    monkeypatch.setattr(sys, "argv", ["tuned.py", what, "--only", "runtime", "--jobs", "3"])
    if fail:
        with pytest.raises(SystemExit, match="link failed"):
            tuned.main()
        assert not (dest / "mkw").exists()
    else:
        tuned.main()
        assert (dest / "mkw").read_text() == what
        assert (dest / "mkwgame.id").read_text() == ("previous id" if what == "build" else build.game_id())
    assert (ordinary / "mkw").read_bytes() == b"normal"
    assert (ordinary / "mkwgame.id").read_bytes() == b"old id"


@pytest.mark.parametrize("case", ["stale patches", "missing module", "reuse", "generate"])
def test_game_checks_sources_before_writing_glue(out: Path, monkeypatch: pytest.MonkeyPatch, case: str):
    exefs, gen = out / "exefs", out / "c"
    exefs.mkdir()
    gen.mkdir()
    version = build.versions.VERSIONS[-1]
    (exefs / "main").write_bytes(b"NSO0" + bytes(60) + bytes.fromhex(version.main_build_id))
    if case == "missing module":
        (exefs / "sdk").touch()
    (gen / "layout.json").write_text('[{"name":"main"}]')
    (gen / "patches.h").write_text("stale" if case == "stale patches" else build.patches.source_line(version.patches))
    calls = []
    monkeypatch.setattr(tuned, "run", calls.append)
    cmd = ["tuned.py", "train", "--only", "game", "--jobs", "2", "--exefs", str(exefs)]
    if case != "generate":
        cmd += ["--gen", str(gen)]
    monkeypatch.setattr(sys, "argv", cmd)
    if case in ("stale patches", "missing module"):
        with pytest.raises(SystemExit, match="patches.h" if case == "stale patches" else "sdk"):
            tuned.main()
        assert not calls and not (out / "obj-train/modules.c").exists() and not (out / "train/mkwgame.id").exists()
    else:
        tuned.main()
        if case == "generate":
            assert Path(calls[0][1]).name == "gen.py" and calls[0][-2:] == ["--jobs", "2"]
        assert calls[-1][0] == "ninja" and calls[-1][-2:] == ["-j", "2"]
        assert (out / "obj-train/modules.c").is_file() and (out / "train/mkwgame.id").read_text() == build.game_id()


@pytest.mark.parametrize("cmd", [["build.py", "--dist-dir", "here"], ["tuned.py", "train", "--jobs", "-1"]])
def test_bad_arguments_stop_before_any_build(cmd: list[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sys, "argv", cmd)
    with pytest.raises(SystemExit) as result:
        (build if cmd[0] == "build.py" else tuned).main()
    assert result.value.code == 2
