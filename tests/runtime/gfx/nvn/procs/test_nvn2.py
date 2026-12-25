"""MKW_WRITE_WATCH of runtime/gfx/nvn/procs/nvn2.c, cut from the source over a scripted page state:

- `<addr>:<bytes>` arms its pages at every present, as before;
- `first:<addr>:<bytes>,...` arms several ranges, and only the pages a commit has just given, so that each logs its
  first write and the busy ones do not fill the log;
- only the committed read-write runs are made read-only: a hole would make Windows refuse the whole range;
- the pages the kernel is about to write (a file read) are writable again first: it refuses a read-only one.

Usage: uv run pytest tests/runtime/gfx/nvn/procs/test_nvn2.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/procs/nvn2.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum { PLAT_MEM_RESERVED = 1, PLAT_PROT_READ, PLAT_PROT_RW };
#define WW_MAX 16
static uint64_t ww_lo[WW_MAX], ww_hi[WW_MAX];
static int ww_n, ww_first;
static const char *setting;
static const char *cfg_get(const char *k) { return strcmp(k, "MKW_WRITE_WATCH") ? NULL : setting; }
#define rt_log(...) ((void)0)
static int write_watch_fault(uint64_t a, uint64_t r) { return (void)a, (void)r, 0; }
static void plat_mem_watch_hook(int (*f)(uint64_t, uint64_t)) { (void)f; }
static int state = PLAT_PROT_RW;
static struct { uint64_t frames; } gfx_counters;
static int plat_mem_state(uint64_t a, uint64_t limit, uint64_t *end) {   // the page at 0x12000 is a hole
    *end = a < 0x12000 && limit > 0x12000 ? 0x12000 : a == 0x12000 ? 0x13000 : limit;
    return a == 0x12000 ? PLAT_MEM_RESERVED : state;
}
static int plat_mem_protect(uint64_t a, uint64_t n, int prot) {
    return printf(" %llx+%llx%s", (unsigned long long)a, (unsigned long long)n, prot == PLAT_PROT_RW ? "w" : "");
}
#include "watch.inc"

int main(int argc, char **argv) {
    setting = argc > 1 ? argv[1] : NULL;
    printf("commit"), nvn2_write_watch_arm(0x10000, 0x20000);
    printf(" present"), nvn2_write_watch_arm(0, 0);
    printf(" kernel"), state = PLAT_PROT_READ, nvn2_write_watch_kernel(0x14010, 0x20);   // a file read into 0x14010
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("static void write_watch_read(", "void nvn2_write_watch_kernel(", "void nvn2_write_watch_arm(")
    cut = "\n".join(srccut.function(SOURCE, h) for h in heads)
    return srccut.build(tmp_path_factory.mktemp("watch"), HARNESS, {"watch.inc": cut}, "watch")


@pytest.mark.parametrize(
    ("setting", "armed"),
    [
        ("14008:10", "commit 14000+1000 present 14000+1000 kernel 14000+1000w"),
        ("11000:3000", "commit 11000+1000 13000+1000 present 11000+1000 13000+1000 kernel"),
        ("first:1f000:2000,30000:1000,14000:1000", "commit 1f000+1000 14000+1000 present kernel 14000+1000w"),
        ("nonsense", "commit present kernel"),
    ],
)
def test_the_watch_arms_its_committed_pages(exe: Path, setting: str, armed: str) -> None:
    assert srccut.run(exe, setting).stdout == armed
