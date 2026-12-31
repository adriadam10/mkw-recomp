"""The actual audren RequestUpdate path (tests/runtime/audio/test_audren_update.c) fed synthetic REV11/REV15 voice records.
A queued sound starts at sample zero after either an empty or a nonempty end-of-stream buffer.

Unused client slots can be zeroed, including their ID. Verify that active voice 0 keeps playing. The harness uses
the runtime's wire layouts, update parser, voice decoder and clock. Device and routing calls are stubbed.
Usage: uv run --with ziglang pytest tests/runtime/audio/test_audren_update.py (ziglang is optional with clang/cc/gcc installed).
"""

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]

@pytest.fixture(scope="module")
def renderer_update(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    command = [cc] if cc else []
    if not command:
        spec = importlib.util.find_spec("ziglang")
        zig = shutil.which("zig")
        if not zig and spec and spec.origin:
            zig = str(Path(spec.origin).parent / ("zig.exe" if os.name == "nt" else "zig"))
        if not zig:
            pytest.skip("no C compiler; use uv run --with ziglang pytest tests/runtime/audio/test_audren_update.py")
        command = [zig, "cc"]
    audren = ROOT / "runtime/audio/audren.c"
    mixer = ROOT / "runtime/audio/audio_mixer.c"
    request = srccut.between(audren, "// ---- RequestUpdate", "// ---- render tick:")
    clock = srccut.function(audren, "static void advance_voice(")
    decoder = srccut.between(mixer, "/* ---------- voice decoding", "/* ---------- mixing")
    d = tmp_path_factory.mktemp("audren-update")
    (d / "request.inc").write_text(request + clock + "#define MAX_FRAME 1024\n" + decoder, encoding="utf-8")
    includes = [f"-I{ROOT / 'runtime' / folder}" for folder in ("audio", "core/base", "cpu", "platform")]
    includes += [f"-I{ROOT / 'runtime'}", f"-I{d}"]
    exe = d / "update.exe"
    source = ROOT / "tests/runtime/audio/test_audren_update.c"
    libs = [] if os.name == "nt" else ["-lm"]
    subprocess.run([*command, "-O1", *includes, str(source), "-o", str(exe), *libs], check=True)
    return exe


@pytest.mark.parametrize("revision", [11, 15])
def test_voice_slots_and_stream_boundaries(renderer_update: Path, revision: int) -> None:
    out = subprocess.run([str(renderer_update), str(revision)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
