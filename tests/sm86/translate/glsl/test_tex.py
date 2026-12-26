"""TXQ, the size and level count of a texture (sm86/translate/glsl/tex.py, head.py), on instructions built by hand:

- TXQ alone takes its texture as sampler2D; a TLD or TMML after it gives the real type (it kept sampler2D, and a
  multisampled texture was read through a sampler of another kind), and one before it is kept.
- a multisampled texture has no levels: textureSize takes no level and the count is 1; the others keep both.

Usage: uv run pytest tests/sm86/translate/glsl/test_tex.py
"""

from __future__ import annotations

from sass_insn import ins

from glsl import core, head

KEY = (5, 3)


def txq(mask: int = 0xF) -> object:
    return ins("TXQ", 0x10, Rd=0, Rd2=2, Ra=255, bank5=KEY[0], tsPtrIdx=KEY[1], query="TEX_HEADER_DIMENSION", wmsk=mask)


def declared(b: core.Builder) -> str:
    out = head.declarations(b, "fs", None)
    return "\n".join(out[0] if isinstance(out, tuple) else out)


def test_a_later_read_gives_the_type() -> None:
    b = core.Builder(None, "fs")
    b.insn(txq())
    assert b.textures[KEY] == "sampler2D"
    b.texel_sampler(KEY, "sampler2DMS")
    assert b.textures[KEY] == "sampler2DMS"
    b.texel_sampler(KEY, "sampler3D")  # only TXQ's guess gives way
    assert b.textures[KEY] == "sampler2DMS"


def test_a_type_known_before_is_kept() -> None:
    b = core.Builder(None, "fs")
    b.texel_sampler(KEY, "sampler2DArray")
    b.insn(txq())
    assert b.textures[KEY] == "sampler2DArray"


def test_a_multisampled_texture_has_no_levels() -> None:
    b = core.Builder(None, "fs")
    body = b.insn(txq())
    b.texel_sampler(KEY, "sampler2DMS")
    text = declared(b)
    assert "txqlv_5_3()" in body
    assert "ivec3 txqsz_5_3(int l) { return ivec3(textureSize(t5_3), 1); }" in text
    assert "int txqlv_5_3() { return 1; }" in text and "textureQueryLevels" not in text


def test_the_others_keep_level_and_count() -> None:
    b = core.Builder(None, "fs")
    b.insn(txq())
    text = declared(b)
    assert "ivec3(textureSize(t5_3, l), 1)" in text and "int txqlv_5_3() { return textureQueryLevels(t5_3); }" in text


def test_the_count_is_declared_only_when_asked() -> None:
    b = core.Builder(None, "fs")
    b.insn(txq(0x3))
    assert "txqlv_" not in declared(b)


def test_a_task_programs_payload_starts_at_zero() -> None:
    main = head.TASK_MAIN_CS
    assert main.index("tp[k] = 0u") < main.index("barrier();") < main.index("sm_main();")
