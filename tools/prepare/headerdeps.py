"""Which game code chunks a change of runtime/cpu's headers really touches: the headers' definitions as the compiler
sees them, compared one by one with those an object was compiled under.

Why: a chunk's key held every byte of cpu.h and simd.h, so a comment there, or a macro no chunk uses, compiled all ~400
chunks again in every player's update (110 to 360 s on Windows, 20 setup.log of 02/01/2027); cpu.h changed in three of
the four releases 0.1.27 to 0.1.30. A chunk is C the generator wrote: it uses a header's macro or function only by
naming it, so one that names nothing changed, nor anything built on it, compiles to the same object.

On doubt everything is compiled again: a definition whose name is not found, a type (the Cpu struct is in every chunk),
a macro that pastes names together. Imported by gamecode.py."""

import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

MARKER = re.compile(r'^# \d+ "((?:[^"\\]|\\.)*)"')
WORD = re.compile(r"[A-Za-z_]\w*")
ATTRIBUTE = re.compile(r"__attribute__\s*\(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\)")
FUNCTION = re.compile(r"([A-Za-z_]\w*)\s*\(")
VARIABLE = re.compile(r"([A-Za-z_]\w*)\s*(?:\[[^]]*\]\s*)*(?:=.*)?;$", re.DOTALL)
SNAPSHOT = "headers-{}.json"


def own_lines(text: str, folder: Path) -> list[str]:
    """The lines of `cc -E -dD`'s output that come from folder; the system's and the compiler's own headers are in the
    compiler's id."""
    out, own, root = [], False, folder.as_posix().rstrip("/") + "/"
    for line in text.splitlines():
        if m := MARKER.match(line):
            own = m[1].replace("\\\\", "/").replace("\\", "/").startswith(root)
        elif own and line.strip():
            out.append(line.strip())
    return out


def definitions(lines: list[str]) -> list[str]:
    """One string per macro and per top-level declaration, its white space folded."""
    out, part, depth = [], [], 0
    for line in lines:
        # -dD gives a macro on one line, even between a declaration's; a #pragma inside a function is part of it
        if line.startswith(("#define", "#undef")) or (line.startswith("#") and not part):
            out.append(" ".join(line.split()))
            continue
        start = 0
        for m in re.finditer(r'[{};]|"(?:[^"\\]|\\.)*"', line):
            depth += {"{": 1, "}": -1}.get(m[0], 0)
            body_end = m[0] == "}" and depth == 0 and is_function(" ".join([*part, line[start : m.end()]]))
            if depth == 0 and (m[0] == ";" or body_end):
                out.append(" ".join(" ".join([*part, line[start : m.end()]]).split()))
                part, start = [], m.end()
        if line[start:].strip():
            part.append(line[start:])
    if part:
        out.append(" ".join(" ".join(part).split()))
    return [d for d in out if d != ";"]


def is_function(text: str) -> bool:
    """Whether a declaration that just closed its braces is a function's body (a struct's goes on to its `;`)."""
    head = ATTRIBUTE.sub(" ", text).partition("{")[0].rstrip()
    return head.endswith(")")


def name_of(definition: str) -> str:
    """The name a definition gives, or "" when it is not plain."""
    if definition.startswith("#"):
        words = WORD.findall(definition)
        return words[1] if len(words) > 1 and words[0] in ("define", "undef") else ""
    text = ATTRIBUTE.sub(" ", definition)
    if text.startswith(("typedef", "struct", "union", "enum")):
        return ""
    head = text.partition("{")[0]
    m = FUNCTION.search(head) or VARIABLE.search(text)
    return m[1] if m else ""


def changed_names(old: list[str], new: list[str]) -> set[str] | None:
    """Every name that means something else under new than under old, those built on a changed one among them; None
    when it cannot be told."""
    a, b = Counter(old), Counter(new)
    names = {name_of(d) for d in (a - b) + (b - a)}
    if not names and [d for d in old if d.startswith("#")] != [d for d in new if d.startswith("#")]:
        return None  # the same macros in another order: an #undef may fall elsewhere
    if "" in names:
        return None
    if not names:
        return set()
    users = [(name_of(d), set(WORD.findall(d)), "##" in d) for d in {*old, *new}]
    grew = True
    while grew:
        more = {n for n, words, pastes in users if n not in names and (pastes or words & names)}
        if "" in more:  # a type built on it
            return None
        names |= more
        grew = bool(more)
    return names


def names_any(source: bytes, names: set[str]) -> bool:
    """Whether the C names one of them (as a whole word)."""
    # the name first in the pattern: a literal start is a C search, and a look behind before it took 0.3 s a name in the
    # 3.5 MB of a chunk
    return any(
        (n := name.encode()) in source and re.search(n + rb"(?<!\w" + n + rb")(?!\w)", source) for name in sorted(names)
    )


class Headers:
    """The definitions of this package's runtime/cpu headers, and of those earlier objects were compiled under (a
    snapshot by its id in obj/)."""

    def __init__(self, cc: list[str], flags: list[str], folder: Path, obj: Path) -> None:
        self.obj, self.cache = obj, {}
        probe = obj / "headers.c"
        probe.write_text('#include "cpu.h"\n#include "simd.h"\n')
        r = subprocess.run([*cc, "-std=gnu11", *flags, f"-I{folder}", "-E", "-dD", str(probe)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", check=False)  # fmt: skip
        self.now = definitions(own_lines(r.stdout, folder)) if r.returncode == 0 else []
        self.id = hashlib.sha256("\n".join(self.now).encode()).hexdigest()[:16] if self.now else ""
        if self.id:
            self.path(self.id).write_text(json.dumps(self.now), encoding="utf-8")

    def path(self, ident: str) -> Path:
        return self.obj / SNAPSHOT.format(ident)

    def changed(self, ident: str) -> set[str] | None:
        """What changed since the headers of that id; None: all of it, as far as can be told."""
        if not self.id:
            return None
        if ident not in self.cache:
            try:
                old = json.loads(self.path(ident).read_text(encoding="utf-8"))
                self.cache[ident] = changed_names(old, self.now)
            except OSError, ValueError:
                self.cache[ident] = None
        return self.cache[ident]

    def forget(self, used: set[str]) -> None:
        """The snapshots no object needs any more, removed."""
        for p in self.obj.glob(SNAPSHOT.format("*")):
            if p.stem.removeprefix("headers-") not in {*used, self.id}:
                p.unlink(missing_ok=True)
