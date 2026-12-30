"""Two parts of runtime/gfx/nvn/procs/nvn2.c, cut from the source. MKW_WRITE_WATCH over a scripted page state:

- `<addr>:<bytes>` arms its pages at every present, as before;
- `first:<addr>:<bytes>,...` arms several ranges, and only the pages a commit has just given, so that each logs its
  first write and the busy ones do not fill the log;
- only the committed read-write runs are made read-only: a hole would make Windows refuse the whole range;
- the pages the kernel is about to write (a file read) are writable again first: it refuses a read-only one.

And the code a program's key covers (nvn2_program_key), cut as tools/shaders/extract.py trim() cuts it: a key of other
bytes names no prepared SPIR-V.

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


KEY_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_fatal(...) abort()
static uint8_t control[0xd8], code[0x400];
static void rt_sha256(const void *p, size_t n, uint8_t key[32]) {
    (void)key;
    const uint8_t *b = p;
    if (memcmp(b, control, sizeof control) || memcmp(b + sizeof control, code, n - sizeof control)) abort();
    printf(" %zx", n - sizeof control);
}
#include "key.inc"

static void words(uint32_t at, uint32_t to, uint32_t word) {   // 16-byte words that begin with word
    for (; at < to; at += 16) memset(code + at, 0x11, 16), memcpy(code + at, &word, 4);
}

int main(void) {
    enum { HEADER = 1 | 4 << 5 | 1 << 10, NOP = 0x7918, ADD = 0x7210 };   // a vertex program's header, instructions
    uint8_t key[32];
    memset(control, 0x22, sizeof control), memcpy(control + 0x44, &(uint32_t){sizeof code}, 4);
    words(0, sizeof code, ADD);
    nvn2_program_key(control, code, key);                              // compute, to its size
    memset(code + 0x200, 0, 16), nvn2_program_key(control, code, key);   // to the first zero word
    words(0, 16, HEADER), memset(code + 0x40, 0, 16);
    nvn2_program_key(control, code, key);                              // graphics: a zero word of the header is no end
    words(0x100, 0x110, HEADER), nvn2_program_key(control, code, key);   // a header after an instruction is none either
    words(0xf0, 0x100, NOP), nvn2_program_key(control, code, key);       // after padding it is the next program's
    memcpy(control + 0x44, &(uint32_t){0xc8}, 4), nvn2_program_key(control, code, key);   // a size in mid word
    return 0;
}
"""


def test_a_key_covers_the_code_as_the_extractor_cuts_it(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define NVN2_CONTROL", "int nvn2_program_stage(")
    cut += srccut.between(SOURCE, "static uint32_t program_length(", "// ---------- Mesh and task draws")
    exe = srccut.build(tmp_path, KEY_HARNESS, {"key.inc": cut}, "key", flags=("-std=gnu11", "-Wall", "-Werror"))
    assert srccut.run(exe).stdout == " 400 200 200 200 100 c8"
