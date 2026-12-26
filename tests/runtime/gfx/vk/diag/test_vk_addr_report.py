"""MKW_ADDR_REPORT (runtime/gfx/vk/diag/vk_addr_report.c), its ring and search cut from the source: a device fault's
address names the objects whose range meets its page, the newest first, says when one was unbound before the fault,
and says so when no object was there. Events older than the ring are gone.

Why: the address of a lost device's report said nothing of what was there (#1215, "write invalid at 0xeb07db000").

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_addr_report.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/diag/vk_addr_report.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { VK_OBJECT_TYPE_DEVICE_MEMORY = 8, VK_OBJECT_TYPE_BUFFER = 9, VK_OBJECT_TYPE_IMAGE = 10,
       VK_DEVICE_ADDRESS_BINDING_INTERNAL_OBJECT_BIT_EXT = 1 };
#define rt_log(...) (printf(__VA_ARGS__), printf("\n"))
#define AB_N 8u
#define AB_MASK 0xffffffffffffull
typedef struct { uint64_t seq, base, size, handle, issued, done; int32_t type; uint32_t flags, unbind; } AbEvent;
static AbEvent *ab_ring;
static uint64_t ab_head;
#include "record.inc"
#include "name.inc"
#include "fault.inc"

int main(void) {
    vk_addr_report_fault(0x1000, 0x1000);   // off: nothing
    ab_ring = calloc(AB_N, sizeof *ab_ring);
    ab_record(0x10000, 0x4000, 0xa, VK_OBJECT_TYPE_BUFFER, 0, 0, 5, 3);
    ab_record(0x20000, 0x1000, 0xb, VK_OBJECT_TYPE_IMAGE, 1, 0, 5, 3);
    ab_record(0x10000, 0x4000, 0xa, VK_OBJECT_TYPE_BUFFER, 0, 1, 7, 6);
    vk_addr_report_fault(0x13f80, 0x1000);
    vk_addr_report_fault(0x20000, 0x1000);
    vk_addr_report_fault(0x14000, 0x1000);
    ab_record(0xffff800100001000, 0x1000, 0xd, VK_OBJECT_TYPE_DEVICE_MEMORY, 0, 0, 7, 6);
    vk_addr_report_fault(0x800100001000, 0x1000);
    for (int i = 0; i < 8; i++) ab_record(0x90000, 0x1000, 0xc, VK_OBJECT_TYPE_IMAGE, 0, 0, 8, 7);
    vk_addr_report_fault(0x10000, 1);
    return 0;
}
"""


def test_the_address_names_its_objects(tmp_path: Path) -> None:
    cuts = {
        "record.inc": "static void ab_record(",
        "name.inc": "static const char *ab_type_name(",
        "fault.inc": "void vk_addr_report_fault(",
    }
    exe = srccut.build(tmp_path, HARNESS, {k: srccut.function(SOURCE, v) for k, v in cuts.items()})
    assert srccut.run(exe).stdout.splitlines() == [
        "vk: fault address 0x13f80: buffer 0xa [0x10000, +0x4000] unbound 1 address events before the report, "
        "with fence 7 issued and 6 done",
        "vk: fault address 0x13f80: buffer 0xa [0x10000, +0x4000] bound 3 address events before the report, "
        "with fence 5 issued and 3 done",
        "vk: fault address 0x20000: the driver's own image 0xb [0x20000, +0x1000] bound 2 address events before the "
        "report, with fence 5 issued and 3 done",
        "vk: fault address 0x14000: no object bound or unbound there in the last 3 address events",
        "vk: fault address 0x800100001000: memory 0xd [0x800100001000, +0x1000] bound 1 address events before the "
        "report, with fence 7 issued and 6 done",
        "vk: fault address 0x10000: no object bound or unbound there in the last 8 address events",
    ]
