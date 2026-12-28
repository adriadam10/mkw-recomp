"""Page marks of the lifted stores, merged for recomp/gen.py.

Every store of the lifted code sets the mark byte of each 4 KiB page it writes (runtime/cpu/cpu.h RT_MARK), and it
marks its first and its last byte, as it may cross a page: six host instructions after a store of one. The game code's
time is not in what it computes but in what it waits for: 0.65 instructions per cycle, 42 L1 instruction cache misses
per 1000 instructions, the store queue full 15 % of the cycles (MKW 1.0.0, a two-player race, Ryzen 5 5600X,
27/12/2026). The marks were a third of its instructions and more than half of its stores. So:

- A store through SP, or through X29 where the function keeps it as its frame pointer, marks nothing. It writes the stack of a guest thread, which the GPU never reads; the write
  tracking is asked about GPU memory only (MKW_PAGE_MARKS=check reports a page of it written without a mark).
- The stores through one base register in a row of plain instructions share the marks of their lowest and highest byte,
  set right after the last of them. Both cover every page between: the row spans less than a page.

A row ends at whatever lets another thread, or the runtime, look: a call, an SVC, a branch, a label, a barrier, an
atomic or a store-release. Up to there the guest's own memory order promises no other thread that the stores are
visible, so none can have been told of them, and a mark still always follows its store (cpu.h).
"""
import re

PAGE = 0x1000
STORE = re.compile(r'\bST(8|16|32|64|128)\(ea(?: \+ (\d+))?, ')
BLOCK = re.compile(r'\{ uint64_t ea = ([^;]*); (.*) \}')
BASE = re.compile(r'(c->x\[\d+\]|c->sp)(?: ([+-]) (0x[0-9a-f]+|\d+)(?:ull)?)?')
WRITE = re.compile(r'(c->x\[\d+\]|c->sp)\s*=(?!=)')
# What a row of stores may run through: moves and arithmetic, plain loads and stores. Anything else that touches
# memory other threads see in order (ldx/stx, lda/stl, __atomic, fences, DC ZVA's memset) or enters the runtime ends it.
ENDS = re.compile(r'\b(?:rt_|__atomic|__asm__|atomic_|ldx|stx|ldxp|stxp|lda|stl|ldar|stlr|memset|RT_MARK|sl_st)|excl_|c->thread')
SP, FP = 'c->sp', 'c->x[29]'
FRAME = re.compile(r'c->x\[29\] = \(uint64_t\)\(c->sp \+ 0x[0-9a-f]+ull\);')
RESTORE = re.compile(r'\{ uint64_t ea = c->sp\b.*\}')


def _frame_pointer(codes):
    """Whether X29 is the function's frame pointer throughout: set from SP, and otherwise only loaded back."""
    sets = [c for c in codes if c and FP + ' =' in c]
    return (any(FRAME.fullmatch(c) for c in sets) and all(FRAME.fullmatch(c) or RESTORE.fullmatch(c) for c in sets))


class _Row:
    __slots__ = ('last', 'lo', 'hi', 'at')

    def __init__(self, last, lo, hi, at):
        self.last = last   # index of the row's last store so far
        self.lo, self.hi = lo, hi   # bytes written, relative to the base register's value at the row's start
        self.at = at       # that last store's ea, relative to the same


def _store(code):
    """(base register or None, offset of ea, [(offset, size)] of its stores) of a lifted store, or None."""
    m = BLOCK.fullmatch(code)
    if not m:
        return None
    parts = [(int(s.group(2) or 0), int(s.group(1)) // 8) for s in STORE.finditer(m.group(2))]
    if not parts:
        return None
    b = BASE.fullmatch(m.group(1))
    if not b:
        return None, 0, parts
    off = int(b.group(3), 0) if b.group(3) else 0
    return b.group(1), -off if b.group(2) == '-' else off, parts


def _unmarked(code):
    return STORE.sub(lambda m: 'U' + m.group(0), code)


def _with_marks(code, lo, hi):
    """code with its stores unmarked and the pages of bytes [lo, hi) from its ea marked after the last of them."""
    # before the writeback, which follows the last store and may write the register ea came from
    start = [m.start() for m in STORE.finditer(code)][-1]
    depth, end = 0, code.index('(', start)
    while True:
        depth += (code[end] == '(') - (code[end] == ')')
        end += 1
        if depth == 0:
            break
    end += 1   # past the ';'
    ea = (lambda n: f'ea + {n}' if n > 0 else f'ea - {-n}' if n else 'ea')
    return f'{_unmarked(code[:end])} RT_MARK({ea(lo)}); RT_MARK({ea(hi - 1)});{code[end:]}'


def plan(codes, breaks):
    """codes[i]: instruction i's lifted C if it is a plain instruction, None if it transfers control; breaks: the
    indices a row may not run into (labels, patched sites, the bounds of a switched span). Returns {index: new C}."""
    stack = (SP, FP) if _frame_pointer(codes) else (SP,)
    out, rows, delta = {}, {}, {}   # rows: open rows by base register; delta: its change since the row's start

    def close(reg):
        row = rows.pop(reg, None)
        delta.pop(reg, None)
        if row:
            out[row.last] = _with_marks(codes[row.last], row.lo - row.at, row.hi - row.at)

    def close_all():
        for reg in list(rows):
            close(reg)

    for i, code in enumerate(codes):
        if code is None or i in breaks:
            close_all()
        if code is None:
            continue
        st = _store(code) if 'ST' in code else None
        if st is None:
            if ENDS.search(code):
                close_all()
            else:
                for reg in WRITE.findall(code):
                    close(reg)
            continue
        reg, off, parts = st
        lo, hi = min(o for o, _ in parts), max(o + n for o, n in parts)
        written = WRITE.findall(code)
        if reg in stack:
            out[i] = _unmarked(code)
        elif reg is None:
            if len(parts) > 1:
                out[i] = _with_marks(code, lo, hi)
        else:
            row = rows.get(reg)
            at = off + delta.get(reg, 0)
            if row and max(row.hi, at + hi) - min(row.lo, at + lo) > PAGE:
                close(reg)
                row, at = None, off
            if row:
                out[row.last] = _unmarked(codes[row.last])
                row.last, row.at = i, at
                row.lo, row.hi = min(row.lo, at + lo), max(row.hi, at + hi)
            else:
                rows[reg] = _Row(i, at + lo, at + hi, at)
                delta[reg] = 0
        # A writeback moves the base by a constant: the row goes on from there. A store writes no other register.
        for w in written:
            if w == reg and w in rows:
                step = _step(code, w, off)
                if step is None:
                    close(w)
                else:
                    delta[w] += step
            else:
                close(w)
    close_all()
    return out


def _step(code, reg, off):
    """How far the writeback of a lifted store moves its base register, or None if not by a constant."""
    m = re.search(re.escape(reg) + r' = (ea|' + re.escape(reg) + r')(?: ([+-]) (\d+))?; \}$', code)
    if not m:
        return None
    n = int(m.group(3) or 0)
    n = -n if m.group(2) == '-' else n
    return n + off if m.group(1) == 'ea' else n
