"""The answers to «has this ASTC texture any alpha» kept in memory and in astc-alpha.bin
(runtime/gfx/vk/tex/vk_tex_alpha.c), the file built alone with the block decoder counted: the same bytes are scanned
once, also in a later launch; the same bytes with another block size are another texture; an answer whose storage
changed under the scan is not kept; a file cut short or not ours is replaced whole; and MKW_ALPHA_CACHE=0 scans all.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_alpha.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/tex/vk_tex_alpha.c"
HMAP = SOURCE.parents[2] / "nvn/api/nvn_hmap.h"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "nvn_hmap.inc"

#define PLAT_PATH_MAX 512
typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_init(PlatCond *c) { (void)c; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { (void)c, (void)m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void plat_thread_background(void) {}
static int plat_thread_spawn(void (*f)(void *), void *a, const char *n, size_t s) { (void)n, (void)s; f(a); return 1; }
#define rt_log(...) ((void)0)
static uint64_t plat_now_ns(void) { return 0; }
static const char *dir;
static const char *cfg_game_dir(void) { return dir; }
static int rt_knob(const char *n, const char *d) { const char *e = getenv(n); return atoi(e ? e : d); }
static uint8_t *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    uint8_t *b = malloc(1 << 20);
    *size = fread(b, 1, 1 << 20, f);
    fclose(f);
    return b;
}
static int whole;
static int plat_file_write_atomic(const char *path, const void *d, size_t n) {
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    whole++;
    int ok = fwrite(d, 1, n, f) == n;
    return !fclose(f) && ok;
}
static uint64_t vk_texpre_hash(const void *p, uint64_t n) {
    const uint8_t *b = p;
    uint64_t h = 1469598103934665603ull;
    for (uint64_t i = 0; i < n; i++) h = (h ^ b[i]) * 1099511628211ull;
    return h;
}
typedef void TexParFn(void *, uint32_t);
static void tex_par_for(uint32_t n, TexParFn *fn, void *ctx) { for (uint32_t i = 0; i < n; i++) fn(ctx, i); }
static int decoded;
static uint8_t *dirty;   // the game writes the storage while it is scanned
static _Bool astc_block_alpha_one(const uint8_t b[16], uint32_t w, uint32_t h) {
    (void)w, (void)h;
    decoded++;
    if (dirty) *dirty = 0x55;
    return b[15] == 0xff;
}
#include "alpha.inc"

// DIR, then textures KIND SEED BLOCK: kind o (one partition, no alpha mode), 1 (alpha mode, alpha 1), a (alpha), z
// (zeros), w (written during the scan). One line each: answer, blocks decoded; at the end the counts and whole writes.
int main(int argc, char **argv) {
    static uint8_t t[4096];
    dir = argv[1];
    for (int i = 2; i + 2 < argc; i += 3) {
        char k = argv[i][0];
        memset(t, 0, sizeof t);
        for (int b = 0; k != 'z' && b < 4096; b += 16) {
            t[b] = 0x42, t[b + 1] = k == 'o' ? 0 : 0x80;   // the block mode; bits 13-16: colour endpoint mode 0 or 4
            t[b + 8] = (uint8_t)atoi(argv[i + 1]), t[b + 15] = k == 'a' && b == 2048 ? 0 : 0xff;
        }
        decoded = 0, dirty = k == 'w' ? t + 4088 : NULL;
        uint64_t hash = 1;
        int one = tex_astc_no_alpha(t, sizeof t, atoi(argv[i + 2]), atoi(argv[i + 2]), &hash);
        // the storage's hash, for vk_tex_keep.c: none of bytes written meanwhile, nor without the cache
        const char *off = getenv("ALPHA_CACHE");
        if (hash != (k == 'w' || (off && !atoi(off)) ? 0 : vk_texpre_hash(t, sizeof t))) printf("wrong hash ");
        printf("%d %s\n", one, decoded ? "decoded" : "-");
    }
    tex_alpha_stop();
    int64_t h, m, u;
    tex_alpha_counts(&h, &m, &u);
    printf("hits %d misses %d unstable %d whole %d\n", (int)h, (int)m, (int)u, whole);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cuts = {
        "nvn_hmap.inc": HMAP.read_text(encoding="utf-8").replace("#pragma once", ""),
        "alpha.inc": text[text.index("#define ASTC_ALPHA_CEM") :],
    }
    return srccut.build(tmp_path_factory.mktemp("vk_tex_alpha"), HARNESS, cuts)


def run(exe: Path, folder: Path, textures: str) -> list[str]:
    r = srccut.run(exe, str(folder), *textures.split())
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_the_same_bytes_are_scanned_once_also_in_a_later_launch(exe: Path, tmp_path: Path) -> None:
    textures = "o 1 4  1 1 4  a 1 4  z 0 4"
    first = ["1 -", "1 decoded", "0 decoded", "0 -"]
    assert run(exe, tmp_path, textures + "  1 1 4") == [*first, "1 -", "hits 1 misses 4 unstable 0 whole 1"]
    assert (tmp_path / "astc-alpha.bin").stat().st_size == 8 + 4 * 8
    assert run(exe, tmp_path, textures) == ["1 -", "1 -", "0 -", "0 -", "hits 4 misses 0 unstable 0 whole 0"]
    # new answers are appended to the ones there
    assert run(exe, tmp_path, "1 2 4  1 1 4") == ["1 decoded", "1 -", "hits 1 misses 1 unstable 0 whole 0"]
    assert (tmp_path / "astc-alpha.bin").stat().st_size == 8 + 5 * 8


def test_another_block_size_is_another_texture(exe: Path, tmp_path: Path) -> None:
    assert run(exe, tmp_path, "1 1 4  1 1 8") == ["1 decoded", "1 decoded", "hits 0 misses 2 unstable 0 whole 1"]


def test_storage_written_during_the_scan_is_not_kept(exe: Path, tmp_path: Path) -> None:
    out = run(exe, tmp_path, "w 1 5")
    assert out[-1] == "hits 0 misses 1 unstable 1 whole 0"
    assert not (tmp_path / "astc-alpha.bin").exists()


@pytest.mark.parametrize(("damage", "hits"), [("cut", 1), ("foreign", 0)])
def test_a_damaged_file_is_written_whole_again(exe: Path, tmp_path: Path, damage: str, hits: int) -> None:
    run(exe, tmp_path, "1 1 4  1 2 4")
    f = tmp_path / "astc-alpha.bin"
    f.write_bytes(f.read_bytes()[:-3] if damage == "cut" else b"another file" * 9)
    assert run(exe, tmp_path, "1 1 4  1 2 4")[-1] == f"hits {hits} misses {2 - hits} unstable 0 whole 1"
    assert run(exe, tmp_path, "1 1 4  1 2 4")[-1] == "hits 2 misses 0 unstable 0 whole 0"


def test_off_scans_every_time_and_writes_nothing(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALPHA_CACHE", "0")
    assert run(exe, tmp_path, "1 1 4  1 1 4") == ["1 decoded", "1 decoded", "hits 0 misses 0 unstable 0 whole 0"]
    assert not (tmp_path / "astc-alpha.bin").exists()
