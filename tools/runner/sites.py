"""Who calls the function a new code patch is in, counted in the patch's first run without being asked.

Why: a patch went to a call that looked like the one behind a symptom and was not, twice: #1418 (28/12/2026, 17 min and two
runs) and the actor files loaded again and again (02/01/2027, 26 min); each time the census of callers
(MKW_FN_CENSUS, runtime/core/diag/fncensus.c) said so in one run, asked for last. A rule in a guide had not been read.

New is a `site` of recomp/patches-mkw*.txt, in the tree the binary comes from, that origin/main does not have. prepare()
lists their functions for the census unless the run has one of its own, measures an A/B (the census hooks calls) or says
MKW_RUN_SITES=0; calls() reads it back, and report.py prints a line per site at the end of the run.
"""

from __future__ import annotations

from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from paths import ROOT, Run

sys.path.append(str(ROOT / "tools/analisis/bin"))
from version_files import NAMES, version_files  # noqa: E402

FILES = {100: "patches-mkw.txt", 180: "patches-mkw-180.txt", 190: "patches-mkw-190.txt"}
SITE = re.compile(r"^site (\S+) main ([0-9a-f]+) ", re.MULTILINE)
MOST = 16   # fncensus.c's TRACED


def version_of(tree: Path, env: dict[str, str]) -> int:
    """The game version the tree is built for: its game/ link names the copy; 1.0.0 when it does not."""
    where = str(Path(env.get("MKW_GAME") or tree / "game").resolve())
    return next((n for n, v in NAMES.items() if v in where), 100)


def new_sites(tree: Path, version: int) -> list[tuple[str, int]]:
    """(set, offset in main) of the sites origin/main does not have."""
    path = f"recomp/{FILES[version]}"
    r = subprocess.run(["git", "show", f"origin/main:{path}"], cwd=tree, capture_output=True, text=True, check=False)
    if r.returncode or not (tree / path).is_file():
        return []
    old = {m[2] for m in SITE.finditer(r.stdout)}
    return [(m[1], int(m[2], 16)) for m in SITE.finditer((tree / path).read_text(encoding="utf-8")) if m[2] not in old]


class Functions:
    def __init__(self, db: Path) -> None:
        self.db = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.base = self.db.execute("SELECT base FROM module WHERE name='main'").fetchone()[0]

    def start(self, off: int) -> int:
        """The offset in main of the function that holds `off`."""
        row = self.db.execute("SELECT addr FROM func WHERE addr<=? ORDER BY addr DESC LIMIT 1", (self.base + off,)).fetchone()
        return row[0] - self.base if row else off

    def name(self, off: int) -> str:
        """module+0xOFF of the function that holds main+off, which can be another module's."""
        at = self.start(off) + self.base
        for mod, base, size in self.db.execute("SELECT name, base, size FROM module"):
            if base <= at < base + size:
                return f"{mod}+{at - base:#x}"
        return f"{at:#x}"


def prepare(run: Run, tree: Path, env: dict[str, str]) -> list[dict]:
    """Sets the census in env and returns what NAME.json keeps of it ([] when there is nothing new to ask)."""
    if env.get("MKW_FN_CENSUS") or env.get("MKW_AB") or env.get("MKW_RUN_SITES") == "0":
        return []
    version = version_of(tree, env)
    db, _ = version_files(version)
    found = new_sites(tree, version)
    if not found or not db.is_file():
        return []
    functions = Functions(db)
    out = [{"set": s, "site": off, "fn": functions.start(off), "version": version} for s, off in found]
    fns = list(dict.fromkeys(f"main+{x['fn']:#x}" for x in out))
    lst = run.dir / f"{run.name}.sites"
    for old in (lst, Path(f"{lst}.out"), Path(f"{lst}.callers")):
        old.unlink(missing_ok=True)
    lst.write_text("".join(f"{f} callers\n" if i < MOST else f"{f}\n" for i, f in enumerate(fns)), encoding="utf-8")
    env["MKW_FN_CENSUS"] = str(lst)
    return out


def rows(path: Path) -> list[list[str]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [ln.split("\t") for ln in lines if ln and not ln.startswith("#")]


def calls(run: Run, sites: list[dict]) -> list[str]:
    """A line per new site: how often its function ran and from where, or that it never did."""
    lst = run.dir / f"{run.name}.sites"
    counted = {int(r[0][5:], 16): r for r in rows(Path(f"{lst}.out"))}
    if not counted:
        return ["new patch sites: no census came out (the run ended before frame 600, or its game never started)"] if sites else []
    db, _ = version_files(sites[0]["version"])
    functions = Functions(db) if db.is_file() else None
    out = []
    for x in sites:
        head = f"new patch {x['set']} main+{x['site']:#x}, in main+{x['fn']:#x}: "
        r = counted.get(x["fn"])
        if not r or r[1] == "0":
            out.append(head + "NEVER CALLED in this run: the patch did nothing here")
            continue
        by: dict[str, int] = {}
        for c in rows(Path(f"{lst}.callers")):
            if int(c[0][5:], 16) == x["fn"]:
                ret = int(c[5].split()[0], 16)
                caller = functions.name(ret) if functions else f"main+{ret:#x}"
                by[caller] = by.get(caller, 0) + int(c[1])
        top = sorted(by.items(), key=lambda kv: -kv[1])
        out.append(head + f"{r[1]} calls on {r[2]} frames" + (", from " + ", ".join(f"{c} ({n})" for c, n in top[:5])
                   + (f" and {len(top) - 5} more" if len(top) > 5 else "") if top else ""))  # fmt: skip
    return out
