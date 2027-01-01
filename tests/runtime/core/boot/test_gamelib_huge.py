"""The optional code remap of runtime/core/boot/gamelib.c accepts only a byte count that fits.

The kernel may leave the remapped code on ordinary pages, so the log can only confirm the remap.
Usage: uv run pytest tests/runtime/core/boot/test_gamelib_huge.py
"""

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/boot/gamelib.c"

HARNESS = r"""
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { uint64_t base, *count, *addrs, *fns; } RtGameModule;
typedef struct { const RtGameModule *modules; } RtGame;
static const char *value;
static const char *cfg_get(const char *name) { return !strcmp(name, "MKW_GAMELIB_HUGE") ? value : NULL; }
#define rt_log printf
static uint64_t plat_now_ns(void) { return 0; }
static uint64_t plat_code_huge(const void *code, uint64_t bytes) {
    printf("code %llu bytes %llu\n", (unsigned long long)(uintptr_t)code, (unsigned long long)bytes);
    return 2u << 20;
}
#include "huge.inc"
int main(int argc, char **argv) {
    uint64_t n = 2, addrs[] = {0x1000, 0x1100}, fns[] = {10, 11};
    RtGameModule m = {0x1000, &n, addrs, fns};
    RtGame g = {&m};
    value = argc > 1 ? argv[1] : NULL;
    huge_pages(&g);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static void huge_pages(")
    return srccut.build(tmp_path_factory.mktemp("gamelib-huge"), HARNESS, {"huge.inc": cut})


def test_report_remapped_bytes(exe: Path) -> None:
    assert srccut.run(exe).stdout == srccut.run(exe, "0").stdout == ""
    out = srccut.run(exe, "4.5")
    assert out.returncode == 0
    assert out.stdout.startswith("code 11 bytes 4718592\ngamelib: 2 MiB of code remapped, huge pages requested")


@pytest.mark.parametrize("value", ["-1", "4junk", "inf", "NaN", "1e500", "17592186044416"])
def test_bad_size_leaves_the_mapping_untouched(exe: Path, value: str) -> None:
    result = srccut.run(exe, value)
    assert result.returncode == 0
    assert result.stdout.startswith("gamelib: invalid MKW_GAMELIB_HUGE")
