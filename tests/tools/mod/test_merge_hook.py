"""A mod's merge/merge.py hook can replace files the built-in merge cannot combine (non-SARC tables and byml/msbt
tables changed by several mods), and its output supersedes those conflicts; a failing hook warns and leaves the
built-in merge in place.

Usage: uv run pytest tests/tools/mod/test_merge_hook.py
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/mod"))
import merge  # noqa: E402


def run(game: Path, romfs: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools/mod/merge.py"), "--game", str(game), "--romfs", str(romfs),
         "--enable", "A,B"],
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
    )  # fmt: skip


def make_mods(tmp_path: Path, hook: str | None, *, both_hooks: bool = False) -> tuple[Path, Path]:
    game, romfs = tmp_path / "game", tmp_path / "original" / "romfs"
    romfs.mkdir(parents=True)
    (romfs / "shared.sarc").write_bytes(merge.build_sarc([("table.bin", b"original")]))
    (romfs / "RSDB/table.bin").parent.mkdir(parents=True)
    (romfs / "RSDB/table.bin").write_bytes(b"original table")
    for mod, inner in (("A", b"from A"), ("B", b"from B")):
        mod_dir = game / "mods" / mod
        mod_romfs = mod_dir / "romfs"
        mod_romfs.mkdir(parents=True)
        (mod_romfs / "shared.sarc").write_bytes(merge.build_sarc([("table.bin", inner)]))
        (mod_romfs / "RSDB/table.bin").parent.mkdir(parents=True)
        (mod_romfs / "RSDB/table.bin").write_bytes(inner)
        if hook is not None and (mod == "A" or both_hooks):
            merge_dir = mod_dir / "merge"
            merge_dir.mkdir()
            (merge_dir / "merge.py").write_text(hook, encoding="utf-8")
    return game, romfs


HOOK = """import argparse, json, os
ap = argparse.ArgumentParser()
for name in ("--game", "--romfs", "--mods-dir", "--enable", "--mod", "--merged", "--out"):
    ap.add_argument(name)
a = ap.parse_args()
os.makedirs(os.path.join(a.out, "RSDB"), exist_ok=True)
open(os.path.join(a.out, "RSDB", "table.bin"), "wb").write(b"merged table")
open(os.path.join(a.out, "shared.sarc"), "wb").write(b"hook archive")
open(os.path.join(a.out, "args.json"), "w", encoding="utf-8").write(json.dumps(vars(a)))
"""


def test_hook_output_supersedes_conflicts(tmp_path: Path) -> None:
    game, romfs = make_mods(tmp_path, HOOK)
    result = run(game, romfs)
    assert result.returncode == 0, result.stderr[-400:]
    merged = game / "mods/.merged"
    assert (merged / "romfs/RSDB/table.bin").read_bytes() == b"merged table"
    assert (merged / "romfs/shared.sarc").read_bytes() == b"hook archive"
    assert json.loads((merged / "conflicts.json").read_text(encoding="utf-8")) == []
    assert "conflict " not in result.stdout
    args = json.loads((merged / "romfs/args.json").read_text(encoding="utf-8"))
    assert args["mod"] == "A"
    assert args["enable"] == "A,B"
    assert Path(args["merged"]) == merged
    manifest = (merged / "romfs/manifest.tsv").read_text(encoding="utf-8").splitlines()
    rows = {line.split("\t")[0]: line.split("\t") for line in manifest}
    assert rows["RSDB/table.bin"][3] == hashlib.sha256(b"original table").hexdigest()
    assert rows["shared.sarc"][3] == hashlib.sha256(merge.build_sarc([("table.bin", b"original")])).hexdigest()


def test_failed_hook_warns_and_keeps_builtin_merge(tmp_path: Path) -> None:
    game, romfs = make_mods(tmp_path, "import sys\nsys.stderr.write('boom\\n')\nsys.exit(3)\n")
    result = run(game, romfs)
    assert result.returncode == 0, result.stderr[-400:]
    assert "warn hook A: boom" in result.stdout
    merged = game / "mods/.merged/romfs"
    entries = dict(merge.parse_sarc_ordered((merged / "shared.sarc").read_bytes())[0])
    assert entries == {"table.bin": b"from B"}
    conflicts = json.loads((game / "mods/.merged/conflicts.json").read_text(encoding="utf-8"))
    assert [(c["archive"], c["inner"], c["winner"]) for c in conflicts] == [("shared.sarc", "table.bin", "B")]


def test_identical_hooks_run_once(tmp_path: Path) -> None:
    count = tmp_path / "runs.txt"
    hook = HOOK + f"open({str(count)!r}, 'a', encoding='utf-8').write('run\\n')\n"
    game, romfs = make_mods(tmp_path, hook, both_hooks=True)
    result = run(game, romfs)
    assert result.returncode == 0, result.stderr[-400:]
    assert count.read_text(encoding="utf-8") == "run\n"
