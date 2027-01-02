"""The compute programs stuck in a GPU's driver at a prewarm (runtime/gfx/vk/pipe/vk_pipe_stuck.c), the whole file built
with the device key and files on disk:

- the stuck programs go to pipeline-pairs.stuck beside pipeline-pairs.bin under the device and driver key, and the next
  start on that driver reads them back, so its prewarm queues them no more (ae411b08, #1051 #1031: every start on AMD's
  Windows driver waited 20 s for programs that never come back from its compiler).
- another driver's file is ignored (each program tried again); a malformed line is skipped; one added twice is kept
  once; nothing is written without one.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_stuck.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_stuck.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define strtok_r strtok_s
#endif

#define PLAT_PATH_MAX 260
#define VK_GPU_CACHE_KEY_MAX 96
typedef struct { const char *dev; } VkPhysicalDeviceProperties;
typedef struct { VkPhysicalDeviceProperties props; } VkCtx;
static VkCtx ctx;
static const VkCtx *vk_ctx(void) { return &ctx; }
static void vk_gpu_key_of(const VkPhysicalDeviceProperties *p, char *out, size_t n) { snprintf(out, n, "%s", p->dev); }
static void rt_log(const char *f, ...) { (void)f; }
static void *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    char *b = malloc(65536);
    *size = fread(b, 1, 65536, f);
    fclose(f);
    return b;
}
static int plat_file_write_atomic(const char *path, const void *d, size_t n) {
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    fwrite(d, 1, n, f);
    fclose(f);
    return 1;
}

#include "stuck.inc"

int main(int argc, char **argv) {   // PAIRS_PATH DEVICE add|has KEYBYTE:FIRST...
    ctx.props.dev = argv[2];
    stuck_load(argv[1]);
    for (int i = 4; i < argc; i++) {
        unsigned b, first;
        sscanf(argv[i], "%u:%u", &b, &first);
        uint8_t key[32];
        memset(key, (int)b, 32);
        if (argv[3][0] == 'a') stuck_add(key, first);
        else printf("%d", stuck_has(key, first));
    }
    if (argv[3][0] == 'a') stuck_write();
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "vk_pipe_internal.h"', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("stuck"), HARNESS, {"stuck.inc": body})


def run(exe: Path, pairs: Path, dev: str, mode: str, *recs: str) -> str:
    return srccut.output(exe, str(pairs), dev, mode, *recs).strip()


def test_a_start_reads_what_the_last_one_found_stuck(exe: Path, tmp_path: Path) -> None:
    pairs = tmp_path / "pipeline-pairs.bin"
    run(exe, pairs, "amd-26.10", "add", "171:3", "171:3", "205:0")
    text = (tmp_path / "pipeline-pairs.stuck").read_text().splitlines()
    assert text == ["amd-26.10", "ab" * 32 + " 3", "cd" * 32 + " 0"]  # one added twice, kept once
    assert run(exe, pairs, "amd-26.10", "has", "171:3", "205:0", "171:4", "1:3") == "1100"  # ae411b08, #1051


def test_another_driver_tries_them_again(exe: Path, tmp_path: Path) -> None:
    pairs = tmp_path / "pipeline-pairs.bin"
    run(exe, pairs, "amd-26.10", "add", "171:3")
    assert run(exe, pairs, "amd-26.11", "has", "171:3") == "0"


def test_a_malformed_line_is_skipped(exe: Path, tmp_path: Path) -> None:
    (tmp_path / "pipeline-pairs.stuck").write_text(
        "dev\nzz" + "ab" * 31 + " 3\n" + "ab" * 32 + "\n" + "cd" * 32 + " 7\n"
    )
    assert run(exe, tmp_path / "pipeline-pairs.bin", "dev", "has", "171:3", "205:7") == "01"


def test_nothing_is_written_without_a_stuck_program(exe: Path, tmp_path: Path) -> None:
    run(exe, tmp_path / "pipeline-pairs.bin", "dev", "add")
    assert not (tmp_path / "pipeline-pairs.stuck").exists()
