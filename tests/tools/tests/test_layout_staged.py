"""What a commit holds is what tools/tests/layout.py --staged looks at, and --fix FILE writes the READMEs it needs.

Why: 14 commits in a week were refused for a README of tests/ (02/01/2027), several for another session's new tests in the
same checkout: they were listed in the README wanted, or theirs was missing from it. Run on a repository of its own.
Usage: uv run pytest tests/tools/tests/test_layout_staged.py
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for d in ("tools/tests", "tests/runtime", "runtime"):
        (tmp_path / d).mkdir(parents=True)
    shutil.copy(ROOT / "tools/tests/layout.py", tmp_path / "tools/tests/layout.py")
    for name in ("a", "b"):
        (tmp_path / f"runtime/{name}.c").touch()
    (tmp_path / "tests/runtime/test_a.py").write_text('"""The first. More."""\n')
    git(tmp_path, "init", "-q")
    assert layout(tmp_path, "--fix", "tests/runtime/test_a.py") == (0, "tests/runtime/README.md\n")
    git(tmp_path, "add", ".")
    return tmp_path


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def layout(repo: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, "tools/tests/layout.py", *args], cwd=repo, capture_output=True, text=True, check=False)
    return r.returncode, r.stdout + r.stderr


def test_another_sessions_new_test_does_not_refuse_a_commit(repo: Path) -> None:
    (repo / "tests/runtime/test_b.py").write_text('"""Theirs."""\n')
    (repo / "tests/runtime/test_a.py").write_text('"""Theirs too, not staged."""\n')
    assert layout(repo, "--staged") == (0, "")
    code, said = layout(repo)
    assert code == 1 and "not the generated one" in said  # the whole folder, as the CI would see it once committed


def test_a_staged_test_needs_its_row(repo: Path) -> None:
    (repo / "tests/runtime/test_b.py").write_text('"""Mine."""\n')
    git(repo, "add", "tests/runtime/test_b.py")
    assert layout(repo, "--staged")[0] == 1
    assert layout(repo, "--fix", "tests/runtime/test_b.py") == (0, "tests/runtime/README.md\n")
    git(repo, "add", "tests/runtime/README.md")
    assert layout(repo, "--staged") == (0, "")


def test_the_readme_of_my_files_leaves_out_the_others(repo: Path) -> None:
    (repo / "tests/runtime/test_b.py").write_text('"""Theirs."""\n')
    (repo / "tests/runtime/test_a.py").write_text('"""Changed."""\n')
    layout(repo, "--fix", "tests/runtime/test_a.py")
    text = (repo / "tests/runtime/README.md").read_text()
    assert "| `test_a.py` | Changed. |" in text and "test_b" not in text
    assert layout(repo, "--fix", "tests/runtime/test_a.py") == (0, "")
