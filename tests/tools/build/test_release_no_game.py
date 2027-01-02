"""tools/build/release.py's last look at a package: the generator's own sources go out, also compiled, and the C it
writes or a .pyc with no source beside it do not.

Usage: uv run pytest tests/tools/build/test_release_no_game.py
"""

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tools/build"), str(ROOT / "recomp")]
import bytecode  # noqa: E402
import emitter  # noqa: E402
import release  # noqa: E402


@pytest.fixture
def package(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "recomp", tmp_path / "src/recomp", ignore=shutil.ignore_patterns("__pycache__", "*.txt"))
    (tmp_path / "Lib").mkdir()
    bytecode.compile_python(tmp_path / "Lib", tmp_path / "src", f"{sys.version_info.major}.{sys.version_info.minor}")
    return tmp_path


def test_the_generator_goes_out_compiled(package: Path) -> None:
    (made,) = package.rglob("emitter.*.pyc")
    assert release.GAME_MARKER.encode() in made.read_bytes()  # what the check has to let through
    release.check_no_game(package)


def test_the_game_does_not(package: Path) -> None:
    (package / "src/main_0000.c").write_text(emitter.header("main"))
    with pytest.raises(SystemExit, match="main_0000.c: game code"):
        release.check_no_game(package)


def test_a_pyc_without_its_source_is_looked_at(package: Path) -> None:
    (package / "src/recomp/emitter.py").unlink()
    with pytest.raises(SystemExit, match="pyc: game code"):
        release.check_no_game(package)
