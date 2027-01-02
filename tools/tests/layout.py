#!/usr/bin/env python3
"""tests/ mirrors the source tree: where a test goes, what it is called and what it checks follow from its source.

Why: until 07/12/2026 tests/ had twelve folders of one level, some by area and some by feature, harness programs
named t_*.c and helpers named at will, and nothing refused a new test anywhere; two tests under tests/build had
never run (pytest skips folders named build by default). The rules, checked here on every commit:

  1. A test of runtime/gfx/vk/tex/vk_tex_image.c is tests/runtime/gfx/vk/tex/test_vk_tex_image[_aspect].py: the
     folder exists in the repo, and the name is test_<stem> or test_<stem>_<aspect> for a file <stem>.* of that
     folder, or test_<folder>[_aspect] for a test of the whole folder.
  2. Only pytest files run: a C or C++ program a test builds is test_<name>.c/.cpp beside the test_*.py whose name
     starts it (test_nup.py builds test_nup.c, test_renhdrum_host_win.py also test_renhdrum_host_win_dll.c).
  3. Shared helpers live in tests/_lib (on pytest's path through pyproject.toml); images compared with in golden/
     beside their test; nothing else (no t_*.c, no loose helpers) in the mirror.
  4. Every mirror folder's README.md is the generated one: its tests with the first line of each docstring, and its
     subfolders (--fix writes them).
  5. No two test_*.py share a name: pytest imports each by its bare name, so the second one fails to collect
     ("import file mismatch"; 10/12/2026, test_fncensus.py of runtime/core/diag and of tools/analisis/bin, red CI on
     Windows).

  6. A C snippet in a test that includes a Vulkan header names the types it uses instead, or the test skips without the
     headers (pytest.skip): the CI's machines have none (red on 25 and 26/12/2026).

Another session's new tests in the same checkout do not count against a commit: 14 commits in a week were refused, after
their tests had run, for a README that listed them or lacked its own (02/01/2027).

Usage: uv run tools/tests/layout.py                 check, exit 1 with what is wrong
       uv run tools/tests/layout.py --fix           rewrite the mirror's README.md files, then check
       uv run tools/tests/layout.py --staged        check what the commit holds: the index, not the folder (pre-commit)
       uv run tools/tests/layout.py --fix FILE...   write the READMEs of these files' folders as the commit of them
                                                    needs them, and print the ones that changed (tools/git/companions)
"""

from __future__ import annotations

import argparse
import ast
from collections.abc import Callable
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
FREE = ("_lib",)  # top folders of tests/ outside the mirror
CODE = (".py", ".c", ".cpp", ".h")
VULKAN = re.compile(r"^\s*#\s*include\s*[<\"]vulkan/", re.MULTILINE)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, check=True, capture_output=True,
                          encoding="utf-8").stdout


class Tree:
    """The files the rules look at and their text: the checkout's, new ones too; with staged, the index's; with only,
    the index's and these files as they are in the checkout."""

    def __init__(self, root: Path = ROOT, staged: bool = False, only: list[str] | None = None) -> None:
        self.root = root
        self.staged = staged or only is not None
        mine = set(only or [])
        if self.staged:
            self.files = [f for f in git(root, "ls-files", "--cached").splitlines() if f not in mine or (root / f).exists()]
            self.files += sorted(f for f in mine - set(self.files) if (root / f).is_file())
            self.dirty = set(git(root, "diff", "--name-only").splitlines()) - mine
        else:
            out = git(root, "ls-files", "--cached", "--others", "--exclude-standard")
            self.files, self.dirty = [f for f in out.splitlines() if (root / f).exists()], set()
        self.below: dict[str, set[str]] = {}   # folder -> names in it
        for f in self.files:
            path = Path(f)
            while path.parent != path:
                names = self.below.setdefault(path.parent.as_posix(), set())
                if path.name in names:
                    break
                names.add(path.name)
                path = path.parent

    def text(self, file: str) -> str:
        if file in self.dirty:
            return git(self.root, "show", f":{file}")
        path = self.root / file
        return path.read_text(encoding="utf-8") if path.is_file() else ""


def stems(folder: Path) -> set[str]:
    """Names a test in the mirror of folder may start with: its files' stems and its own name."""
    if not folder.is_dir():
        return set()
    return {p.name.split(".")[0] for p in folder.iterdir() if p.is_file()} | {folder.name}


def named_after(name: str, allowed: set[str]) -> bool:
    return any(name == s or name.startswith(s + "_") for s in allowed)


def problems(files: list[str], root: Path = ROOT, text_of: Callable[[str], str] | None = None) -> list[str]:
    out = []
    tests = [f for f in files if f.startswith("tests/")]
    pys = {f for f in tests if f.endswith(".py")}
    for f in tests:
        p = Path(f)
        rel = p.relative_to("tests")
        name = p.name
        if name == "README.md" or rel.parts[0] in FREE or "golden" in rel.parts[:-1]:
            continue
        if len(rel.parts) == 1:
            out.append(f"{f}: nothing loose in tests/ (helpers go to tests/_lib, tests to the mirror of their source)")
            continue
        src = root / rel.parent
        if not src.is_dir():
            out.append(f"{f}: {rel.parent}/ is not a folder of the repo: tests/ mirrors the source tree")
            continue
        if name == "conftest.py":
            continue
        stem, ext = name.split(".", 1)[0], p.suffix
        if ext not in CODE or not stem.startswith("test_"):
            out.append(f"{f}: only test_<name>{{.py,.c,.cpp,.h}} in the mirror (helpers to tests/_lib, images to "
                       "golden/)")
            continue
        if not named_after(stem[5:], stems(src)):
            out.append(f"{f}: name it test_<stem>[_aspect] after a file of {rel.parent}/ (or test_{src.name}[_aspect] "
                       "for the whole folder)")
        if ext != ".py":
            mates = [q for q in pys if Path(q).parent == p.parent and named_after(stem, {Path(q).stem})]
            if not mates:
                out.append(f"{f}: no test_*.py beside it whose name starts its name builds it")
    seen: dict[str, str] = {}
    for f in sorted(pys):
        name = Path(f).name
        if name.startswith("test_") and name in seen:
            out.append(f"{f}: {seen[name]} has the same name; pytest imports both as one module: add an _aspect")
        seen.setdefault(name, f)
        path = root / f
        text = text_of(f) if text_of else path.read_text(encoding="utf-8") if path.is_file() else ""
        if VULKAN.search(text) and "pytest.skip(" not in text and "skipif" not in text:
            out.append(f"{f}: its C includes a Vulkan header, which the CI lacks: declare the types it uses, or skip without it")
    return out


def summary(source: str) -> str:
    """The first sentence of a test's docstring, on one line."""
    try:
        doc = ast.get_docstring(ast.parse(source)) or ""
    except SyntaxError:
        doc = ""
    text = " ".join(doc.split("\n\n")[0].split())
    cut = text.find(". ")
    return (text[: cut + 1] if cut > 0 else text).replace("|", "\\|") or "(no docstring)"


def readme(folder: Path, tree: Tree | None = None) -> str:
    tree = tree or Tree()
    rel = folder.relative_to(ROOT)
    src = rel.relative_to("tests")
    here = [rel / name for name in sorted(tree.below.get(rel.as_posix(), ()))]
    rows = []
    for p in here:
        if p.name == "README.md":
            continue
        if p.as_posix() in tree.below:
            rows.append(f"| [{p.name}/]({p.name}/) | " + ("Images the tests here compare with" if p.name == "golden"
                                                          else f"Tests of `{(src / p.name).as_posix()}/`") + " |")
        elif p.suffix == ".py" and p.name.startswith("test_"):
            rows.append(f"| `{p.name}` | {summary(tree.text(p.as_posix()))} |")
        elif p.name == "conftest.py":
            rows.append(f"| `{p.name}` | Fixtures of the tests in this folder and below |")
        elif p.suffix in CODE:
            owner = max((q.stem for q in here if q.match("test_*.py") and named_after(p.stem, {q.stem})), key=len,
                        default="?")
            rows.append(f"| `{p.name}` | The program `{owner}.py` builds |")
        else:
            rows.append(f"| `{p.name}` | Helper of the tests here |")
    # The paths with / on every host: on Windows a Path prints with \, and every README read as stale there (08/12/2026)
    title, source, up = rel.as_posix(), src.as_posix(), len(src.parts)
    return (f"# {title}\n\n<!-- generated by tools/tests/layout.py --fix: edit the tests' docstrings, not this file -->"
            f"\n\nTests of [`{source}/`]({'../' * (up + 1)}{source}/), mirrored from the source tree "
            "([tests/README.md](" + "../" * up + "README.md)).\n\n"
            "| File | What it checks |\n|---|---|\n" + "\n".join(rows) + "\n")


def mirror_folders(tree: Tree) -> list[Path]:
    out = []
    for folder, names in sorted(tree.below.items()):
        parts = Path(folder).parts
        if len(parts) > 1 and parts[0] == "tests" and parts[1] not in FREE and "golden" not in parts and names != {"README.md"}:
            out.append(tree.root / folder)
    return out


def companions(files: list[str]) -> list[str]:
    """Writes the READMEs a commit of these files needs, of their folders and the ones above; the ones that changed."""
    tree = Tree(only=files)
    folders = {p for f in files for p in Path(f).parents}
    out = []
    for d in mirror_folders(tree):
        rel = d.relative_to(ROOT)
        r = d / "README.md"
        if rel not in folders:
            continue
        want = readme(d, tree)
        if r.is_file() and r.read_text(encoding="utf-8") == want:
            continue
        r.write_text(want, encoding="utf-8")
        out.append((rel / "README.md").as_posix())
    return out


def stale_readmes(fix: bool, tree: Tree) -> list[str]:
    out = []
    for d in mirror_folders(tree):
        want = readme(d, tree)
        r = d / "README.md"
        name = r.relative_to(ROOT).as_posix()
        have = tree.text(name) if name in tree.files else None
        if have == want:
            continue
        if fix:
            r.write_text(want, encoding="utf-8")
            print(f"wrote {r.relative_to(ROOT)}")
        else:
            out.append(f"{r.relative_to(ROOT)}: not the generated one: uv run tools/tests/layout.py --fix")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fix", action="store_true", help="rewrite the mirror's README.md files first")
    ap.add_argument("--staged", action="store_true", help="the index, not the folder")
    ap.add_argument("files", nargs="*", help="with --fix: only what a commit of these needs")
    args = ap.parse_args()
    if args.files:
        if not args.fix:
            ap.error("files go with --fix")
        for readme_path in companions(args.files):
            print(readme_path)
        return 0
    tree = Tree(staged=args.staged)
    errors = stale_readmes(args.fix, tree) + problems(tree.files, text_of=tree.text)
    for e in errors:
        print(f"tests layout: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
