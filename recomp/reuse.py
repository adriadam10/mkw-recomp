"""Which chunks of C gen.py need not emit again: a record of each (--records, a JSON file) with a digest of all that
decides its text.

Why: gen.py wrote all ~390 chunks again in every player's update (26 to 150 s on Windows, setup logs of 02/01/2027),
when most releases change only the patch table, and a patch touches the chunks its sites are in. Of the eleven from
0.1.19 to 0.1.30, two changed the code of the emission.

A chunk is left out when its digest is the record's and its file is there with the same text, or its object is still
good and nobody needs the C (--keep, which tools/prepare/gamecode.py writes). The record also has what that step reads
from a chunk's text, which may not be there: its SHA-256 and the names it uses.

Imported by gen.py (writes them) and tools/prepare/objkeys.py (reads them).
"""
import hashlib
import json
import re
from bisect import bisect_left
from pathlib import Path

# The modules whose code decides a chunk's text. Out: gen.py, layout.py and versions.py (what they decide is in the
# digest: the functions' addresses, the options) and patches.py (the sites it gives are).
CODE = ('emitter', 'flags', 'jumptables', 'lifter', 'marks', 'module', 'nso', 'regs', 'simd_c')
TO_SPACE = bytes(c if chr(c).isalnum() and c < 128 or c == ord('_') else 32 for c in range(256))
ADDRESS = re.compile(rb'(?:f|fb|L)_[0-9a-f]+')  # the C's own names: the guest functions and labels


def sha(data):
    return hashlib.sha256(data).hexdigest()


def names(text):
    """The identifiers of a chunk's C but those of guest functions and labels."""
    words = {w for w in text.translate(TO_SPACE).split() if not w[:1].isdigit()}
    return sorted(w.decode() for w in words if not ADDRESS.fullmatch(w))


def describe(text):
    """What the compile step reads from a chunk's C (bytes)."""
    return {'c': sha(text), 'names': names(text)}


def code_digest(folder=Path(__file__).parent):
    h = hashlib.sha256()
    for m in CODE:
        h.update(m.encode() + b'\0' + (folder / f'{m}.py').read_bytes().replace(b'\r\n', b'\n') + b'\0')
    return h.hexdigest()


class Inputs:
    """The digests of one module's chunks. starts: its function starts, absolute (numpy); opts: the Emitter's."""

    def __init__(self, code, mod, path, starts, opts, patched, spins, spanned):
        h = hashlib.sha256(json.dumps([code, mod.name, mod.base, mod.lo, mod.hi, opts], sort_keys=True).encode())
        for part in (Path(path).read_bytes(), mod.image, starts.astype('<i8').tobytes()):
            h.update(hashlib.sha256(part).digest())
        self.module = h.hexdigest()
        self.patched, self.spins = sorted(patched.items()), sorted(spins.items())
        self.spanned = sorted(spanned.items())

    def entry(self, number, fns):
        """fns: the chunk's [(entry, end)], one after the other."""
        lo, hi = fns[0][0], fns[-1][1]

        def inside(items):
            return items[bisect_left(items, (lo,)):bisect_left(items, (hi,))]

        # a span is inside one function (Emitter.function refuses any other), but that is found when it is emitted
        spans = [(s, v) for s, v in self.spanned if s < hi and v[1] > lo]
        what = [self.module, number, lo, hi, len(fns), inside(self.patched), inside(self.spins), spans]
        return sha(json.dumps(what).encode())


def load(path):
    """{chunk: record}; empty when there is none that can be read."""
    try:
        got = json.loads(Path(path).read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def standing(record, entry, path, keep):
    """Whether the chunk at path need not be emitted. With only its object to stand for it, the text of another version
    that was there is removed: nobody may compile it in this one's name."""
    if not record or record['entry'] != entry:
        return False
    try:
        if sha(path.read_bytes()) == record['c']:
            return True
    except OSError:
        pass
    if path.stem not in keep:
        return False
    path.unlink(missing_ok=True)
    return True
