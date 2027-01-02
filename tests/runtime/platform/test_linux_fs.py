"""Linux file system calls of runtime/platform/linux_fs.c under the save data and the spill file, cut from the real
source and run on a folder of the test:

- plat_file_lock: the first lock of a profile's file is taken (1) and a second one, while the first lives, is refused
  (0), so two games do not share one profile (ecdc1abf).
- plat_fs_unlink / plat_fs_rmdir: an entry in a read-only folder (a save folder copied from elsewhere) is removed once
  the folder gets its owner's write bit back (ecdc1abf); a missing one is PLAT_FS_NOT_FOUND, a full folder
  PLAT_FS_NOT_EMPTY, and a symbolic link to a folder goes, not the folder.
- plat_file_fs_free: the free bytes of the file's volume, as statvfs gives them, so the spill file leaves 2 GiB free
  (ea30a103, #806).

Usage: uv run pytest tests/runtime/platform/test_linux_fs.py
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys

import pytest

import srccut

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux's flock, statvfs and modes")

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/linux_fs.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>

enum { PLAT_FS_OK, PLAT_FS_NOT_FOUND, PLAT_FS_EXISTS, PLAT_FS_NOT_EMPTY, PLAT_FS_BUSY, PLAT_FS_ERROR };
typedef struct PlatFile PlatFile;

#include "fs.inc"

int main(int argc, char **argv) {
    const char *s = argv[1], *p = argv[2];
    if (!strcmp(s, "lock")) {
        int a = plat_file_lock(p), b = plat_file_lock(p);
        printf("%d %d\n", a, b);
    } else if (!strcmp(s, "unlink")) {
        printf("%d\n", plat_fs_unlink(p));
    } else if (!strcmp(s, "rmdir")) {
        printf("%d\n", plat_fs_rmdir(p));
    } else {
        int fd = open(p, O_RDONLY);
        long long n = (long long)plat_file_fs_free((PlatFile *)(intptr_t)(fd + 1));
        printf("%lld\n", n);
    }
    (void)argc;
    return 0;
}
"""

OK, NOT_FOUND, NOT_EMPTY = 0, 1, 3


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = "".join(
        srccut.function(SOURCE, head)
        for head in (
            "int plat_file_lock(",
            "static int fd_of(",
            "int64_t plat_file_fs_free(",
            "static int fs_err(",
            "static int remove_entry(",
            "int plat_fs_rmdir(",
            "int plat_fs_unlink(",
        )
    )
    return srccut.build(tmp_path_factory.mktemp("fs"), HARNESS, {"fs.inc": cut})


def run(exe: Path, *args: str) -> str:
    return srccut.output(exe, *args).strip()


def test_a_profile_is_locked_once(exe: Path, tmp_path: Path) -> None:
    assert run(exe, "lock", str(tmp_path / "profile.lock")) == "1 0"  # ecdc1abf
    assert run(exe, "lock", str(tmp_path / "missing/profile.lock")) == "-1 -1"


@pytest.fixture
def readonly(tmp_path: Path):  # a save folder copied read-only, with a file, a folder and a link to a folder
    d = tmp_path / "save"
    (d / "sub").mkdir(parents=True)
    (d / "full").mkdir()
    (d / "full/x").write_bytes(b"x")
    (d / "data.bin").write_bytes(b"save")
    (tmp_path / "target").mkdir()
    (d / "link").symlink_to(tmp_path / "target")
    d.chmod(stat.S_IRUSR | stat.S_IXUSR)
    yield d
    d.chmod(stat.S_IRWXU)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root writes into a read-only folder")
def test_entries_of_a_read_only_folder_are_removed(exe: Path, readonly: Path) -> None:
    assert run(exe, "unlink", str(readonly / "data.bin")) == str(OK)  # ecdc1abf
    assert not (readonly / "data.bin").exists()
    assert readonly.stat().st_mode & stat.S_IWUSR
    readonly.chmod(stat.S_IRUSR | stat.S_IXUSR)
    assert run(exe, "rmdir", str(readonly / "sub")) == str(OK)
    assert not (readonly / "sub").exists()


def test_removal_errors_and_links(exe: Path, readonly: Path) -> None:
    assert run(exe, "unlink", str(readonly / "none")) == str(NOT_FOUND)
    assert run(exe, "rmdir", str(readonly / "full")) == str(NOT_EMPTY)
    assert run(exe, "rmdir", str(readonly / "link")) == str(OK)
    assert not (readonly / "link").is_symlink() and (readonly.parent / "target").is_dir()


def test_the_free_bytes_of_a_files_volume(exe: Path, tmp_path: Path) -> None:
    f = tmp_path / "spill"
    f.write_bytes(b"\0" * 4096)
    v = os.statvfs(tmp_path)
    assert abs(int(run(exe, "free", str(f))) - v.f_bavail * v.f_frsize) < 256 << 20  # ea30a103, #806
