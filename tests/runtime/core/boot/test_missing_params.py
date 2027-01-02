"""A parameter file the game does not have fails at once (runtime/core/boot/missing_params.c, patch set missparam), cut
from the real source and run over a made-up RomFS.

- the first ask for one goes through the game's loader, and its error is the one every later ask gets, without it.
- a file that is there, plain, compressed or added by a mod, always loads, and so does any name that is not a
  parameter's; an ask without a place for the error goes to the loader too.
- a loader that finds one the RomFS lacks turns it off: every later ask reaches it.
- the patch tables of the three versions send that one call to host_param_load's slot of the patch page, and the bl they
  replace goes to the function of that version's row in version.c; with the game's copies here, it is the game's word,
  between the move of the error's address and the test of what came back.

Usage: uv run pytest tests/runtime/core/boot/test_missing_params.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/missing_params.c"
sys.path.insert(0, str(ROOT / "recomp"))
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
TABLES = {"1.0.0": "patches-mkw.txt", "1.8.0": "patches-mkw-180.txt", "1.9.0": "patches-mkw-190.txt"}

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct { uint64_t x[31]; } Cpu;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
#define plat_mutex_lock(m) ((void)(m))
#define plat_mutex_unlock(m) ((void)(m))
#define rt_log(...) ((void)0)
typedef struct { uint64_t param_load; } RtVersion;
static const RtVersion *rt_version(void) { static const RtVersion v = {0x1000}; return &v; }
static uint64_t rt_main_addr(uint64_t off) { return off; }
static const char *const files[] = {"Gyml/A/There.t.bgyml", "Gyml/A/Small.t.bgyml.zs", "Gyml/A/Smaller.t.bgyml.szs"};
static int romfs_has_file(const char *p) {
    for (int i = 0; i < 3; i++) if (!strcmp(files[i], p)) return 1;
    return 0;
}
static int calls, found;
static uint32_t gives = 2;
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) {
    (void)n;
    calls++;
    if (fn != 0x1000) return 99;
    if (found) return 0xabc;
    if (c->x[3]) *(uint32_t *)(uintptr_t)c->x[3] = gives;
    return 0;
}
#include "missing_params.inc"

static void ask(const char *path, int with_error) {
    struct { const char *p; int32_t n; } s = {path, 256};
    uint32_t err = 0xffffffff;
    Cpu c = {{0}};
    c.x[0] = 7, c.x[1] = (uint64_t)(uintptr_t)&s, c.x[3] = with_error ? (uint64_t)(uintptr_t)&err : 0;
    int was = calls;
    host_param_load(&c);
    printf("%d %llx %x\n", calls - was, (unsigned long long)c.x[0], err);
}

int main(int argc, char **argv) {
    found = argc > 1 && !strcmp(argv[1], "found");
    ask("Gyml/A/Gone.t.bgyml", 1);
    gives = 5;   // (a later error of the loader's would show)
    ask("Gyml/A/Gone.t.bgyml", 1);
    ask("Gyml/A/Gone2.t.bgyml", 1);
    ask("Gyml/A/Gone.t.bgyml", 0);
    ask("Gyml/A/There.t.bgyml", 1);
    ask("Gyml/A/Small.t.bgyml", 1);
    ask("Gyml/A/Smaller.t.bgyml", 1);
    ask("Model/Gone.bfres", 1);
    ask("Gyml/A/Gone.byml", 1);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("// Neither as it is named") :]
    return srccut.build(tmp_path_factory.mktemp("missparam"), HARNESS, {"missing_params.inc": cut})


def asks(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split("\n")[:-1]


def test_only_the_first_ask_for_a_file_that_is_not_there_reaches_the_loader(exe: Path) -> None:
    got = asks(exe)
    assert got[:3] == ["1 0 2", "0 0 2", "0 0 2"]
    assert got[3] == "1 0 ffffffff"


def test_what_is_there_and_other_names_load(exe: Path) -> None:
    assert asks(exe)[4:] == ["1 0 5"] * 5


def test_a_loader_that_finds_one_is_always_asked(exe: Path) -> None:
    assert asks(exe, "found") == ["1 abc ffffffff"] * 9


@pytest.mark.parametrize("version", TABLES)
def test_the_call_goes_to_the_patch_page(version: str) -> None:
    table = (ROOT / "recomp" / TABLES[version]).read_text(encoding="utf-8")
    assert "\nset missparam MKW_MISSING_PARAMS 1\n" in table
    ((at, orig, repl),) = srccut.patch_sites(table, "missparam")
    slot = re.search(r"#define PARAM_LOAD_HOST (0x[0-9a-f]+)", (ROOT / "runtime/core/boot/patches.c").read_text("utf-8"))
    assert slot and srccut.bl_target(at, repl) == srccut.patch_page(table) + int(slot[1], 16)
    rows = (ROOT / "runtime/core/boot/version.c").read_text(encoding="utf-8")
    row = rows[rows.index(f'.display = "{version}"') :]
    load = re.search(r"\.param_load = (0x[0-9a-f]+)", row)
    assert load and srccut.bl_target(at, orig) == int(load[1], 16)


@pytest.mark.parametrize("version", TABLES)
def test_the_site_is_the_load_waited_for(version: str) -> None:
    main = COPIES / version / "exefs/main"
    if not main.is_file():
        pytest.skip("no copy of this version here")
    from nso import Nso  # noqa: PLC0415 - only with a copy

    image = bytes(Nso(str(main)).image)
    table = (ROOT / "recomp" / TABLES[version]).read_text(encoding="utf-8")
    ((at, orig, _),) = srccut.patch_sites(table, "missparam")
    words = [int.from_bytes(image[at + 4 * i : at + 4 * i + 4], "little") for i in range(-10, 2)]
    assert words[10] == orig
    assert 0x910153E3 in words[:10]  # add x3, sp, #0x54: where the error goes
    assert words[11] >> 24 == 0xB4 and not words[11] & 31  # cbz x0: nothing loaded
