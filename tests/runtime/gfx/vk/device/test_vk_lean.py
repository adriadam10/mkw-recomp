"""MKW_BARRIER_LEAN: which of the replay's barriers may leave the GPU's L2 cache alone (runtime/gfx/vk/device/vk_lean.h,
whole, on random recordings, and the source that feeds it):

- L2 is kept only between draws and dispatches: never by the first barrier of a command buffer nor by the last, never
  after a copy, a fill, an image clear or a change of layout; a copy left unnoted makes the check fail
- every command that writes other than through shaders or render backends notes it, and a new one must be sorted here
- a submission, a chunk, and what hands the command buffer to others end with a whole barrier

Why: L2 kept where it must not be gives stale textures or buffers, on one driver, now and then. What the driver does with
such a barrier is not tested here. From Pit Stop's test of the same (https://github.com/exploitizm/mkw-pit-stop 759f379d, MIT).

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_lean.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
GFX = ROOT / "runtime/gfx/vk"
SOURCE = GFX / "device/vk_lean.h"
WRITES = [
    "BlitImage", "ClearColorImage", "ClearDepthStencilImage", "CopyBuffer", "CopyBufferToImage", "CopyImage",
    "CopyImageToBuffer", "FillBuffer", "ResolveImage", "PipelineBarrier2",
]  # fmt: skip
SHADERS = r"(Draw\w*|Dispatch\w*|Begin\w+|End\w+|Bind\w+|Push\w+|Set\w+|ClearAttachments|ExecuteCommands)"
CPU_ONLY = r"(WriteTimestamp2?|ResetQueryPool)"  # query memory, read by the CPU

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct VkCommandBuffer_T *VkCommandBuffer;
typedef uint64_t VkAccessFlags2;
#define VK_NULL_HANDLE 0
#define VK_ACCESS_2_NONE 0ull
#define VK_ACCESS_2_MEMORY_WRITE_BIT 0x10000ull
#include <stdlib.h>
#include <string.h>

#include "lean.inc"

#define FAIL(...) return printf("seed %u step %d: ", seed, i), printf(__VA_ARGS__), puts(""), 1

int main(int argc, char **argv) {
    int bad = argc > 1 && !strcmp(argv[1], "bad");
    VkCommandBuffer ex = (VkCommandBuffer)(uintptr_t)16, up = (VkCommandBuffer)(uintptr_t)32;
    long kept = 0, whole_n = 0, ends = 0, owed = 0;
    for (unsigned seed = 1; seed <= 4000; seed++) {
        srand(seed);
        VkLean l;
        memset(&l, 0xff, sizeof l);   // what an earlier command buffer with the same handle left
        vk_lean_reset(&l);
        int first = 1, wrote = 0, last_lean = 0, after = 1, dropped = 0;   // after: something recorded since the barrier
        for (int i = 0; i < 200; i++) {
            int what = rand() % 100, end = what >= 97;
            if (what < 45) { after = 1; continue; }                      // draws, dispatches
            if (what < 55) {                                             // a copy, a clear, a fill, a layout change
                wrote = after = 1;
                if (bad && !dropped && !first) dropped = 1;
                else vk_lean_mark(&l, ex);
                continue;
            }
            if (what < 62) { vk_lean_mark(&l, up); continue; }           // an upload batch's copy
            int layout = what < 66;
            if (!after && !layout && !(end && vk_lean_owes(&l, ex))) {   // left out: nothing to order
                if (end && last_lean) FAIL("a recording ends behind a barrier that kept L2");
                if (!end) continue;
            } else {
                owed += !after && end;
                int lean = vk_lean_may(&l, ex, end || layout);
                if (lean && (first || wrote || end || layout))
                    FAIL("L2 kept: first %d wrote %d end %d layout %d", first, wrote, end, layout);
                if (!lean && !(first || wrote || end || layout)) FAIL("L2 emptied for nothing");
                if (vk_lean_src(lean) != (lean ? 0 : VK_ACCESS_2_MEMORY_WRITE_BIT)) FAIL("source access");
                vk_lean_done(&l, ex, lean);
                kept += lean, whole_n += !lean, last_lean = lean, first = wrote = after = 0;
            }
            if (end) {   // the next command buffer has the same handle
                ends++, vk_lean_reset(&l), first = after = 1, wrote = last_lean = 0;
                if (vk_lean_owes(&l, ex)) FAIL("a new recording owes a barrier");
            }
        }
    }
    if (!kept || !whole_n || !ends || !owed) return puts("a case never came up"), 1;
    printf("ok: %ld kept L2, %ld whole, %ld ends, %ld of them right after a lean barrier\n", kept, whole_n, ends, owed);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "typedef struct {", "extern _Thread_local")
    flags = ("-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("lean"), HARNESS, {"lean.inc": cut}, flags=flags)


def test_l2_is_kept_only_between_draws_and_dispatches(exe: Path) -> None:
    r = srccut.run(exe)
    assert not r.returncode and r.stdout.startswith("ok"), r.stdout


def test_a_copy_left_unnoted_is_caught(exe: Path) -> None:
    r = srccut.run(exe, "bad")
    assert r.returncode == 1 and "L2 kept" in r.stdout, r.stdout


def _wrapper(text: str, name: str) -> str:
    """The wrapper's source: its own function, or the macro that makes it."""
    if m := re.search(rf"^void rc_vkCmd{name}\(.*?^}}", text, re.S | re.M):
        return m[0]
    m = re.search(rf"^(\w+)\({name},", text, re.M)
    assert m, f"no wrapper of vkCmd{name}"
    return re.search(rf"^#define {m[1]}\(.*?[^\\]\n", text, re.S | re.M)[0]


def test_every_write_past_the_shaders_is_noted() -> None:
    rec = "".join((GFX / "device" / f).read_text(encoding="utf-8") for f in ("vk_rec.c", "vk_rec_cmds.c"))
    for name in WRITES:
        assert "vk_lean_mark(&vk_lean, cb)" in _wrapper(rec, name), f"vkCmd{name} is not noted for the next barrier"
    listed = set(re.findall(r"^    X\((\w+),", (GFX / "device/vk_rec.h").read_text(encoding="utf-8"), re.M))
    rest = {n for n in listed if n not in WRITES and not re.fullmatch(SHADERS, n) and not re.fullmatch(CPU_ONLY, n)}
    assert not rest, f"new commands: do they write past the shaders? {rest}"
    used: set[str] = set()
    for p in [*GFX.rglob("*.c"), *GFX.rglob("*.cpp"), *GFX.rglob("*.h")]:
        code = re.sub(r"//[^\n]*", "", p.read_text(encoding="utf-8"))
        used |= set(re.findall(r"\bvkCmd([A-Z]\w+)\(", code))
    unknown = {n for n in used - listed if not re.fullmatch(SHADERS, n)}
    assert not unknown, f"commands with no wrapper in vk_rec.h: {unknown}"


def test_recordings_end_whole() -> None:
    exec_c = (GFX / "exec/vk_exec.c").read_text(encoding="utf-8")
    assert exec_c.count("if (ex->recorded) vk_exec_barrier_whole(ex);") == 2  # a submission, a chunk
    assert "if (ex->recorded) vk_exec_barrier(ex);" not in exec_c
    assert "vk_exec_barrier_whole(ex);" in srccut.function(
        GFX / "exec/vk_exec.c", "VkCommandBuffer vk_exec_inline_begin("
    )
    assert "vk_exec_barrier_whole(P.ex);" in srccut.function(
        GFX / "exec/vk_exec_par.c", "static void send_ready(int wait) {"
    )
