"""The resolution overlay's pieces in runtime/sdk/fs/romfs_res.c, cut from the real source and run on a SARC and a
BYML built here:

- patch_dict: every integer field whose dotted name has For3D or Screen gets the scene or screen lines, in nested
  dictionaries too; the 2-player For3DForDiv gets all of its lines, not the docked 65 % (#868: 984x1108 per half at
  720, 2.37x the pixels), while For3DForDiv4 stays with For3D; LODDistanceRatio, a float, gets the detail distance.
- lines_3d: docked, For3D is the lines / 0.65; handheld renders all of For3D's lines (#195).
- sarc_find: a member's bytes by name, nothing for a missing one or a cut archive.
- temporal_permille: the temporal upscalers' share of the screen's lines, 0 when off, not usable or in handheld mode, where
  the game has no upscale to replace (#1319).
- share_lines: the 3D lines of that share; Quality is never above two thirds, or the game takes its next step up (#1414).
- detail_ratio: the detail distance goes into LODDistanceRatio only on a version whose distances are not set while the
  game runs (core/boot/lod_distance.c), or it would count twice.
- romfs_lines_asked: a VR headset's lines go before the setting's, "original" included.

Usage: uv run pytest tests/runtime/sdk/fs/test_romfs_res.py
"""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/romfs_res.c"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int ov_handheld(void) { return getenv("TEST_HANDHELD") != NULL; }
static const char *cfg_value(const char *k) {
    const char *v = getenv(k);
    return v ? v : !strcmp(k, "MKW_TEMPORAL") ? "off" : "quality";
}
static int vk_tmp_engine_usable(void) { return getenv("TEST_NO_ENGINE") == NULL; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
#define SCENE_SCALE 0.65
typedef struct { uint64_t lod_prepare_slot; } RtVersion;
static const RtVersion *rt_version(void) {
    static RtVersion v;
    v.lod_prepare_slot = getenv("TEST_LIVE_DISTANCE") ? 8 : 0;
    return &v;
}
static double cfg_double(const char *k) { return atof(cfg_value(k)); }
static int cfg_int_in(const char *k, int lo, int hi) { int v = atoi(cfg_value(k)); return v < lo || v > hi ? lo : v; }
static int vr_lines(void) { const char *v = getenv("TEST_VR_LINES"); return v ? atoi(v) : 0; }
#include "pieces.inc"

static uint8_t *slurp(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    static uint8_t buf[1 << 16];
    *n = fread(buf, 1, sizeof buf, f);
    fclose(f);
    return buf;
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "patch")) {   // FILE KEYS_OFF ROOT R3D DIV SCREEN LOD
        size_t n;
        uint8_t *b = slurp(argv[2], &n);
        int c = patch_dict(b, n, (uint32_t)atoi(argv[3]), (uint32_t)atoi(argv[4]), "", (uint32_t)atoi(argv[5]),
                           (uint32_t)atoi(argv[6]), (uint32_t)atoi(argv[7]), (float)atof(argv[8]), 0);
        FILE *f = fopen(argv[2], "wb");
        fwrite(b, 1, n, f);
        fclose(f);
        printf("%d\n", c);
    }
    if (!strcmp(argv[1], "lines")) printf("%u %u %u\n", lines_3d(720), lines_3d(1440), lines_3d(0));
    if (!strcmp(argv[1], "find")) {   // FILE NAME [CUT]
        size_t n, len = 0;
        uint8_t *s = slurp(argv[2], &n);
        if (argc > 4) n = (size_t)atoi(argv[4]);
        size_t at = sarc_find(s, n, argv[3], &len);
        printf("%zu %zu\n", at, len);
    }
    if (!strcmp(argv[1], "temporal")) printf("%d\n", temporal_permille());
    if (!strcmp(argv[1], "share")) printf("%u\n", share_lines(atoi(argv[2]), atoi(argv[3])));
    if (!strcmp(argv[1], "asked")) printf("%d\n", romfs_lines_asked());
    if (!strcmp(argv[1], "ratio")) printf("%g\n", (double)detail_ratio());
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pieces = srccut.between(SOURCE, "static int temporal_permille(", "static void hex(")
    pieces += srccut.function(SOURCE, "static float detail_ratio(") + srccut.function(SOURCE, "int romfs_lines_asked(")
    return srccut.build(tmp_path_factory.mktemp("romfs_res"), HARNESS, {"pieces.inc": pieces},
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


def run(exe: Path, *args: str, **env: str) -> str:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "TEST_"))}
    r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=30, env={**clean, **env})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


KEYS = ["For3D", "For3DForDiv", "For3DForDiv4", "Inner", "LODDistanceRatio", "Other", "ScreenHeight"]
INT, FLOAT, DICT = 0xD1, 0xD2, 0xC1


def byml(tmp: Path) -> tuple[Path, int, int, dict[str, int]]:
    """A key table, a root dictionary and one nested in it; returns the file, the offsets and each value's offset."""
    keys_off = 0x10
    strings, offs = b"", []
    head = 4 + 4 * len(KEYS)
    for k in KEYS:
        offs.append(head + len(strings))
        strings += k.encode() + b"\0"
    table = struct.pack("<I", 0xC2 | len(KEYS) << 8) + b"".join(struct.pack("<I", o) for o in offs) + strings
    table += b"\0" * (-len(table) % 4)
    root = keys_off + len(table)
    root_items = [("For3D", INT, 1440), ("For3DForDiv", INT, 0), ("For3DForDiv4", INT, 0),
                  ("LODDistanceRatio", FLOAT, struct.unpack("<I", struct.pack("<f", 2.0))[0]), ("Inner", DICT, 0),
                  ("Other", INT, 5)]  # fmt: skip
    inner = root + 4 + 8 * len(root_items)
    inner_items = [("For3D", INT, 720), ("ScreenHeight", INT, 1080)]
    where: dict[str, int] = {}

    def node(items: list[tuple[str, int, int]], at: int, prefix: str) -> bytes:
        out = struct.pack("<I", 0xC1 | len(items) << 8)
        for i, (k, t, v) in enumerate(items):
            v = inner if t == DICT else v
            where[prefix + k] = at + 4 + 8 * i + 4
            out += struct.pack("<I", KEYS.index(k) | t << 24) + struct.pack("<I", v)
        return out

    data = b"\0" * keys_off + table + node(root_items, root, "") + node(inner_items, inner, "Inner.")
    path = tmp / "params.byml"
    path.write_bytes(data)
    return path, keys_off, root, where


def test_patch_fields(exe: Path, tmp_path: Path) -> None:
    path, keys_off, root, where = byml(tmp_path)
    assert run(exe, "patch", str(path), str(keys_off), str(root), "1108", "720", "1080", "3.0") == "6"
    b = path.read_bytes()
    got = {k: struct.unpack_from("<I", b, at)[0] for k, at in where.items() if k != "LODDistanceRatio"}
    assert got == {"For3D": 1108, "For3DForDiv": 720, "For3DForDiv4": 1108, "Inner": got["Inner"], "Other": 5,
                   "Inner.For3D": 1108, "Inner.ScreenHeight": 1080}  # fmt: skip
    assert struct.unpack_from("<f", b, where["LODDistanceRatio"])[0] == 3.0


def test_patch_keeps_what_is_zero(exe: Path, tmp_path: Path) -> None:
    path, keys_off, root, where = byml(tmp_path)
    assert run(exe, "patch", str(path), str(keys_off), str(root), "1108", "720", "0", "0") == "4"
    b = path.read_bytes()
    assert struct.unpack_from("<I", b, where["Inner.ScreenHeight"])[0] == 1080
    assert struct.unpack_from("<f", b, where["LODDistanceRatio"])[0] == 2.0


def test_lines_3d(exe: Path) -> None:
    assert run(exe, "lines") == "1108 2216 0"
    assert run(exe, "lines", TEST_HANDHELD="1") == "720 1440 0"  # handheld: all of For3D's lines (#195)


def sarc(tmp: Path, members: dict[str, bytes]) -> Path:
    names = b""
    entries = []
    for name in members:
        entries.append(len(names) // 4)
        names += name.encode() + b"\0"
        names += b"\0" * (-len(names) % 4)
    header = 0x14
    sfat = b"SFAT" + struct.pack("<HHI", 0xC, len(members), 0x65)
    data, fat = b"", b""
    for (_name, body), at in zip(members.items(), entries):
        fat += struct.pack("<IIII", 0, 0x01000000 | at, len(data), len(data) + len(body))
        data += body
    sfnt = b"SFNT" + struct.pack("<HH", 8, 0)
    data_start = header + len(sfat) + len(fat) + len(sfnt) + len(names)
    head = b"SARC" + struct.pack("<HHIII", header, 0xFEFF, data_start + len(data), data_start, 0x100)
    path = tmp / "a.sarc"
    path.write_bytes(head + sfat + fat + sfnt + names + data)
    return path


def test_sarc_find(exe: Path, tmp_path: Path) -> None:
    path = sarc(tmp_path, {"Gyml/a.bgyml": b"AAAA", "Gyml/Perf.bgyml": b"BBBBBB"})
    size = path.stat().st_size
    assert run(exe, "find", str(path), "Gyml/Perf.bgyml") == f"{size - 6} 6"
    assert run(exe, "find", str(path), "Gyml/a.bgyml") == f"{size - 10} 4"
    assert run(exe, "find", str(path), "Gyml/none.bgyml") == "0 0"
    assert run(exe, "find", str(path), "Gyml/Perf.bgyml", str(size - 3)) == "0 0"  # cut: its data past the end


@pytest.mark.parametrize(("env", "pm"), [
    ({}, "0"), ({"MKW_TEMPORAL": "dlss"}, "667"), ({"MKW_TEMPORAL": "fsr", "MKW_TEMPORAL_QUALITY": "ultra"}, "333"),
    ({"MKW_TEMPORAL": "fsr", "MKW_TEMPORAL_QUALITY": "native"}, "1000"),
    ({"MKW_TEMPORAL": "dlss", "TEST_NO_ENGINE": "1"}, "0"),
    ({"MKW_TEMPORAL": "fsr4", "TEST_HANDHELD": "1"}, "0"),
])  # fmt: skip
def test_temporal_share(exe: Path, env: dict[str, str], pm: str) -> None:
    assert run(exe, "temporal", **env) == pm


@pytest.mark.parametrize(("lines", "pm", "want"), [
    (1080, 667, "720"), (1440, 667, "960"), (1800, 667, "1200"), (2160, 667, "1440"), (4320, 667, "2880"),
    (2160, 1000, "2160"), (2160, 580, "1253"), (2160, 500, "1080"), (2160, 333, "719"),
])  # fmt: skip
def test_quality_never_asks_for_more_than_two_thirds(exe: Path, lines: int, pm: int, want: str) -> None:
    assert run(exe, "share", str(lines), str(pm)) == want


@pytest.mark.parametrize(("setting", "live", "want"), [("4", False, "4"), ("2", False, "0"), ("4", True, "0")])
def test_the_detail_distance_is_written_only_without_the_live_one(exe: Path, setting: str, live: bool, want: str) -> None:
    env = {"MKW_DETAIL_DISTANCE": setting} | ({"TEST_LIVE_DISTANCE": "1"} if live else {})
    assert run(exe, "ratio", **env) == want


@pytest.mark.parametrize(("setting", "headset", "want"), [("original", "0", "0"), ("1080", "0", "1080"),
                                                          ("original", "2160", "2160"), ("1080", "2160", "2160")])  # fmt: skip
def test_a_headsets_lines_go_before_the_settings(exe: Path, setting: str, headset: str, want: str) -> None:
    assert run(exe, "asked", MKW_RESOLUTION=setting, TEST_VR_LINES=headset) == want
