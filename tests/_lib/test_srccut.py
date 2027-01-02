"""tests/_lib/srccut.py cuts whole definitions: braces inside strings, characters and comments do not end them."""

from pathlib import Path

import pytest

import srccut

C = r"""int before(void) { return 0; }
static int f(int x) {
    const char *s = "}{\"}"; /* } */ char c = '}'; // }
    if (x) { return s[0] + c; }
    return 1;
}
int after(void) { return 2; }
// ---- end
"""


def test_function_ends_at_its_own_brace(tmp_path: Path) -> None:
    src = tmp_path / "a.c"
    src.write_text(C)
    cut = srccut.function(src, "static int f(")
    assert cut.startswith("static int f(") and cut.rstrip().endswith("return 1;\n}") and "after" not in cut


def test_function_passes_over_its_declaration(tmp_path: Path) -> None:
    src = tmp_path / "a.c"
    src.write_text("static int f(int x);\n" + C)
    assert srccut.function(src, "static int f(") == srccut.function(_written(tmp_path / "b.c", C), "static int f(")


def _written(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def test_between_starts_at_the_line(tmp_path: Path) -> None:
    src = tmp_path / "a.c"
    src.write_text(C)
    assert srccut.between(src, "int f(", "// ---- end").startswith("static int f(")


def test_a_cut_with_the_stl_is_known() -> None:
    assert srccut.uses_stl("#include <vector>\n") and srccut.uses_stl("struct S { std::string s; };")
    assert not srccut.uses_stl("#include <stdio.h>\nint f(void) { return 0; }\n")


def test_a_cxx_cut_without_the_stl_takes_the_c_headers(tmp_path: Path) -> None:
    """<cstdio> alone builds here and fails in the Windows CI (STL1000): it is refused here too."""
    flags = ("-x", "c++", "-std=c++17")
    with pytest.raises(AssertionError, match="<stdio.h>"):
        srccut.build(tmp_path, "#include <cstdio>\nint main() { return 0; }\n", {}, flags=flags)
    assert srccut.run(srccut.build(tmp_path, "#include <stdio.h>\nint main() { return 0; }\n", {}, flags=flags)).returncode == 0


def test_a_cxx_cut_with_the_stl_links_its_library(tmp_path: Path) -> None:
    harness = '#include <string>\n#include <stdio.h>\nint main() { std::string s = "ok"; puts(s.c_str()); return 0; }\n'
    exe = srccut.build(tmp_path, harness, {}, flags=("-x", "c++", "-std=c++17"))
    assert srccut.run(exe).stdout == "ok\n"


def test_windows_gets_the_posix_names_as_defines(tmp_path: Path) -> None:
    """A cut calling strtok_r / strcasecmp builds against the UCRT through these -D (07/12/2026: input_map.c, red CI)."""
    assert srccut.posix_defines(False) == []
    defs = srccut.posix_defines(True)
    assert "-Dstrcasecmp=_stricmp" in defs and "-Dstrtok_r=strtok_s" in defs and "-Dstrncasecmp=_strnicmp" in defs
    # the same calls build where they are POSIX's own
    harness = '#include <string.h>\n#include <strings.h>\nint main(void) { char b[] = "a,b"; char *s; ' \
        'return strtok_r(b, ",", &s) && !strcasecmp("A", "a") && !strncasecmp("Ab", "aB", 2) ? 0 : 1; }\n'
    if srccut.os.name != "nt":
        assert srccut.run(srccut.build(tmp_path, harness, {})).returncode == 0


def test_a_program_that_fails_shows_all_it_said(tmp_path: Path) -> None:
    harness = '#include <stdio.h>\nint main(int n, char **v) { puts("line"); fputs("why", stderr); (void)v; return n - 1; }\n'
    exe = srccut.build(tmp_path, harness, {})
    assert srccut.output(exe) == "line\n"
    with pytest.raises(AssertionError, match=r"(?s) a b: exit 2.*line.*why"):
        srccut.output(exe, "a", "b")
