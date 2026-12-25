"""What the game sees of a save folder with folders that are not its own (runtime/sdk/fs/fs_host.c, #1310): the game
walks the save with 25 KB of stack for each level of folders, and a third level closed it at every start. Below the
save's root only the files are listed; the root, and mounts that are not the save, are listed whole.

Usage: uv run pytest tests/runtime/sdk/fs/test_fs_host_nested.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/fs_host.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { FS_R_INVALID_ARGUMENT = 1, FS_R_PATH_NOT_FOUND, FS_ENTRY_DIRECTORY = 0, FS_ENTRY_FILE = 1 };
enum { PLAT_FS_MISSING = -1, PLAT_FS_FILE, PLAT_FS_DIR };
enum { M_FREE, M_SAVE, M_TEMP, M_CACHE, M_SAVE_RO };
enum { PATH_CAP = 1100, NDIRS = 4 };
#define DIR_BASE 0x100ull
typedef int PlatMutex;
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    printf("log: ");
    vprintf(f, ap);
    printf("\n");
    va_end(ap);
}
static void rt_fatal(const char *f, ...) { printf("fatal: %s\n", f); exit(3); }
static void need(int c, const char *m) { if (!c) rt_fatal(m); }
static uint32_t fs_result(int e) { return (uint32_t)e; }
static int romfs_owns(const char *p) { (void)p; return 0; }
typedef int (*ListFn)(const char *name, int kind, uint64_t size, void *ctx);
static uint32_t romfs_list(const char *p, int (*f)(const char *, int, uint64_t, void *), void *c) {
    (void)p, (void)f, (void)c;
    return 1;
}
static int plat_fs_kind(const char *p) { (void)p; return PLAT_FS_DIR; }
// every folder holds the same: two files with a folder between them
static int plat_fs_list(const char *p, ListFn f, void *c) {
    (void)p;
    f("account.sav", PLAT_FS_FILE, 5, c), f("extra", PLAT_FS_DIR, 0, c), f("ghost_list.sav", PLAT_FS_FILE, 7, c);
    return 0;
}
static uint32_t host_path_kind(const char *p, char *out, size_t cap, int *kind) {
    *kind = !strncmp(p, "save:", 5) ? M_SAVE : !strncmp(p, "saver:", 6) ? M_SAVE_RO : M_TEMP;
    snprintf(out, cap, "%s", p);
    return 0;
}
static uint64_t marked_at, marked_n;   // the game's pages written (MKW_PAGE_MARKS)
static void mem_mark(uint64_t a, uint64_t n) { marked_at = a, marked_n = n; }
#include "cut.c"
int main(int argc, char **argv) {
    for (int a = 1; a < argc; a++) {
        uint64_t h = 0;
        static DirectoryEntry e[8];
        int64_t n = 0;
        if (open_directory(&h, argv[a], 3) || read_directory(&n, e, h, 8)) return 2;
        if (marked_at != (uintptr_t)e || marked_n != (uint64_t)n * sizeof *e) return 4;   // the entries, all of them
        printf("%s", argv[a]);
        for (int i = 0; i < n; i++) printf(" %s%s", e[i].name, e[i].type == FS_ENTRY_DIRECTORY ? "/" : "");
        printf("\n");
        listing_free(dirs[h - DIR_BASE].e, dirs[h - DIR_BASE].n), dirs[h - DIR_BASE].used = 0;
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = (
        srccut.between(SOURCE, "typedef struct { char *name;", "static Mount mounts[")
        + "static Dir dirs[NDIRS];\nstatic PlatMutex lock;\n"
        + srccut.between(SOURCE, "// ---- directory listings", "// dir/name in a malloc'd string.")
        + srccut.between(SOURCE, "typedef struct { char name[769];", "static uint32_t create_directory(")
        + srccut.between(SOURCE, "static int romfs_listed(", "static void close_directory(")
    )
    return srccut.build(tmp_path_factory.mktemp("fs_nested"), HARNESS, {"cut.c": cuts})


@pytest.mark.parametrize("path", ["save:/Play", "save:/Play/", "saver:/Play"])
def test_a_folder_inside_the_saves_own_is_left_out(exe: Path, path: str) -> None:
    lines = srccut.run(exe, path).stdout.splitlines()
    assert lines[-1] == f"{path} account.sav ghost_list.sav"
    assert lines[0].startswith('log: fs: the folder "extra" inside')


@pytest.mark.parametrize("path", ["save:/", "temp:/Play"])
def test_the_root_and_other_mounts_are_listed_whole(exe: Path, path: str) -> None:
    assert srccut.run(exe, path).stdout.splitlines() == [f"{path} account.sav extra/ ghost_list.sav"]
