"""The write-back cache's file names and size cap of runtime/gfx/vk/tex/vk_texpre.c (raw_name, cap_bytes), cut from the
real source:

- raw_name: <hash>.<encoder id>.bc7.raw or .bc1.raw of this encoder is the cache's (1, with its hash and BC kind);
  another encoder's or the old spelling without an id is stale (0, the start pass deletes it); anything else is not
  the cache's (-1, left alone): upper case, a sign, 0x, a short hash or another extension (f0529143, #960).
- MKW_TEXPRE_MAX_MIB: a whole number of MiB; a typo, a sign or a value that would wrap keeps the 40 GiB default.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_texpre.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_texpre.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static struct { uint32_t enc; } T = {0x1234abcd};
static const char *env;
static const char *cfg_get(const char *k) { (void)k; return env; }
static void rt_log(const char *f, ...) { (void)f; }

#include "texpre.inc"

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "name")) {
        uint64_t h = 0;
        int bc = 0, r = raw_name(argv[2], &h, &bc);
        if (r >= 0) printf("%d %llx %d\n", r, (unsigned long long)h, bc);
        else printf("%d\n", r);
    } else {
        env = argc > 2 ? argv[2] : NULL;
        printf("%llu\n", (unsigned long long)(cap_bytes() >> 20));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int raw_name(")
    cut += srccut.between(SOURCE, "#define WB_CAP_MIB", "static void wb_pass(void *arg);")
    cut += srccut.function(SOURCE, "static uint64_t cap_bytes(")
    return srccut.build(tmp_path_factory.mktemp("texpre"), HARNESS, {"texpre.inc": cut})


def run(exe: Path, *args: str) -> str:
    return srccut.output(exe, *args).strip()


H = "00ff00ff00ff00ff"


@pytest.mark.parametrize(
    ("name", "want"),
    [
        (f"{H}.1234abcd.bc7.raw", "1 ff00ff00ff00ff 1"),
        (f"{H}.1234abcd.bc1.raw", "1 ff00ff00ff00ff 2"),
        (f"{H}.0000beef.bc7.raw", "0 ff00ff00ff00ff 1"),  # f0529143: another encoder's blocks
        (f"{H}.bc7.raw", "0 ff00ff00ff00ff 1"),  # before the id was in the name
        (f"{H.upper()}.1234abcd.bc7.raw", "-1"),
        (f"{H}.1234ABCD.bc7.raw", "-1"),
        ("+0ff00ff00ff00ff.1234abcd.bc7.raw", "-1"),
        ("0x0ff00ff00ff00ff.bc7.raw", "-1"),
        ("00ff00ff00ff00f.1234abcd.bc7.raw", "-1"),
        (f"{H}.1234abcd.bc7.zst", "-1"),
        (f"{H}.1234abc.bc7.raw", "-1"),
        (f"{H}.bc7.raw.tmp", "-1"),
    ],
)
def test_raw_names(exe: Path, name: str, want: str) -> None:
    assert run(exe, "name", name) == want


def test_cap(exe: Path) -> None:
    assert run(exe, "cap") == "40960"
    assert run(exe, "cap", "") == "40960"
    assert run(exe, "cap", "2048") == "2048"
    assert run(exe, "cap", "0") == "0"  # no cap
    for typo in ("off", "-1", "2 GiB", "99999999999999999999"):
        assert run(exe, "cap", typo) == "40960", typo
