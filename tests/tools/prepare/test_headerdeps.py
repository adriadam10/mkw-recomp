"""tools/prepare/headerdeps.py: which names a change of runtime/cpu's headers touches, over small headers and over the real
ones (read by the system's clang when there is one). A comment or an unused macro compiled all ~400 chunks again in
every player's update until 0.1.30.

Usage: uv run pytest tests/tools/prepare/test_headerdeps.py
"""

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/prepare"))
import headerdeps  # noqa: E402

CPU = """#include <stdint.h>
// a comment
#define FL static inline __attribute__((always_inline))
typedef struct Cpu { uint64_t x[32]; } Cpu;
extern uint8_t patch_on[] __attribute__((visibility("hidden")));
void rt_call(Cpu *c);
#define BASE 0x1000ull
#define MARK(a) (((uint8_t *)BASE)[(a) >> 12] = 1)
#define BOTH(N) \\
    FL uint64_t lda##N(uint64_t a) { return *(uint##N##_t *)a; } \\
    FL void stl##N(uint64_t a, uint64_t v) { *(uint##N##_t *)a = v; MARK(a); }
BOTH(32)
BOTH(64)
FL uint64_t add(uint64_t a, uint64_t b) { return a + b; }
FL uint64_t twice(uint64_t a) {
    return add(a, a);
}
#define TWICE(r) twice(c->x[r])
"""


@pytest.fixture
def changed(tmp_path: Path):
    if not (cc := shutil.which("clang") or shutil.which("gcc")):
        pytest.skip("no C compiler")

    def one(*edits: tuple[str, str]) -> set[str] | None:
        ids = []
        text = CPU
        for n, edit in enumerate([None, *edits]):
            folder = tmp_path / f"cpu{n}"
            folder.mkdir()
            if edit:
                assert edit[0] in text
                text = text.replace(*edit)
            (folder / "cpu.h").write_text(text)
            (folder / "simd.h").write_text("#define SIMD 1\n")
            headers = headerdeps.Headers([cc], [], folder, tmp_path)
            assert headers.id
            ids.append(headers.id)
        return headers.changed(ids[0])

    return one


def test_a_comment_or_a_moved_declaration_changes_nothing(changed) -> None:
    move = "void rt_call(Cpu *c);\n"
    assert changed(("// a comment", "// another\n/* and\n more */"), (move, ""), ("FL uint64_t add(", move + "FL uint64_t add(")) == set()


def test_one_function_of_a_macro(changed) -> None:
    names = changed(("return *(uint##N##_t *)a;", "return *(volatile uint##N##_t *)a;"))
    assert {"lda32", "lda64"} <= names and not {"stl32", "stl64", "add", "MARK", "TWICE"} & names


def test_what_is_built_on_a_change_changes_too(changed) -> None:
    names = changed(("return a + b;", "return b + a;"))
    assert {"add", "twice", "TWICE"} <= names and "lda64" not in names
    assert {"BASE", "MARK", "stl64"} <= changed_base(changed)


def changed_base(changed) -> set[str]:
    for n in (0, 1):  # the fixture's folders, free again
        shutil.rmtree(Path(changed.__closure__[1].cell_contents) / f"cpu{n}", ignore_errors=True)
    return changed(("0x1000ull", "0x2000ull"))


def test_a_new_macro_touches_only_its_name(changed) -> None:
    names = changed(("#define TWICE(r)", "#define THRICE(r) (3 * (r))\n#define TWICE(r)"))
    assert "THRICE" in names and not {"add", "TWICE", "lda64"} & names


def test_a_type_or_an_unknown_id_means_everything(changed, tmp_path: Path) -> None:
    assert changed(("x[32]", "x[33]")) is None
    headers = headerdeps.Headers.__new__(headerdeps.Headers)
    headers.obj, headers.cache, headers.id, headers.now = tmp_path, {}, "x", []
    assert headers.changed("no-such-snapshot") is None


def test_a_pragma_belongs_to_its_function() -> None:
    lines = ["void f(void) {", "#pragma STDC FENV_ACCESS ON", "g(); }", "#define A 1", "#pragma pack(1)", "int x;"]
    defs = headerdeps.definitions(lines)
    assert [headerdeps.name_of(d) for d in defs] == ["f", "A", "", "x"]
    assert headerdeps.changed_names(defs, headerdeps.definitions([lines[0], *lines[2:]])) == {"f"}
    assert headerdeps.changed_names(defs, headerdeps.definitions([*lines[:4], lines[5]])) is None


def test_whole_words_only() -> None:
    assert headerdeps.names_any(b"x = lda64(a);", {"lda64"})
    assert not headerdeps.names_any(b"x = lda640(a) + _lda64;", {"lda64"})


def test_the_real_headers_are_read_whole(tmp_path: Path) -> None:
    if not (cc := shutil.which("clang")):
        pytest.skip("no clang")
    headers = headerdeps.Headers([cc], ["-march=x86-64-v3"], ROOT / "runtime/cpu", tmp_path)
    names = {headerdeps.name_of(d) for d in headers.now}
    assert {"ST64", "stl64", "lda8", "adds64", "fl_cond", "rt_dispatch", "rt_patch_on", "FN_ENTER", "ST128"} <= names
    unnamed = [d for d in headers.now if not headerdeps.name_of(d)]
    assert all(d.startswith(("typedef", "struct", "enum", "union")) for d in unnamed), unnamed
