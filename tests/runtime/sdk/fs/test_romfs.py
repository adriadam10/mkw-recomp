"""The loose RomFS index of runtime/sdk/fs/romfs.c (load_loose_index's walk), cut from the real source and run on a
folder made here (the POSIX walk, nftw) and on a listing stood in for plat_fs_list (the Windows walk):

- dot-files at any depth stay out of the index, and so does what a dot-folder holds: the dump tool's .listing files
  and the ._ file macOS writes beside each file it copies to another file system (AppleDouble, #1199). The game's
  files are all there.

Usage: uv run pytest tests/runtime/sdk/fs/test_romfs.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/romfs.c"

# the dump's paths: the game's files, then what is not
GAME = ["Mals/USen/LayoutMsg.msarc", "System/Resource/ResourceSizeTable.Product.100.rsizetable.zs"]
NOT_GAME = [".listing", "Mals/USen/.listing", "Mals/._USen", "Mals/USen/._LayoutMsg.msarc", ".fseventsd/0000",
            "Mals/.hidden/x.msarc"]  # fmt: skip

COMMON = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static char loose_root[2048];
static void need(int c, const char *m) { if (!c) { puts(m); exit(1); } }
#define rt_fatal(...) (printf(__VA_ARGS__), putchar('\n'), exit(1))
"""

MAIN = r"""
int main(int argc, char **argv) {
    snprintf(loose_root, sizeof loose_root, "%s", argc > 1 ? argv[1] : "R");
    loose_root_len = strlen(loose_root);
    if (loose_walk() != 0) return 2;
    for (size_t i = 0; i < loose_n; i++) puts(loose_files[i].name);
    return 0;
}
"""

POSIX = "#define _XOPEN_SOURCE 700\n#include <ftw.h>\n#include <sys/stat.h>\n" + COMMON + '#include "cut.c"\n' + MAIN


def windows_harness() -> str:
    """The Windows walk (loose_entry) over a listing kept here: every folder of the dump with its entries."""
    rows = []
    for path in GAME + NOT_GAME:
        parts = path.split("/")
        for i, name in enumerate(parts):
            kind = "PLAT_FS_FILE" if i == len(parts) - 1 else "PLAT_FS_DIR"
            row = f'{{"{"/".join(["R", *parts[:i]])}", "{name}", {kind}}}'
            if row not in rows:
                rows.append(row)
    return (
        COMMON
        + "enum { PLAT_FS_OK, PLAT_FS_FILE, PLAT_FS_DIR };\n"
        + "typedef struct { const char *dir, *name; int kind; } Row;\n"
        + "static const Row rows[] = {"
        + ", ".join(rows)
        + "};\n"
        + "static int plat_fs_list(const char *dir, int (*cb)(const char *, int, uint64_t, void *), void *ctx) {\n"
        + "    for (size_t i = 0; i < sizeof rows / sizeof *rows; i++)\n"
        + "        if (!strcmp(rows[i].dir, dir) && !cb(rows[i].name, rows[i].kind, 1, ctx)) break;\n"
        + "    return PLAT_FS_OK;\n}\n"
        + "#ifndef _WIN32\n#define _WIN32 1\n#endif\n"
        + '#include "cut.c"\n'
        + MAIN
    )


def cut() -> str:
    return srccut.between(SOURCE, "static size_t loose_root_len;", "static int loose_order(")


@pytest.mark.skipif(os.name == "nt", reason="the POSIX walk (nftw); Windows takes loose_entry, tested below")
def test_posix_walk_leaves_dot_files_out(tmp_path: Path) -> None:
    dump = tmp_path / "romfs"
    for path in GAME + NOT_GAME:
        (dump / path).parent.mkdir(parents=True, exist_ok=True)
        (dump / path).write_bytes(b"\x00\x05\x16\x07Mac OS X" if "._" in path else path.encode())
    r = srccut.run(srccut.build(tmp_path, POSIX, {"cut.c": cut()}), str(dump))
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(r.stdout.splitlines()) == sorted(GAME)


def test_windows_walk_leaves_dot_files_out(tmp_path: Path) -> None:
    r = srccut.run(srccut.build(tmp_path, windows_harness(), {"cut.c": cut()}, name="w"), "R")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(r.stdout.splitlines()) == sorted(GAME)


MEMORY_READ = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define FS_R_INVALID 1
#define READ_CHUNK 0x100000
#define ROMFS_HANDLE_BASE 1
#define rt_fatal(...) ((void)0)
#define rt_log(...) ((void)0)
typedef struct PlatFile PlatFile;
typedef struct { const char *name; } PackEntry;
typedef struct Pack Pack;
static Pack *package;
static const PackEntry *package_rows;
static uint64_t handles[1];
static uint8_t file[0x3000], guest[0x3000];
static uint64_t marked_at, marked_n;
static int copied;
static void mem_thaw(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void mem_mark(uint64_t a, uint64_t n) { marked_at = a, marked_n = n, copied = guest[0] == file[0x100]; }
static void mem_io_begin(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void mem_io_end(uint64_t a, uint64_t n) { mem_mark(a, n); }
static int pack_read_at(Pack *p, const PackEntry *e, uint64_t o, void *b, uint64_t n) { return (void)p, (void)e, (void)o, (void)b, (void)n, 0; }
static int64_t read_at(PlatFile *f, void *b, uint32_t n, uint64_t o) { return (void)f, (void)b, (void)n, (void)o, -1; }
static int handle_source(uint64_t h, PlatFile **f, uint64_t *base, uint8_t **mem, uint64_t *size) {
    (void)h, *f = NULL, *base = 0, *mem = file, *size = sizeof file;
    return 1;
}
#include "read.inc"
int main(void) {
    memset(file, 7, sizeof file);
    uint64_t got = 0;
    uint32_t r = read_bytes(&got, 1, 0x100, guest, 0x5000);
    printf("%u %#llx %d %#llx %d\n", r, (unsigned long long)got, marked_at == (uintptr_t)guest,
           (unsigned long long)marked_n, copied);
    return 0;
}
"""


def test_a_read_of_a_file_held_in_memory_marks_its_pages(tmp_path: Path) -> None:
    """A .nup's compressed files are decoded at open and read with a memcpy: it marked no page, so with the page marks
    answering (Linux by default) the GPU's copy of what the game read into was never seen to change."""
    cut = {"read.inc": srccut.function(SOURCE, "static uint32_t read_bytes(")}
    out = srccut.run(srccut.build(tmp_path, MEMORY_READ, cut, name="m"))
    assert out.stdout.split() == ["0", "0x2f00", "1", "0x2f00", "1"], out.stdout + out.stderr


TRACE = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#define ROMFS_HANDLE_BASE 100
enum { RT_TRACE_FS = 8 };
typedef struct { int i; } Entry;
static unsigned rt_trace;
static uint64_t handles[4] = {0, 1, 9}, file_count = 5;
static uint8_t handle_cat[4];
static double clock_s = 1;
static double now_s(void) { return clock_s; }
static unsigned plat_thread_id(void) { return 77; }
static Entry entry(uint64_t i) { return (Entry){(int)i}; }
static const char *entry_name(Entry e) { return e.i ? "?" : "Gyml/A.bgyml"; }
static void audio_tag_write(uintptr_t p, uint64_t n, uint8_t cat) { (void)p, (void)n, (void)cat; }
static void rt_log(const char *fmt, ...) {
    va_list a;
    va_start(a, fmt);
    vprintf(fmt, a);
    va_end(a);
    printf("\n");
}
static uint32_t read_bytes(uint64_t *out, uint64_t h, int64_t offset, void *buffer, uint64_t size) {
    (void)offset, (void)buffer;
    clock_s += 0.0125;
    *out = size;
    return h == 103;   // an invalid handle
}
#include "trace.inc"
#include "romread.inc"
int main(void) {
    uint64_t n;
    romfs_read(&n, 101, 0, NULL, 640);
    rt_trace = RT_TRACE_FS;
    romfs_read(&n, 101, 0, NULL, 640);
    romfs_read(&n, 102, 0, NULL, 20);   // a file an overlay adds: past the index
    romfs_read(&n, 103, 0, NULL, 20);
    return 0;
}
"""


def test_the_trace_says_which_thread_read_and_for_how_long(tmp_path: Path) -> None:
    cut = {
        "trace.inc": srccut.function(SOURCE, "void fs_trace("),
        "romread.inc": srccut.function(SOURCE, "uint32_t romfs_read("),
    }
    out = srccut.run(srccut.build(tmp_path, TRACE, cut, name="tr"))
    assert out.stdout.splitlines() == [
        "fs    0.000 t77 read 640 bytes in 12.50 ms Gyml/A.bgyml",
        "fs    0.012 t77 read 20 bytes in 12.50 ms (added file)",
    ], out.stdout + out.stderr
