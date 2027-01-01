"""Windows' power mode in the log and for the menu (runtime/core/boot/power_hold.c, runtime/platform/win32_sys.c), cut
from the real sources and built on any host against a made-up powrprof.dll:

- the mode is logged as Windows tells it, while the game registers and at each change, and battery saver and best power
  efficiency, which keep the processor at a low clock (#1541: 2.3-3.2 GHz instead of 4.6), say where to change it and
  raise the flag the menu's note reads; a change to another mode lowers it;
- a Windows 10 that only knows the first version of the modes is asked for that one; one without the call says so.

Usage: uv run pytest tests/runtime/core/boot/test_power_hold_mode.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/power_hold.c"
PLATFORM = ROOT / "runtime/platform/win32_sys.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#define WINAPI
typedef void *HMODULE;
typedef long HRESULT;
typedef unsigned long ULONG;
enum { LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x800 };

static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt), vprintf(fmt, ap), va_end(ap);
    puts("");
}

static int versions;              // the newest version of the modes this Windows knows, 0 without the call
static int first;                 // the mode it tells while the game registers
static void (*told)(int, void *);
static HRESULT reg(ULONG version, void (*cb)(int, void *), void *ctx, void **handle) {
    if ((int)version > versions) return (HRESULT)-1;
    printf("version %lu\n", version);
    *handle = &told, told = cb;
    cb(first, ctx);
    return 0;
}
static HMODULE LoadLibraryExW(const wchar_t *name, void *file, int flags) { return (void)name, (void)file, (void)flags, &versions; }
static void *GetProcAddress(HMODULE lib, const char *name) { return (void)lib, (void)name, versions ? (void *)reg : NULL; }

#include "watch.inc"
#include "mode.inc"

int main(int argc, char **argv) {
    versions = atoi(argv[1]), first = atoi(argv[2]);
    if (!plat_power_mode_watch(power_mode)) return puts("not told"), 0;
    printf("low %d\n", power_mode_low());
    for (int i = 3; i < argc; i++) told(atoi(argv[i]), NULL), printf("low %d\n", power_mode_low());
    return 0;
}
"""

HINT = " (it keeps the processor at a low clock: Windows Settings > System > Power)"


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (("2", "1", "5"), ["version 2", f"power: Windows power mode: best power efficiency{HINT}", "low 1",
                           "power: Windows power mode: game mode", "low 0"]),
        (("1", "2", "0"), ["version 1", "power: Windows power mode: balanced", "low 0",
                           f"power: Windows power mode: battery saver{HINT}", "low 1"]),
        (("2", "9"), ["version 2", "power: Windows power mode: unknown", "low 0"]),
        (("0", "0"), ["not told"]),
    ],
)  # fmt: skip
def test_the_log_and_the_menu_know_windows_power_mode(tmp_path: Path, args: tuple[str, ...], want: list[str]) -> None:
    cuts = {
        "watch.inc": srccut.between(PLATFORM, "static const char *const power_modes[]", "int plat_power_mode_watch(")
        + srccut.function(PLATFORM, "int plat_power_mode_watch("),
        "mode.inc": srccut.between(SOURCE, "static int mode_low;", "#endif\n\nvoid power_hold_start"),
    }
    exe = srccut.build(tmp_path, HARNESS, cuts)
    assert srccut.run(exe, *args).stdout.splitlines() == want
