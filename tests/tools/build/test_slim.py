"""tools/build/slim.py on a made-up Python and zig: what the setup never uses goes, what it needs stays, and a zig or a
Python without what is counted on stops the package instead of shipping it broken.

Usage: uv run pytest tests/tools/build/test_slim.py
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
sys.path.insert(0, str(ROOT / "tools/prepare"))
import certs  # noqa: E402
import slim  # noqa: E402


def tree(root: Path, *files: str) -> Path:
    for f in files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(f)
    return root


def left(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("target", slim.HEADERS)
def test_zig_keeps_the_headers_of_its_target_only(tmp_path: Path, target: str) -> None:
    every = {h for hs in slim.HEADERS.values() for h in hs} | {"generic-freebsd", "any-darwin-any", "x86_64-linux-musl"}
    always = {"zig", "lib/include/immintrin.h", "lib/compiler_rt.zig", "lib/std/std.zig", "lib/new-in-this-zig/a"}
    zig = tree(tmp_path, *always, "lib/libcxx/include/vector", "lib/libc/wasi/a.c", *(f"lib/libc/include/{h}/a.h" for h in every))
    slim.slim_zig(zig, target)
    assert left(zig) == always | {f"lib/libc/include/{h}/a.h" for h in slim.HEADERS[target]}


def test_each_target_keeps_the_sources_of_its_own_libc(tmp_path: Path) -> None:
    for target, own in (("windows", "mingw"), ("linux", "glibc"), ("linux-aarch64", "glibc")):
        zig = tree(tmp_path / target, *(f"lib/libc/include/{h}/a.h" for h in slim.HEADERS[target]), f"lib/libc/{own}/a.c")
        slim.slim_zig(zig, target)
        assert f"lib/libc/{own}/a.c" in left(zig)


def test_a_zig_without_the_targets_headers_stops_the_package(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="any-windows-any"):
        slim.slim_zig(tree(tmp_path, "lib/libc/include/generic-glibc/a.h"), "windows")


@pytest.mark.parametrize("lib", ["Lib", "lib/python3.14"])
def test_python_keeps_its_certificates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lib: str) -> None:
    site = f"{lib}/site-packages"
    stay = {f"{lib}/json/__init__.py", f"{site}/numpy/__init__.py", f"{site}/fontTools/ttLib.py", f"{site}/{slim.CERTIFICATES}"}
    python = tree(tmp_path, *stay, f"{site}/pip/__main__.py", f"{site}/pip-26.dist-info/RECORD", f"{lib}/idlelib/idle.py",
                  f"{site}/numpy/lib/tests/test_a.py", "include/Python.h")  # fmt: skip
    slim.slim_python(python, python / lib)
    assert left(python) == stay
    monkeypatch.setattr(certs.sys, "prefix", str(python))
    assert certs.bundled_ca() == str(python / site / slim.CERTIFICATES)
    with pytest.raises(FileNotFoundError):  # a pip that no longer brings them
        slim.slim_python(tree(tmp_path / "b", f"{site}/pip/__main__.py"), tmp_path / "b" / lib)
