"""The keys of the game code's objects (tools/prepare/objkeys.py): which of an earlier setup's an update keeps, told
from the chunks' records. A fake or absent compiler; seconds, no game.

Usage: uv run pytest tests/tools/prepare/test_objkeys.py
"""

import shutil
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/prepare"))
import objkeys  # noqa: E402
import reuse  # noqa: E402


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the compiler")
def test_compiler_id_leaves_out_the_package_path_and_host(tmp_path: Path) -> None:
    """The AppImage mounts the package at a new path each start: with InstalledDir in the key, every update on Linux
    compiled every chunk again."""
    ids = []
    for where, kernel in (("a", "linux7.3.4-gnu2.44.0"), ("b", "linux7.4.0-gnu2.44.0")):
        cc = tmp_path / where / "zig"
        cc.parent.mkdir()
        cc.write_text(f"#!/bin/sh\necho 'clang version 22.1.8'\necho 'Target: x86_64-unknown-{kernel}'\n"
                      f"echo 'InstalledDir: {cc.parent}'\n")  # fmt: skip
        cc.chmod(0o755)
        ids.append(objkeys.compiler_id([str(cc), "cc", "-target", "x86_64-linux-gnu"]))
    assert ids[0] == ids[1]
    assert "22.1.8" in ids[0] and "x86_64-linux-gnu" in ids[0]


def test_a_profile_trained_again_keeps_the_objects(tmp_path: Path) -> None:
    # 0.1.30's new 1.9.0 profile compiled all 397 chunks again for every player; it only says which code is hot
    def key(data: bytes | None, *profile: bytes) -> str:
        p = tmp_path / f"{data}.profdata"
        p.write_bytes(data or b"")
        flags = objkeys.build.profile_use(p) if data else ["-O2"]
        return objkeys.object_key("", b"int x;", flags, tmp_path / "gen", *profile)

    assert key(b"1") == key(b"2") != key(None)
    assert key(b"1", b"profile 2") != key(b"1")  # one worth compiling everything for: PROFILE_EPOCH


def test_an_object_whose_headers_changed_elsewhere_is_kept() -> None:
    names = reuse.names(b"void f(Cpu *c) { stl64(c->x[0], 1); }")
    headers = types.SimpleNamespace(
        changed={"none": set(), "other": {"lda64", "tl64"}, "used": {"stl64"}, "?": None}.get
    )
    assert objkeys.still_good("k none", "k new", headers, names)
    assert objkeys.still_good("k other", "k new", headers, names)
    assert not objkeys.still_good("k used", "k new", headers, names)
    assert not objkeys.still_good("k ?", "k new", headers, names)  # cannot be told
    assert not objkeys.still_good("j none", "k new", headers, names)  # its C, flags or compiler changed
    assert not objkeys.still_good("k", "k new", headers, names)  # a stamp from before


@pytest.mark.skipif(not shutil.which("clang"), reason="no clang")
def test_an_object_stamped_by_0_1_30_is_told_by_its_text(tmp_path: Path) -> None:
    obj, text = tmp_path / "obj", b"void f_10(Cpu *c) { c->x[0] = 1; }"
    obj.mkdir()
    cc, flags = ["clang"], ["-O1", "-march=x86-64-v3"]
    old = objkeys.common_key(cc, sorted(objkeys.old_headers(obj).glob("*.h")))
    cpu = f"-I{ROOT / 'runtime/cpu'}"
    out = obj / "main_main_0000.o"
    out.write_bytes(b"obj")
    out.with_suffix(".key").write_text(objkeys.object_key(old, text, [*flags, cpu], tmp_path / "gen", b""))
    keys = objkeys.Keys(cc, flags, tmp_path / "gen", obj, False, None)
    assert keys.good(out, reuse.describe(text), lambda: text)
    assert not keys.good(out, reuse.describe(text))  # without the C it cannot be told
    other = text.replace(b"1", b"2")
    assert not keys.good(out, reuse.describe(other), lambda: other)
    uses = text.replace(b"1", b"lda64(0)")  # a helper that changed since (the volatile load)
    out.with_suffix(".key").write_text(objkeys.object_key(old, uses, [*flags, cpu], tmp_path / "gen", b""))
    assert not keys.good(out, reuse.describe(uses), lambda: uses)
