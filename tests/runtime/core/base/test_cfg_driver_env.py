"""cfg_driver_env (runtime/core/base/cfg.c) takes SteamOS' RADV_FORCE_VRS_CONFIG_FILE out of the environment: with it RADV
keys every pipeline apart, and Gaming Mode compiled again all the setup had built from the desktop. Kept when its file
does not exist (RADV then ignores it) and with MKW_HALF_RATE_SHADING=1. Both starts of main.c call it before Vulkan.
Usage: uv run pytest tests/runtime/core/base/test_cfg_driver_env.py
"""

import os
import subprocess
from pathlib import Path

import pytest
import srccut

SOURCE = srccut.ROOT / "runtime/core/base/cfg.c"
MAIN = srccut.ROOT / "runtime/core/boot/main.c"
NAME = "RADV_FORCE_VRS_CONFIG_FILE"
HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) (printf(__VA_ARGS__), printf("\n"))
static const char *cfg_get(const char *name) { return getenv(name); }
static int plat_file_exists(const char *path) { FILE *f = fopen(path, "r"); return f ? (fclose(f), 1) : 0; }
#include "env.inc"
int main(void) {
    cfg_driver_env();
    const char *left = getenv("RADV_FORCE_VRS_CONFIG_FILE");
    printf("left %s\n", left ? left : "(none)");
    return 0;
}
"""

pytestmark = pytest.mark.skipif(os.name == "nt", reason="RADV is Linux's: the function is empty on Windows")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "void cfg_driver_env(void) {")
    return srccut.build(tmp_path_factory.mktemp("env"), HARNESS, {"env.inc": cut}, "env")


def left(exe: Path, **env: str) -> list[str]:
    clean = {k: v for k, v in os.environ.items() if k not in (NAME, "MKW_HALF_RATE_SHADING")}
    r = subprocess.run([str(exe)], capture_output=True, text=True, check=True, timeout=10, env=clean | env)
    return r.stdout.splitlines()


def test_steamos_file_goes(exe: Path, tmp_path: Path) -> None:
    vrs = tmp_path / "radv_vrs.abc"
    vrs.write_text("1x1\n")
    out = left(exe, **{NAME: str(vrs)})
    assert out[-1] == "left (none)"
    assert "MKW_HALF_RATE_SHADING=1" in out[0]


def test_kept_when_asked_or_without_its_file(exe: Path, tmp_path: Path) -> None:
    vrs = tmp_path / "radv_vrs.abc"
    vrs.write_text("2x2\n")
    assert left(exe, **{NAME: str(vrs), "MKW_HALF_RATE_SHADING": "1"})[-1] == f"left {vrs}"
    assert left(exe, **{NAME: str(tmp_path / "gone")}) == [f"left {tmp_path / 'gone'}"]
    assert left(exe) == ["left (none)"]


def test_both_starts_call_it_before_vulkan() -> None:
    launcher = srccut.function(MAIN, "static int run_launcher(int argc, char **argv) {")
    assert launcher.index("cfg_init();") < launcher.index("cfg_driver_env();") < launcher.index("launcher_run()")
    game = srccut.function(MAIN, "int main(int argc, char **argv) {")
    assert game.index("mem_init();") < game.index("cfg_driver_env();") < game.index("prof_start();")
