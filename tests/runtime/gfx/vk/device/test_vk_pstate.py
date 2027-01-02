"""The GPU's power caps in the log (runtime/gfx/vk/device/vk_pstate.c power_check), cut from the source over a model
hwmon folder: on the Steam Deck Steam's TDP limit lowers them, and at 8 W instead of 15 W races ran at 0.34-0.82x with
nothing in the log saying why (8098bba2, #753).

- each cap against its default, and the note when one is below it.
- logged at the first read and when a cap changes, not on every read.
- no caps (another GPU's hwmon): nothing.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_pstate.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_pstate.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

__attribute__((format(printf, 1, 2))) static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
}

#include "caps.inc"

// argv[1]: the hwmon folder; then "+" reads again, "w NAME VALUE" writes a file between reads
int main(int argc, char **argv) {
    snprintf(P.dir, sizeof P.dir, "%s", argv[1]);
    power_check();
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "+")) {
            power_check();
            continue;
        }
        char path[400];
        snprintf(path, sizeof path, "%s/%s", argv[1], argv[i + 1]);
        FILE *f = fopen(path, "w");
        fprintf(f, "%s\n", argv[i + 2]);
        fclose(f);
        i += 2;
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"caps.inc": srccut.between(SOURCE, "static struct {\n    char dir[300];", "static void power_init(")}
    return srccut.build(tmp_path_factory.mktemp("pstate"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def hwmon(tmp_path: Path, **files: int) -> Path:
    for name, value in files.items():
        (tmp_path / name).write_text(f"{value}\n")
    return tmp_path


def log(exe: Path, *args: str) -> list[str]:
    return srccut.output(exe, *args).splitlines()


DECK = {"power1_cap_default": 15000000, "power2_cap_default": 15000000}


def test_a_lowered_cap_is_named_with_its_default(exe: Path, tmp_path: Path) -> None:
    d = hwmon(tmp_path, power1_cap=8000000, power2_cap=15000000, **DECK)
    assert log(exe, str(d)) == [
        "vk: GPU power caps: power1 8.0 W (default 15.0 W), power2 15.0 W (default 15.0 W): below the default, "
        "the GPU and the CPU run slower (a TDP limit such as Steam's)"
    ]  # #753


def test_logged_again_only_when_a_cap_changes(exe: Path, tmp_path: Path) -> None:
    d = hwmon(tmp_path, power1_cap=15000000, power2_cap=15000000, **DECK)
    lines = log(exe, str(d), "+", "+", "w", "power1_cap", "8000000", "+", "+")
    assert len(lines) == 2 and "below the default" not in lines[0] and "power1 8.0 W" in lines[1]


def test_no_caps_no_line_and_a_cap_without_default(exe: Path, tmp_path: Path) -> None:
    assert log(exe, str(tmp_path)) == []
    d = hwmon(tmp_path, power1_cap=25000000)
    assert log(exe, str(d)) == ["vk: GPU power caps: power1 25.0 W"]
