"""Only what the CPU wrote of a page is restored in a late replay (runtime/gfx/cap/cap_words.c), the real source:

- the synchronised replay notes the words of a restore that differ from memory; the late one writes those alone, and
  leaves a result the GPU has still to compute as it is (02/01/2027: bushes of one culling run drawn with the counts of
  another in half the late replays of a race, which the game does not draw).
- a word the GPU's work may write in any frame, before or after the restore, and changed since the restore before is the
  GPU's whatever it differs in (an order that is another every run). One it left alone is the CPU's: a leaf the CPU
  starts and the GPU moves was missing in the late replay. A page's first restore cannot tell: the GPU's.
- a page with none keeps its bytes and its marks, and is only committed when the process does not have it.
- part of a page (an object the capture wrote by itself) is restored as it is.
- a words file of another capture is refused.

Usage: uv run pytest tests/runtime/gfx/cap/test_cap_words.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/gfx/cap/cap_words.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_fatal(...) (printf("fatal: " __VA_ARGS__), putchar('\n'), exit(0))
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
enum { PLAT_MEM_RESERVED = -1, PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
static _Alignas(4096) uint8_t mem[3 * 4096], data[3 * 4096];
static int missing = -1;
static uint64_t base(void) { return (uint64_t)(uintptr_t)mem; }
static void mem_untrap(uint64_t a, uint64_t n) { (void)a, (void)n; }
static int plat_mem_state(uint64_t a, uint64_t lim, uint64_t *end) {
    return *end = lim, (int)((a - base()) / 4096) == missing ? PLAT_MEM_RESERVED : PLAT_PROT_RW;
}
static void cap_mem_commit(uint64_t a, uint64_t n) { printf("commit %d+%d\n", (int)((a - base()) / 4096), (int)(n / 4096)); }
static void mem_mark(uint64_t a, uint64_t n) { printf("mark %d+%d\n", (int)((a - base()) / 4096), (int)(n / 4096)); }
static void cap_mem_restore(const void *d, uint64_t a, uint64_t n) { memcpy((void *)(uintptr_t)a, d, n); }
static void cap_mem_zero(uint64_t a, uint64_t n) { memset((void *)(uintptr_t)a, 0, n); }
static void (*vk_mem_gpu_pending_hook)(uint64_t addr, uint64_t size);
static void gpu_may(int page, int word, int n) { vk_mem_gpu_pending_hook(base() + (uint64_t)(page * 4096 + word * 4), (uint64_t)n * 4); }
typedef struct { uint32_t type, pad; uint64_t size; } CapHdr;
typedef int CapIn;
enum { CAP_MEM = 2, CAP_ZERO, CAP_SUBMIT = 11 };
static CapIn in;
static CapIn *cap_in_open(const char *path) { return (void)path, in = 0, &in; }
static int cap_in_next(CapIn *i, CapHdr *h) {   // a record of the state, a submission, and the pages restored after it
    static const uint32_t type[] = {CAP_ZERO, CAP_SUBMIT, CAP_MEM, CAP_ZERO};
    return *i < 4 ? h->type = type[(*i)++], 1 : 0;
}
static void cap_in_read(CapIn *i, void *p, size_t n) {
    uint64_t a[2] = {base(), *i == 4 ? 4096 : sizeof mem};
    memcpy(p, a, n);
}
static void cap_in_close(CapIn *i) { (void)i; }
#include "words.inc"
static uint32_t at(const uint8_t *p, int page, int word) {
    uint32_t v;
    return memcpy(&v, p + page * 4096 + word * 4, 4), v;
}
static void put(uint8_t *p, int page, int word, uint32_t v) { memcpy(p + page * 4096 + word * 4, &v, 4); }
int main(int argc, char **argv) {
    // The capture's pages: page 0 holds the GPU's 5 (word 1) and the CPU's 7 (word 40); page 1 only the GPU's 6.
    put(data, 0, 1, 5), put(data, 0, 40, 7), put(data, 1, 9, 6);
    put(data, 1, 30, 8), put(data, 1, 31, 2);   // the GPU's here: 9 and 4
    put(mem, 1, 31, 2);
    cap_words_open(argv[1], "capture", 1);
    put(mem, 0, 1, 5), put(mem, 1, 9, 6), put(mem, 1, 30, 9), put(mem, 1, 31, 4);   // the GPU's work, done
    cap_words_restore(data, base(), sizeof data);
    gpu_may(1, 30, 2);
    if (argc > 3) put(mem, 0, 40, 3);        // the GPU's work changes the 7 before the next restore
    cap_words_restore(NULL, base(), 4096);   // zeros: 5 and 7 go
    gpu_may(0, 41, 1000);                    // all but the 7's word
    gpu_may(0, 40, argc > 2);                // that one too: so was the 7 above, known at the end
    cap_words_close();
    printf("sync: %u %u %u\n", at(mem, 0, 1), at(mem, 0, 40), at(mem, 1, 9));
    memset(mem, 0, sizeof mem);
    put(mem, 0, 1, 4), put(mem, 1, 9, 3), put(mem, 1, 30, 1), put(mem, 1, 31, 4);   // late: still those of the frame before
    missing = 2;
    cap_words_open(argv[1], "capture", 0);
    cap_words_restore(data, base(), sizeof data);
    cap_words_restore(data + 4096 + 30 * 4, base() + 2 * 4096 + 8, 8);   // part of a page: as it is, no word of the file
    printf("part: %u %u\n", at(mem, 2, 2), at(mem, 2, 3));
    printf("late: %u %u %u %u %u\n", at(mem, 0, 1), at(mem, 0, 40), at(mem, 1, 9), at(mem, 1, 30), at(mem, 1, 31));
    if (argc > 2) {
        put(mem, 0, 1, 5), put(mem, 0, 40, 7);
        cap_words_restore(NULL, base(), 4096);
        printf("second: %u %u\n", at(mem, 0, 1), at(mem, 0, 40));
    }
    cap_words_restore(NULL, base() + 4096, 4096);   // not what the file has next
    return 0;
}
"""


@pytest.mark.parametrize(
    ("more", "late"),
    [
        ((), ["late: 4 7 3 1 4"]),
        (("may",), ["late: 4 0 3 1 4", "commit 0+1", "mark 0+1", "second: 0 0"]),
        (("may", "does"), ["late: 4 0 3 1 4", "commit 0+1", "mark 0+1", "second: 0 7"]),
    ],
)
def test_a_late_replay_writes_the_cpus_words_alone(tmp_path: Path, more: tuple[str, ...], late: list[str]) -> None:
    source = SOURCE.read_text(encoding="utf-8")
    body = "\n".join(line for line in source.splitlines() if not line.startswith("#include"))
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"words.inc": body}), str(tmp_path / "cpu.words"), *more)
    lines = out.stdout.splitlines()
    assert "sync: 0 0 6" in lines, out.stdout + out.stderr
    after = lines[lines.index("sync: 0 0 6") + 1 :]
    assert after[-3 - len(late) : -1] == ["commit 2+1", "part: 8 2", *late], out.stdout
    assert (after[:2] == ["commit 0+1", "mark 0+1"]) == (not more), out.stdout
    assert ("in a range the GPU may write: 0x" in out.stdout) == (more == ("may",)), out.stdout
    assert "fatal: cap: MKW_CAP_WORDS is not of this capture" in lines[-1], out.stdout
