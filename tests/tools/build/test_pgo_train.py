"""tools/build/pgo.py train: the worktree is built instrumented with the package's LLVM, each race has to leave a profile,
and the packed one goes to tools/pgo. The build, the races and the tools are stand-ins.

Usage: uv run pytest tests/tools/build/test_pgo_train.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/build"))
import pgo  # noqa: E402


@pytest.fixture
def ran(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    broken = "none"
    llvm, tree, calls = tmp_path / "llvm/bin", tmp_path / "scratchpad/wt-pgo-190", []
    llvm.mkdir(parents=True)
    runtime = tmp_path / "llvm/lib/clang/22/lib/x86_64-unknown-linux-gnu/libclang_rt.profile.a"
    runtime.parent.mkdir(parents=True)
    runtime.touch()
    (tmp_path / "tools/pgo").mkdir(parents=True)
    (tree / "build/pgo/raw").mkdir(parents=True)
    (tree / "build/pgo/raw/old.profraw").touch()

    def game(name: str, folder: str, build_args: tuple[str, ...], env: dict[str, str], again: bool) -> int:
        assert again and (name, build_args) == ("pgo-190", ("--pgo", "gen"))
        assert env["PATH"].startswith(str(llvm)) and env["MKW_PROFILE_RT"] == str(runtime)
        return 0

    def run(cmd: list[str], **kw) -> subprocess.CompletedProcess[str]:
        calls.append([Path(cmd[0]).name, *cmd[1:]])
        if cmd[0].endswith("race.sh"):
            assert not (tree / "build/pgo/raw/old.profraw").exists() and "MKW_LLVM_PROFDATA" not in kw["env"]
            if not cmd[1].endswith(broken):
                (tree / f"build/pgo/raw/{cmd[1]}.profraw").touch()
        if cmd[0] == "zstd":
            Path(cmd[-1]).write_bytes(b"z")
        return subprocess.CompletedProcess(cmd, 0)

    broken = "none"
    monkeypatch.delenv("MKW_LLVM_PROFDATA", raising=False)
    monkeypatch.setattr(pgo.versions, "detect", lambda exefs: types.SimpleNamespace(number=190))
    monkeypatch.setattr(pgo.llvm_clang, "tools", lambda: llvm)
    monkeypatch.setattr(pgo.wt, "ROOT", tmp_path)
    monkeypatch.setattr(pgo.wt, "game", game)
    monkeypatch.setattr(pgo.subprocess, "run", run)
    return calls


def test_the_cycle(ran: list[list[str]], tmp_path: Path) -> None:
    pgo.train(argparse.Namespace(game=tmp_path, seconds=40))
    assert [c[:2] for c in ran[:2]] == [["race.sh", "pgotrain-190-2p"], ["race.sh", "pgotrain-190-gp"]]
    assert "merge" in ran[2] and ran[3][0] == "zstd"
    assert (tmp_path / "tools/pgo/mkw-190.profdata.zst").read_bytes() == b"z"


def test_a_race_without_a_profile_stops_it(ran: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pgo.subprocess, "run", lambda cmd, **_: ran.append(cmd))
    with pytest.raises(SystemExit, match="pgotrain-190-2p left no profile"):
        pgo.train(argparse.Namespace(game=tmp_path, seconds=40))
    assert len(ran) == 1
