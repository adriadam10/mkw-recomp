"""tools/build/bytecode.py on a made-up package: Python takes its .pyc without the source's date, an edited setup/src is
compiled again, and another Python's package stops.

Usage: uv run pytest tests/tools/build/test_bytecode.py
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))
import bytecode  # noqa: E402

VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"


@pytest.fixture
def package(tmp_path: Path) -> tuple[Path, Path]:
    lib, src = tmp_path / "Lib", tmp_path / "src"
    for folder, name in (
        (lib, "one"),
        (lib / "asyncio", "two"),
        (lib / "site-packages/fontTools/misc", "three"),
        (src, "four"),
    ):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.py").write_text("WHAT = 'as built'\ndef where(): return where.__code__.co_filename\n")
    bytecode.compile_python(lib, src, VERSION)
    return lib, src


def compiled(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix().partition(".")[0]: p.read_bytes() for p in root.rglob("*.pyc")}


def run(folder: Path, module: str) -> list[str]:
    """What that module says, and whether Python compiled it: -v tells."""
    code = f"import sys; sys.path.insert(0, {str(folder)!r}); import {module} as m; print(m.WHAT); print(m.where())"
    r = subprocess.run([sys.executable, "-I", "-B", "-v", "-c", code], capture_output=True, text=True, check=True)
    made = f"code object from {folder / module}.py" in r.stderr
    return [*r.stdout.splitlines(), "compiled" if made else "read"]


def test_python_takes_them_whatever_the_date_of_the_source(package: tuple[Path, Path]) -> None:
    for folder, name in zip(package, ("one", "four"), strict=True):
        os.utime(folder / f"{name}.py", (1, 1))
        assert run(folder, name) == ["as built", str(folder / f"{name}.py"), "read"]


def test_an_edited_source_of_the_setup_counts(package: tuple[Path, Path]) -> None:
    _, src = package
    (src / "four.py").write_text((src / "four.py").read_text().replace("as built", "edited"))
    assert run(src, "four") == ["edited", str(src / "four.py"), "compiled"]


def test_the_same_sources_give_the_same_bytes_and_the_unused_stay_out(package: tuple[Path, Path]) -> None:
    lib, src = package
    first = compiled(lib.parent)
    assert set(first) == {
        "Lib/__pycache__/one",
        "Lib/site-packages/fontTools/misc/__pycache__/three",
        "src/__pycache__/four",
    }
    for p in lib.parent.rglob("*.py"):
        os.utime(p, (1, 1))
    bytecode.compile_python(lib, src, VERSION)
    assert compiled(lib.parent) == first


def test_the_python_of_another_version_stops_the_package(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="3.9"):
        bytecode.compile_python(tmp_path, tmp_path, "3.9")
