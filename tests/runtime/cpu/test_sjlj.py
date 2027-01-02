"""A guest longjmp back into its setjmp caller (runtime/cpu/sjlj.c rt_sj_owner, rt_sj_resume), built whole with
model owners: a lifted longjmp's BR x30 lands mid-function, and dispatch hands that address to rt_sj_resume, which
jumps back to the owner's host frame so its body continues at c->pc (5dbc49d7, discussion 193: 1.8.0 in Thai
longjmped out of its text code).

- an address inside a live owner resumes that owner's body, with the thread's host depth put back and the owners
  above it dropped; its start and anything outside every owner return to the caller.
- after the owner returns, the owner below it is current again.

The host jump is setjmp/longjmp here; Windows' own (platform/plat_jmp.h, 27f67c0d) runs in the game.

Usage: uv run pytest tests/runtime/cpu/test_sjlj.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/cpu/sjlj.c"

HARNESS = r"""
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef jmp_buf PlatJmp;
#define plat_setjmp(b) setjmp(b)
#define plat_longjmp(b, v) longjmp(b, v)
struct SjSlot;
typedef struct { struct SjSlot *sj; void *thread; uint64_t pc; } Cpu;
typedef void (*GuestFn)(Cpu *);
static int host_depth;
static int *kern_host_depth(void *t) { (void)t; return &host_depth; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static const char *rt_guest_name(uint64_t pc, char *buf, size_t n) { snprintf(buf, n, "%#llx", (unsigned long long)pc); return buf; }

#include "sjlj.inc"

// The owner's body: runs from its entry; a longjmp to 0x1050 comes back here with c->pc there.
static volatile int entries, resumed_at, returned_from_resume, inner_left;
static uint64_t target;
static Cpu cpu;

static void inner(Cpu *c) {   // a nested owner [0x2000, 0x2100) whose work longjmps to the outer one
    host_depth = 9;
    c->pc = target;
    rt_sj_resume(c);   // no function at that address: the dispatch's slow path
    returned_from_resume++;
    inner_left = 1;
}

static void body(Cpu *c) {
    entries++;
    if (c->pc == target && entries > 1) {   // resumed: continue at the longjmp's address
        resumed_at = (int)c->pc;
        return;
    }
    rt_sj_owner(c, inner, 0x2000, 0x2100);
}

int main(int argc, char **argv) {
    sscanf(argv[1], "%llx", (unsigned long long *)&target);
    cpu.thread = &cpu, host_depth = 3, cpu.pc = 0x1000;
    rt_sj_owner(&cpu, body, 0x1000, 0x1100);
    printf("%d %#x %d %d %d %d\n", entries, resumed_at, returned_from_resume, inner_left, host_depth, cpu.sj == NULL);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "platform/plat_jmp.h"', 1)[1]
    return srccut.build(
        tmp_path_factory.mktemp("sjlj"), HARNESS, {"sjlj.inc": body}, flags=("-std=gnu11", "-Wall", "-Werror")
    )


def out(exe: Path, target: str) -> list[str]:
    return srccut.output(exe, target).split()


def test_a_longjmp_into_a_live_owner_resumes_its_body(exe: Path) -> None:
    # entered twice, continued at 0x1050, the inner owner never went on, depth back to the owner's 3, none left
    assert out(exe, "1050") == ["2", "0x1050", "0", "0", "3", "1"]


@pytest.mark.parametrize("target", ["1000", "3000"])
def test_an_owners_start_or_an_outside_address_returns(exe: Path, target: str) -> None:
    assert out(exe, target) == ["1", "0", "1", "1", "9", "1"]
