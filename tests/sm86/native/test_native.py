"""The C translator (sm86/native) gives the Python one's text: the first-store split, the integer hints, the mesh
wrappers and its generated constants, which the setup would otherwise translate differently from what was tested. The
whole copy is compared with the game's shaders at hand (tools/shaders/native_check.py).

Usage: uv run pytest tests/sm86/native/test_native.py
"""

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "sm86/native"
sys.path[:0] = [str(ROOT / "sm86/translate"), str(ROOT / "sm86/translate/frontend"), str(SOURCE),
                str(ROOT / "tests/sm86/translate/glsl")]  # fmt: skip
import native_build  # noqa: E402
import emit_constants  # noqa: E402
import native  # noqa: E402
import test_first_store as first_samples  # noqa: E402
import test_int_hints as hint_samples  # noqa: E402
from glsl import first_store, int_hints  # noqa: E402
from glsl.head import mesh_output, mesh_output_cs  # noqa: E402

EXIT = 0x000FEA000380000000000000_0000794D.to_bytes(16, "little")


def compiler() -> str:
    cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("no C compiler")
    return cc


@pytest.fixture(scope="module")
def pieces(tmp_path_factory: pytest.TempPathFactory) -> Path:
    exe = tmp_path_factory.mktemp("native") / "native.exe"
    subprocess.run([compiler(), "-std=c11", "-O1", f"-I{SOURCE}", *map(str, native_build.sources()),
                    str(Path(__file__).with_suffix(".c")), "-o", str(exe)], check=True)  # fmt: skip
    return exe


def run(exe: Path, given: str | bytes, *args: str) -> str:
    data = given.encode() if isinstance(given, str) else given
    out = subprocess.run([str(exe), *args], input=data, capture_output=True, check=True)
    return out.stdout.decode().replace("\r\n", "\n")


STORES = [getattr(first_samples, name) for name in dir(first_samples) if name.startswith("PRE_")]


@pytest.mark.parametrize("shape", [(32, 1, 1), (64, 1, 1), (8, 4, 1), (32, 2, 1), (8, 8, 1), (8, 8, 2)])
@pytest.mark.parametrize("lines", STORES)
def test_first_store_split(pieces: Path, lines: list[str], shape: tuple[int, int, int]) -> None:
    out, form = first_store.split(lines, (*shape, 0))
    assert run(pieces, "\n".join(lines), "first", *map(str, shape)) == "\n".join([str(form), *out])


HINTS = [getattr(hint_samples, name) for name in dir(hint_samples) if name.startswith("VS_")]


@pytest.mark.parametrize("src", HINTS)
def test_integer_inputs(pieces: Path, src: str) -> None:
    hint = int_hints.int_inputs(src)
    want = f',"int_inputs":{hint}' if hint else ""
    assert run(pieces, src, "hints", "vs").replace(" ", "") == f'{{"stage":"x"{want}}}'


@pytest.mark.parametrize(("verts", "prims", "per_primitive"), [(96, 73, True), (64, 98, False), (200, 192, True)])
def test_mesh_wrappers(pieces: Path, verts: int, prims: int, per_primitive: bool) -> None:
    ctl = bytearray(216)
    ctl[0x56], ctl[0x58], ctl[0x5F] = 7, 32, 3
    struct.pack_into("<HHI", ctl, 0x60, verts, prims, 256 if per_primitive else 0)
    gsph = bytearray(128)
    if per_primitive:
        struct.pack_into("<I", gsph, 52, 1 << 20)
    sph = [0] * 32
    sph[13], sph[14] = 0xF000, 2
    head = ["#version 460"]
    cs_head, cs_tail, layout = mesh_output_cs(head, tuple(sph), ctl, gsph)
    want = [layout, *cs_head, cs_tail]
    if own := mesh_output(head, tuple(sph), ctl, gsph):
        want += [*own[0], own[1]]
    assert (own is None) == (prims == 192)  # 576 vertices do not fit a mesh shader
    assert run(pieces, struct.pack("<32I", *sph) + ctl + gsph, "mesh") == "\n".join(want)


def test_constants_are_the_python_ones(tmp_path: Path) -> None:
    emit_constants.write(tmp_path)
    for name in ("constants.c", "constants.h"):
        assert (tmp_path / name).read_text() == (SOURCE / name).read_text(), "run sm86/native/emit_constants.py"


def test_library_translates_and_refuses(tmp_path: Path) -> None:
    lib = native_build.library([compiler()], tmp_path)
    assert native_build.library([compiler()], tmp_path) == lib  # kept: the second setup does not compile it
    t = native.Translator(lib)
    ctl = bytearray(216)
    ctl[0xB1:0xB4] = b"\x01\x02\x03"
    src, refl, compute = t.translate(EXIT, bytes(ctl), "cs")
    assert src.startswith("#version 460") and "void main()" in src and compute is None
    assert refl["stage"] == "cs" and refl["cs_table"] == "1,2,3,0,0"
    with pytest.raises(native.Unsupported):
        t.translate(b"\x01" * 16, b"", "vs")  # shorter than its header
