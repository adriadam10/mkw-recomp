"""spirv/shaders.pack as the runtime reads it (the whole of runtime/gfx/nvn/host/gfx_shader_pack.c, the platform layer on
stdio), against the packs tools/shaders/pack.py writes:

- a version 2 pack (each file a zstd frame) gives every file's own bytes, NUL-terminated, and says which a program lacks.
- a version 1 pack, of a setup made before it, is read as before.
- a damaged or cut frame, or one that claims an absurd size, is not used: the caller reads the loose file.

The decoder here takes only what zstd makes of a few bytes (one raw block), so the test needs no library.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_shader_pack.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_shader_pack.c"
sys.path.insert(0, str(ROOT / "tools/shaders"))
import pack  # noqa: E402

HEADERS = {
    "gfx_shader_internal.h": "enum { PATH_CAP = 4096 };\n",
    "zstd.h": r"""
// A frame of up to 255 bytes stored raw: magic, 0x20 (one segment, its size in a byte), the size, a block header of
// three bytes, the bytes
#include <stddef.h>
#define BAD ((unsigned long long)-2)
static unsigned long long ZSTD_getFrameContentSize(const void *z, size_t n) {
    const unsigned char *p = z;
    if (n < 9 || memcmp(p, "\x28\xb5\x2f\xfd", 4)) return BAD;
    return p[4] == 0x20 ? p[5] : p[4] == 0xe0 ? 1ull << 40 : BAD;
}
static size_t ZSTD_decompress(void *out, size_t cap, const void *z, size_t n) {
    const unsigned char *p = z;
    size_t size = p[5];
    if (p[6] & 6 || n != 9 + size || cap < size) return (size_t)-1;
    memcpy(out, p + 9, size);
    return size;
}
""",
    "host.h": "#define rt_log(...) (printf(\"log: \" __VA_ARGS__), putchar('\\n'))\n",
    "platform/platform.h": r"""
typedef FILE PlatFile;
static uint64_t plat_path_write_time(const char *p) { return strstr(p, "shaders.pack") ? 2 : 1; }
static PlatFile *plat_file_open(const char *p) { return fopen(p, "rb"); }
static void plat_file_close(PlatFile *f) { if (f) fclose(f); }
static int64_t plat_file_pread(PlatFile *f, void *b, uint32_t n, uint64_t off) {
    return fseek(f, (long)off, SEEK_SET) ? -1 : (int64_t)fread(b, 1, n, f);
}
""",
}

HARNESS = r"""
#include <stdint.h>
#include "pack.inc"
int main(int argc, char **argv) {   // argv: the folder; then each key's first byte
    gfx_shader_pack_open(argv[1]);
    uint8_t (*keys)[32];
    printf("%d programs\n", (int)gfx_shader_pack_keys(&keys));
    for (int i = 2; i < argc; i++) {
        uint8_t key[32], *b;
        memset(key, (int)strtol(argv[i], NULL, 16), sizeof key);
        for (int kind = 0; kind < 3; kind++) {
            uint64_t n = 0;
            int r = gfx_shader_pack_read(key, kind, &b, &n);
            printf("%d %d %s\n", r, (int)n, !b ? "-" : strlen((char *)b) == n ? (char *)b : "not terminated");
            free(b);
        }
    }
    free(keys);
    return 0;
}
"""
FILES = {("aa", ".spv"): "spv a", ("aa", ".res.json"): "res a", ("0b", ".spv"): "spv b", ("0b", ".res.json"): "res b",
         ("0b", ".cs.spv"): "cs b"}  # fmt: skip
WHOLE = ["1 5 spv a", "1 5 res a", "1 0 -", "1 5 spv b", "1 5 res b", "1 4 cs b", "0 0 -", "0 0 -", "0 0 -"]


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("pack")
    (tmp / "platform").mkdir()
    return srccut.build(tmp, HARNESS, {**HEADERS, "pack.inc": SOURCE.read_text(encoding="utf-8")})


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    for (key, suffix), text in FILES.items():
        (tmp_path / (key * 32 + suffix)).write_text(text)
    pack.pack(tmp_path)
    return tmp_path


def read(exe: Path, folder: Path, *keys: str) -> tuple[list[str], str]:
    r = srccut.run(exe, str(folder), *keys)
    assert r.returncode == 0, r.stderr
    lines = [x for x in r.stdout.splitlines() if not x.startswith(("log:", "2 programs"))]
    return lines, r.stdout


def test_every_file_comes_back_from_its_frame(exe: Path, folder: Path) -> None:
    assert read(exe, folder, "aa", "0b", "cc")[0] == WHOLE


def test_a_pack_of_an_older_setup_is_read_as_it_is(exe: Path, folder: Path) -> None:
    rows, data, off = [], b"", 16 + 2 * pack.ENTRY.size
    for key in ("0b", "aa"):
        spans = []
        for suffix in pack.SUFFIXES:
            b = FILES.get((key, suffix), "").encode()
            spans += [off + len(data) if b else 0, len(b)]
            data += b
        rows.append(pack.ENTRY.pack(bytes.fromhex(key * 32), *spans))
    (folder / pack.NAME).write_bytes(pack.MAGIC + struct.pack("<II", 1, 2) + b"".join(rows) + data)
    assert read(exe, folder, "aa", "0b", "cc")[0] == WHOLE
    assert not pack.current(folder)  # and the setup's next warm step writes it again, compressed


@pytest.mark.parametrize("at,byte", [(0, 0), (4, 0xE0), (6, 0xFF)])  # its magic, 1 TiB claimed, its block
def test_a_damaged_frame_is_left_to_the_loose_file(exe: Path, folder: Path, at: int, byte: int) -> None:
    p = folder / pack.NAME
    data = bytearray(p.read_bytes())
    first = pack.ENTRY.unpack_from(data, 16)[1]  # 0b's .spv
    data[first + at] = byte
    p.write_bytes(data)
    lines, out = read(exe, folder, "0b")
    assert lines == ["0 0 -", "1 5 res b", "1 4 cs b"] and "do not decompress; the loose file is read" in out
