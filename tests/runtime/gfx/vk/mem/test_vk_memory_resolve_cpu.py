"""Which resolves count as a read of the GPU's for the shadow copies (runtime/gfx/vk/mem/vk_memory.c vk_mem_resolve_cpu,
MKW_RACE_GPU_ONLY), cut from the real source: with MKW_FENCE_CUT the frame's last timestamp report, which the CPU writes,
was noted as read after the cut, and the next frame's copy waited for the upscaler's GPU work once a frame.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_memory_resolve_cpu.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

GFX = Path(__file__).resolve().parents[5] / "runtime/gfx/vk"
MEMORY, XFER = GFX / "mem/vk_memory.c", GFX / "exec/vk_exec_xfer.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { int cls; } VkMemSpan;
typedef struct { uint8_t *smap; } PoolRec;
static int knob, notes, race_on = 2, vk_exec_tail = 1;
static PoolRec pool = {(uint8_t *)1};
static void vk_sync_cut_cancel(void) { vk_exec_tail = 0; }
static void race_note(const PoolRec *r, uint64_t a, uint64_t b) { (void)r, (void)a, (void)b; notes++; }
#define rt_knob(name, def) knob
#define RT_KNOB_ON(k) (k)
#include "cpu_side.inc"
static int vk_mem_resolve(uint64_t a, uint64_t n, VkMemSpan *o) {   // the note as both lookups of vk_mem_resolve make it
    resolve_read(&pool, a, a + n);
    o->cls = 1;
    return a != 0;
}
#include "resolve_cpu.inc"
int main(int argc, char **argv) {
    knob = atoi(argv[1]);
    VkMemSpan s;
    if (argc > 2) {
        if (atoi(argv[2]) == 0) pool.smap = NULL;
        else race_on = atoi(argv[2]);
        vk_mem_resolve_cpu(0x1000, 16, &s);
        printf("cpu %d ", vk_exec_tail);
        vk_mem_resolve(0x1000, 16, &s);
        printf("gpu %d notes %d\n", vk_exec_tail, notes);
        return 0;
    }
    int ok = vk_mem_resolve_cpu(0x1000, 16, &s), bad = vk_mem_resolve_cpu(0, 16, &s);
    int cpu = notes;
    vk_mem_resolve(0x1000, 16, &s);   // the next resolve is the GPU's again
    printf("backed %d %d noted %d then %d\n", ok, bad, cpu, notes);
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "cpu_side.inc": srccut.between(MEMORY, "static _Thread_local int cpu_side;", "int vk_mem_resolve_cpu("),
        "resolve_cpu.inc": srccut.function(MEMORY, "int vk_mem_resolve_cpu("),
    }
    return srccut.build(tmp_path_factory.mktemp("resolve_cpu"), HARNESS, cuts)


def test_the_cpus_own_lookup_is_no_read_of_the_gpus(exe: Path) -> None:
    assert srccut.run(exe, "1").stdout.strip() == "backed 1 0 noted 0 then 1"
    assert srccut.run(exe, "0").stdout.strip() == "backed 1 0 noted 2 then 3"  # as before


def test_both_notes_ask_whose_lookup_it_is() -> None:
    assert "resolve_read(h->pool," in srccut.function(MEMORY, "int vk_mem_resolve(")
    assert "resolve_read(r," in srccut.function(MEMORY, "static int resolve_locked(uint64_t addr, uint64_t size, VkMemSpan *out) {")


@pytest.mark.parametrize(
    ("mode", "result"),
    [("0", "gpu 0 notes 0"), ("-1", "gpu 0 notes 0"), ("1", "gpu 0 notes 1"), ("2", "gpu 1 notes 1")],
)
def test_only_a_guarded_shadow_can_keep_a_gpu_read_after_the_cut(exe: Path, mode: str, result: str) -> None:
    assert srccut.run(exe, "1", mode).stdout.strip() == "cpu 1 " + result


def test_a_counter_report_is_the_cpus() -> None:
    body = srccut.function(XFER, "static void report_counter(")
    assert "vk_mem_resolve_cpu(" in body and "vk_mem_resolve(" not in body and "vkCmd" not in body
