"""The reflection of a prepared shader (runtime/gfx/nvn/host/gfx_shader_refl.c gfx_shader_reflect), cut from the source
with its JSON readers and fed .res.json texts; the resource lists, specialization and SPIR-V scan stubbed:

- a compute program loaded by key keeps the c0 table translate.py wrote as "cs_table", and one from its control is
  not overwritten (f8da1d60: the prewarm loaded them without control; one dispatch looped 65,536 times).
- "first_store_indirect" is read only beside a first-invocation reset (8b764d74, #1065).
- a mesh program's "mesh_output" is taken only within the compute fallback's bounds; outside them, or absent, the
  legacy layout (version 0) stays (3ae8d80e, #1064).

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_shader_refl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_shader_refl.c"
GFX_H = ROOT / "runtime/gfx/nvn/host/gfx.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"

enum { GFX_STAGE_VS, GFX_STAGE_TCS, GFX_STAGE_TES, GFX_STAGE_GS, GFX_STAGE_FS, GFX_STAGE_CS };
enum { GFX_MESH_NONE, GFX_MESH_TASK, GFX_MESH_MESH };
enum { GFX_RES_KINDS = 4 };
#include "mesh_vwords.inc"
typedef struct { uint32_t vertices, primitives, vertex_words, version; } GfxMeshOutput;
typedef struct {
    const char *reflection;
    int stage, mesh_kind, cs_known, first_store, first_store_indirect, bindless;
    uint32_t int_inputs, raw_outputs;
    GfxMeshOutput mesh_output;
    uint8_t cs_table[5];
    int *res[GFX_RES_KINDS];
} GfxShader;

#include "json.inc"
static int json_objects(const char *js, const char *name, void (*fn)(GfxShader *, int, const char *, const char *),
                        GfxShader *s, int kind) {
    (void)js, (void)name, (void)fn, (void)s, (void)kind;
    return 0;
}
static void add_res(GfxShader *s, int kind, const char *o, const char *e) { (void)s, (void)kind, (void)o, (void)e; }
static void reflect_spec(GfxShader *s) { (void)s; }
static void reflect_spirv(GfxShader *s) { (void)s; }
#include "reflect.inc"

// argv[1]: the .res.json text; argv[2], when given: the control's table already read (cs_known)
int main(int argc, char **argv) {
    GfxShader s = {.reflection = argv[1]};
    if (argc > 2) s.cs_known = 1, memset(s.cs_table, 9, 5);
    gfx_shader_reflect(&s);
    printf("%d %d %d %u %u %u %u %d %d %d %d %d %d\n", s.stage, s.mesh_kind, s.cs_known, s.cs_table[0], s.cs_table[4],
           s.mesh_output.vertices, s.mesh_output.primitives, (int)s.mesh_output.vertex_words, (int)s.mesh_output.version,
           s.first_store, s.first_store_indirect, s.bindless, (int)s.raw_outputs);
    for (int k = 0; k < GFX_RES_KINDS; k++) free(s.res[k]);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "mesh_vwords.inc": srccut.between(GFX_H, "#define MESH_CS_VWORDS", "\n") + "\n",
        "json.inc": srccut.between(SOURCE, '// `"name":` inside [o, e)', "// The objects of the flat array"),
        "reflect.inc": srccut.function(SOURCE, "void gfx_shader_reflect("),
    }
    return srccut.build(tmp_path_factory.mktemp("refl"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


FIELDS = "stage mesh cs_known t0 t4 verts prims vwords version first first_ind bindless raw".split()


def reflect(exe: Path, js: str, *control: str) -> dict[str, int]:
    out = srccut.output(exe, js, *control)
    return dict(zip(FIELDS, (int(x) for x in out.split()), strict=True))


def test_a_compute_program_loaded_by_key_keeps_its_c0_table(exe: Path) -> None:
    f = reflect(exe, '{"stage": "cs", "cs_table": "1,2,3,4,5"}')
    assert f["stage"] == 5 and f["cs_known"] == 1 and (f["t0"], f["t4"]) == (1, 5)  # f8da1d60
    assert reflect(exe, '{"stage": "cs", "cs_table": "1,2,3,4,5"}', "control")["t0"] == 9  # its control's stays
    assert reflect(exe, '{"stage": "ps", "cs_table": "1,2,3,4,5"}')["cs_known"] == 0
    assert reflect(exe, '{"stage": "cs", "cs_table": "1,2,3"}')["cs_known"] == 0  # an older translation


def test_first_store_indirect_only_beside_a_reset(exe: Path) -> None:
    f = reflect(exe, '{"stage": "cs", "first_store": 2, "first_store_indirect": 1, "bindless": 1, "raw_outputs": 6}')
    assert (f["first"], f["first_ind"], f["bindless"], f["raw"]) == (2, 1, 1, 6)  # #1065
    assert reflect(exe, '{"stage": "cs", "first_store": 0, "first_store_indirect": 1}')["first_ind"] == 0
    assert reflect(exe, '{"stage": "vs", "first_store": 1, "first_store_indirect": 1}')["first"] == 0


@pytest.mark.parametrize(
    ("layout", "taken"),
    [
        ("256,128,20", True),
        ("768,256,68", True),
        ("0,128,20", False),
        ("769,128,20", False),
        ("256,257,20", False),
        ("256,128,72", False),
        ("256,128,6", False),
        ("256,128", False),
    ],
)
def test_mesh_output_within_the_fallbacks_bounds(exe: Path, layout: str, taken: bool) -> None:
    f = reflect(exe, f'{{"stage": "mesh", "mesh_output": "{layout}"}}')
    assert f["mesh"] == 2
    want = [int(x) for x in layout.split(",")] + [1] if taken else [0, 0, 0, 0]
    assert [f["verts"], f["prims"], f["vwords"], f["version"]] == want  # #1064; 0: the legacy layout


def test_mesh_output_is_read_only_for_mesh_programs(exe: Path) -> None:
    assert reflect(exe, '{"stage": "task", "mesh_output": "256,128,20"}')["version"] == 0
