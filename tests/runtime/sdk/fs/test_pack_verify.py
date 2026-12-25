"""mkw --verify on a loose copy (runtime/sdk/fs/pack_verify.c verify_loose), cut from the source over a made-up tree:
every .zs under the folders the game reads before the title is checked, in their subfolders too (#404's damaged file was
System/GymlArchive/general_format.Product_180.sarc.zs, a loose copy's); other folders, other files and hidden ones are
left alone, and one damaged file makes the exit code 1.

Usage: uv run pytest tests/runtime/sdk/fs/test_pack_verify.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/sdk/fs/pack_verify.c"

HARNESS = r"""
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define MAX_LISTED 50
typedef struct { const char *name; int dir, link, hidden; uint64_t size; int64_t mtime; } PlatDirEntry;
static int64_t plat_now_ms(void) { return 0; }

// path (a folder ends in '/') and what it holds: "ok", "bad" (does not decompress) or "" (does not read back)
static char **tree;
static int n_tree;
static int plat_dir_list(const char *dir, int (*cb)(const PlatDirEntry *, void *), void *ctx) {
    size_t n = strlen(dir);
    for (int i = 0; i < n_tree; i++) {
        char name[256];
        const char *p = tree[i];
        if (strncmp(p, dir, n) || p[n] != '/' || !p[n + 1]) continue;
        snprintf(name, sizeof name, "%s", p + n + 1);
        *strchr(name, '=') = 0;
        char *slash = strchr(name, '/');
        if (slash && slash[1]) continue;   // deeper
        if (slash) *slash = 0;
        PlatDirEntry e = {.name = name, .dir = slash != NULL, .hidden = name[0] == '.'};
        if (!cb(&e, ctx)) break;
    }
    return 0;
}
static uint8_t *plat_file_read(const char *path, uint64_t *size) {
    size_t n = strlen(path);
    for (int i = 0; i < n_tree; i++)
        if (!strncmp(tree[i], path, n) && tree[i][n] == '=' && tree[i][n + 1]) {
            *size = strlen(tree[i] + n + 1);
            return (uint8_t *)strcpy(malloc(*size + 1), tree[i] + n + 1);
        }
    return NULL;
}
static const char *zs_check(const uint8_t *data, uint64_t size) { return size == 2 && data[0] == 'o' ? NULL : "cut short"; }
#include "loose.inc"

int main(int argc, char **argv) {
    tree = argv + 1, n_tree = argc - 1;
    return verify_loose("r");
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int ends_zs(") + srccut.between(
        SOURCE, "static const char *const LOOSE_DIRS[]", "int pack_verify_main("
    )
    return srccut.build(
        tmp_path_factory.mktemp("verify"), HARNESS, {"loose.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror")
    )


GOOD = (
    "r/System/=",
    "r/System/a.zs=ok",
    "r/System/GymlArchive/=",
    "r/System/GymlArchive/p.sarc.zs=ok",
    "r/Shader/=",
    "r/Shader/t.zs=ok",
)


def test_a_good_copy(exe: Path) -> None:
    r = srccut.run(exe, *GOOD)
    assert r.returncode == 0
    assert r.stdout.startswith("verify: 3 files, 6 bytes, 0 damaged")


def test_damaged_files_are_named(exe: Path) -> None:
    r = srccut.run(exe, *GOOD[:3], "r/System/GymlArchive/p.sarc.zs=bad", "r/Shader/=", "r/Shader/t.zs=")
    assert r.returncode == 1
    assert "damaged: romfs/System/GymlArchive/p.sarc.zs (cut short)" in r.stdout
    assert "damaged: romfs/Shader/t.zs (does not read back)" in r.stdout
    assert "2 damaged" in r.stdout


def test_only_what_the_game_reads_first(exe: Path) -> None:
    r = srccut.run(exe, *GOOD, "r/Tex/=", "r/Tex/x.zs=bad", "r/System/b.byml=bad", "r/System/._a.zs=bad")
    assert r.returncode == 0
    assert "verify: 3 files" in r.stdout
