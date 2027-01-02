"""An early read's wait for the part of a submission that writes its page (MKW_EARLY_PART, runtime/core/memory/
memory_early_sub.c, cut from the source):

- a page published for the submission waits for its part, once the submissions before it are done;
- a submission whose ops were replayed in another's stream (two queues that wait for each other, nvn_qorder.c) finds what
  that stream published: by its own fence the race waited for the whole frame, 9.3 ms a frame;
- a page nobody published waits for the whole submission, by its caller;
- a page its submit made a candidate is one the replay can publish before any read of it: without that, each of a row of
  blocks taken in turns was new to its reader and waited for the whole frame.

Usage: uv run pytest tests/runtime/core/memory/test_memory_early_sub.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory_early_sub.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define RING 1024
typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
#define plat_mutex_lock(m) (void)(m)
#define plat_mutex_unlock(m) (void)(m)
#define plat_cond_broadcast(c) (void)(c)
static uint64_t now, gpu = 9;   // the GPU's; with nothing published it gets past the fence in time
#define plat_cond_wait_ns(c, m, ns) ((void)(c), now += (ns), gpu += now > 1000000 ? 90 : 0)
static uint64_t plat_now_ns(void) { return now; }
static int rt_ab(void) { return 0; }
static void rt_log(const char *f, ...) { (void)f; }
static const char *cfg_get(const char *n) { (void)n; return NULL; }
#define RT_KNOB_ON(m) (m)
static int mem_early_part_on(void) { return 1; }
#include "part.inc"
static uint64_t gpu_done(void) { return gpu; }
static int fence_wait(uint64_t v, uint64_t ns) { (void)ns; printf("until %d ", (int)v); return 1; }
static int part(uint64_t v, uint64_t ns) { (void)ns; printf("part %d ", (int)v); return 1; }
int main(int argc, char **argv) {   // the fence asked for, the one published for (0: none), the stream that carries it
    uint64_t f = strtoull(argv[1], NULL, 10), pub = strtoull(argv[2], NULL, 10), stream = strtoull(argv[3], NULL, 10);
    part_wait_fn = part;
    if (argc > 4) {   // made a candidate at its submit, behind PCAND others; then read
        for (int i = 0; i < PCAND; i++) mem_early_part_add(0x10000u + 0x1000u * (unsigned)i);
        mem_early_part_add(0x1000);
    } else cand[0].page = 0x1000;
    if (stream) mem_early_joined(f, stream);
    if (pub) mem_early_part_pub(0x1000, pub, 7);
    printf("-> %d", mem_early_part_wait(0x1000, f, gpu_done, fence_wait));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(SOURCE, "#define PCAND 32", "void mem_early_set_part(")
        + srccut.function(SOURCE, "static int cand_find(")
        + srccut.function(SOURCE, "static int cand_take(")
        + srccut.function(SOURCE, "int mem_early_part_add(")
        + srccut.function(SOURCE, "void mem_early_part_pub(")
        + srccut.function(SOURCE, "void mem_early_joined(")
        + srccut.function(SOURCE, "static uint64_t stream_of(")
        + srccut.function(SOURCE, "int mem_early_part_wait(")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("sub"), HARNESS, {"part.inc": cut}, flags=flags)


@pytest.mark.parametrize(
    ("asked", "published", "stream", "does"),
    [
        (10, 10, 0, "until 9 part 7 -> 1"),
        (11, 10, 10, "until 9 part 7 -> 1"),  # 11's ops ran in 10's stream
        (11, 10, 0, "-> 0"),  # 11 has its own ops: 10's part says nothing of them
        (10, 0, 0, "-> 0"),
    ],
)
def test_what_an_early_read_waits_for(exe: Path, asked: int, published: int, stream: int, does: str) -> None:
    assert srccut.output(exe, str(asked), str(published), str(stream)) == does


def test_a_page_its_submit_made_a_candidate_waits_for_its_part(exe: Path) -> None:
    assert srccut.output(exe, "10", "10", "0", "added") == "until 9 part 7 -> 1"
