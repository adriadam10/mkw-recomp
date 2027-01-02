"""The clock and file-system calls of runtime/platform/win32_sys.c, cut from the real source and built on any host
against a scripted Win32 file system and C runtime:

- plat_gmtime and plat_localtime take 1970 to 3000 only: outside that range the UCRT's gmtime_s and localtime_s are
  an invalid parameter, which ends the process (#310).
- plat_fs_kind: a symbolic link or a junction is a link; any other reparse point (a OneDrive placeholder, a
  deduplicated file) is the file or directory it stands for.
- plat_fs_rmdir and plat_fs_unlink remove read-only entries too (a save folder copied from another emulator), and an
  error keeps its OS code for plat_fs_os_error and maps to PLAT_FS_*: a held file is busy, not an error.

Usage: uv run pytest tests/runtime/platform/test_win32_sys.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32_sys.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <wchar.h>

// the C runtime: an out-of-range time is the UCRT's invalid parameter, which ends the process
#define PLAT_TIME_MAX 32535215999ll
static int fake_time_s(struct tm *out, const int64_t *t) {
    if (*t < 0 || *t > PLAT_TIME_MAX) { printf("invalid parameter\n"); exit(9); }
    memset(out, 0, sizeof *out);
    out->tm_year = (int)(70 + *t / 31556952);
    return 0;
}
#define time_t int64_t
#define gmtime_s fake_time_s
#define localtime_s fake_time_s
#define __thread _Thread_local

// Win32's file calls over a table of entries: attributes, a reparse tag, a sharing violation
typedef unsigned long DWORD;
typedef void *HANDLE;
typedef int BOOL;
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define INVALID_FILE_ATTRIBUTES ((DWORD)-1)
enum { FILE_ATTRIBUTE_READONLY = 1, FILE_ATTRIBUTE_DIRECTORY = 0x10, FILE_ATTRIBUTE_REPARSE_POINT = 0x400 };
enum { IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003u, IO_REPARSE_TAG_SYMLINK = 0xA000000Cu, IO_REPARSE_TAG_CLOUD = 0x9000001Au };
enum { ERROR_FILE_NOT_FOUND = 2, ERROR_PATH_NOT_FOUND = 3, ERROR_ACCESS_DENIED = 5, ERROR_SHARING_VIOLATION = 32,
       ERROR_FILE_EXISTS = 80, ERROR_DIR_NOT_EMPTY = 145, ERROR_ALREADY_EXISTS = 183, ERROR_DIRECTORY = 267 };
enum { MOVEFILE_WRITE_THROUGH = 8 };
enum { PLAT_FS_OK, PLAT_FS_NOT_FOUND, PLAT_FS_EXISTS, PLAT_FS_NOT_EMPTY, PLAT_FS_BUSY, PLAT_FS_ERROR };
enum { PLAT_FS_MISSING = -1, PLAT_FS_FILE, PLAT_FS_DIR, PLAT_FS_LINK };
typedef struct { DWORD dwFileAttributes; DWORD dwReserved0; } WIN32_FIND_DATAW;
#define WPATH 2048
static int widen(const char *s, wchar_t *w, int cap) {
    if ((unsigned char)*s == 0xff) { w[0] = 0; return 0; }   // not UTF-8
    int i = 0;
    for (; s[i] && i < cap - 1; i++) w[i] = (wchar_t)s[i];
    w[i] = 0;
    return 1;
}
static struct { const char *name; DWORD attr, tag; int held, gone; } ents[] = {
    {"file", 0, 0, 0, 0},
    {"dir", FILE_ATTRIBUTE_DIRECTORY, 0, 0, 0},
    {"symlink", FILE_ATTRIBUTE_REPARSE_POINT, IO_REPARSE_TAG_SYMLINK, 0, 0},
    {"junction", FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY, IO_REPARSE_TAG_MOUNT_POINT, 0, 0},
    {"onedrive-file", FILE_ATTRIBUTE_REPARSE_POINT, IO_REPARSE_TAG_CLOUD, 0, 0},
    {"onedrive-dir", FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY, IO_REPARSE_TAG_CLOUD, 0, 0},
    {"ro-dir", FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_READONLY, 0, 0, 0},
    {"ro-file", FILE_ATTRIBUTE_READONLY, 0, 0, 0},
    {"held", 0, 0, 1, 0},
    {"full-dir", FILE_ATTRIBUTE_DIRECTORY, 0, 0, 0},
};
static DWORD last_error;
static DWORD GetLastError(void) { return last_error; }
static int find(const wchar_t *w) {
    for (int i = 0; i < (int)(sizeof ents / sizeof *ents); i++) {
        int k = 0;
        while (ents[i].name[k] && (wchar_t)ents[i].name[k] == w[k]) k++;
        if (!ents[i].name[k] && !w[k] && !ents[i].gone) return i;
    }
    return -1;
}
static BOOL fail(DWORD e) { last_error = e; return 0; }
static HANDLE FindFirstFileW(const wchar_t *w, WIN32_FIND_DATAW *fd) {
    int i = find(w);
    if (i < 0) return last_error = ERROR_FILE_NOT_FOUND, INVALID_HANDLE_VALUE;
    fd->dwFileAttributes = ents[i].attr, fd->dwReserved0 = ents[i].tag;
    return (HANDLE)1;
}
static BOOL FindClose(HANDLE h) { (void)h; return 1; }
static DWORD GetFileAttributesW(const wchar_t *w) { int i = find(w); return i < 0 ? INVALID_FILE_ATTRIBUTES : ents[i].attr; }
static BOOL SetFileAttributesW(const wchar_t *w, DWORD a) { int i = find(w); if (i >= 0) ents[i].attr = a; return i >= 0; }
static BOOL CreateDirectoryW(const wchar_t *w, void *sa) { (void)sa; return find(w) >= 0 ? fail(ERROR_ALREADY_EXISTS) : 1; }
static BOOL RemoveDirectoryW(const wchar_t *w) {
    int i = find(w);
    if (i < 0) return fail(ERROR_FILE_NOT_FOUND);
    if (!(ents[i].attr & FILE_ATTRIBUTE_DIRECTORY)) return fail(ERROR_DIRECTORY);
    if (ents[i].attr & FILE_ATTRIBUTE_READONLY) return fail(ERROR_ACCESS_DENIED);
    if (!strcmp(ents[i].name, "full-dir")) return fail(ERROR_DIR_NOT_EMPTY);
    ents[i].gone = 1;
    return 1;
}
static BOOL DeleteFileW(const wchar_t *w) {
    int i = find(w);
    if (i < 0) return fail(ERROR_FILE_NOT_FOUND);
    if (ents[i].attr & FILE_ATTRIBUTE_READONLY) return fail(ERROR_ACCESS_DENIED);
    if (ents[i].held) return fail(ERROR_SHARING_VIOLATION);
    ents[i].gone = 1;
    return 1;
}
static BOOL MoveFileExW(const wchar_t *a, const wchar_t *b, DWORD f) {
    (void)f;
    if (find(a) < 0) return fail(ERROR_FILE_NOT_FOUND);
    return find(b) >= 0 ? fail(ERROR_ALREADY_EXISTS) : 1;
}

#include "sys.inc"

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    if (!strcmp(s, "time")) {   // argv[2] seconds since 1970
        struct tm t;
        int64_t sec = atoll(argv[2]);
        int g = plat_gmtime(sec, &t), l = plat_localtime(sec, &t);
        printf("gmtime %d localtime %d\n", g, l);
    }
    if (!strcmp(s, "kind")) {
        const char *names[] = {"file", "dir", "symlink", "junction", "onedrive-file", "onedrive-dir", "nothing", "\xff"};
        for (int i = 0; i < 8; i++) printf("%d ", plat_fs_kind(names[i]));
        printf("\n");
    }
    if (!strcmp(s, "remove")) {   // each removal's result and OS error, then whether it is still there
        const char *rm[] = {"dir", "ro-dir", "full-dir", "file", "nothing"};
        const char *un[] = {"file2", "ro-file", "held"};
        for (int i = 0; i < 5; i++) {   // each call before its printf: MSVC's ABI evaluates the arguments right to left
            int r = plat_fs_rmdir(rm[i]);
            printf("rmdir %s %d %d\n", rm[i], r, plat_fs_os_error());
        }
        for (int i = 0; i < 3; i++) printf("unlink %s %d\n", un[i], plat_fs_unlink(un[i]));
        printf("left: ro-dir %d ro-file %d held %d\n", plat_fs_kind("ro-dir"), plat_fs_kind("ro-file"), plat_fs_kind("held"));
        int mk = plat_fs_mkdir("held");
        printf("mkdir dir %d rename file to held %d\n", mk, plat_fs_rename("held", "full-dir", 1));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "sys.inc": srccut.function(SOURCE, "int plat_localtime(")
        + srccut.function(SOURCE, "int plat_gmtime(")
        + srccut.between(SOURCE, "static __thread DWORD fs_last_error;", "int plat_fs_link(")
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("win32_sys"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    return srccut.output(exe, *args).splitlines()


@pytest.mark.parametrize(
    ("seconds", "ok"),
    [("0", 1), ("1796644800", 1), ("32535215999", 1), ("-1", 0), ("32535216000", 0), ("-9223372036854775807", 0)],
)
def test_clock_conversions_stay_in_the_ucrt_range(exe: Path, seconds: str, ok: int) -> None:
    # #310: a clock before 1970 or after 3000 ended the process inside gmtime_s
    assert out(exe, "time", seconds) == [f"gmtime {ok} localtime {ok}"]


def test_only_symlinks_and_junctions_are_links(exe: Path) -> None:
    # file, dir, symlink, junction, OneDrive file and folder, missing, a path that is not UTF-8
    assert out(exe, "kind") == ["0 1 2 2 0 1 -1 -1 "]


def test_read_only_entries_are_removed_and_errors_keep_their_code(exe: Path) -> None:
    assert out(exe, "remove") == [
        "rmdir dir 0 0",
        "rmdir ro-dir 0 0",  # read-only: its attribute taken off, then removed
        "rmdir full-dir 3 145",
        "rmdir file 1 267",
        "rmdir nothing 1 2",
        "unlink file2 1",
        "unlink ro-file 0",
        "unlink held 4",  # a sharing violation: busy, tried again by the caller
        "left: ro-dir -1 ro-file -1 held 0",
        "mkdir dir 2 rename file to held 2",
    ]
