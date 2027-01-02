# Adapted from LAS Recomp tools/gen.py @ da35b83 (MIT, Copyright (c) 2026 Peiikai).
"""Generate C for the ExeFS modules: function discovery, then parallel emission into chunked C files.

Usage: gen.py --exefs game/exefs [--out build/generated-180] [--jobs N]
              [--modules main,subsdk0,sdk] [--limit N] [--chunk-fns N] [--chunk-bytes B] [--big-fn B]
              [--patches FILE] [--records FILE] [--keep FILE]

--out and --patches default to the dump's version (recomp/versions.py: 1.0.0 writes build/generated with
patches-mkw.txt, 1.8.0 writes build/generated-180 with patches-mkw-180.txt).

Output, under --out:
  layout.h, layout.json        module bases (recomp/layout.py)
  <mod>/<mod>_NNNN.c           one `void f_<addr>(Cpu *c)` per guest function, about --chunk-bytes of C per file
  <mod>/<mod>_table.c          sorted <mod>_fn_addrs[] / <mod>_fn_ptrs[] / <mod>_fn_count for rt_dispatch
  <mod>/manifest.json          chunk list, function count, statistics and timings
  patches.h                    code patch sets for the runtime (recomp/patches.py; no sets without --patches)
  chunks.json                  what each chunk was emitted from (recomp/reuse.py; --records puts it elsewhere): one
                               whose inputs are the same is left as it is

Function discovery runs in this process, vectorised over the module's .text words. Function starts are the module
seeds (.eh_frame_hdr, exported FUNC symbols, RELATIVE relocation targets), every BL target, and code addresses
materialised by ADR or ADRP+ADD (except an ADR that anchors a jump table: one with a `br` in the next 16
instructions, or one an ADD register form uses as its base right after). A function is [start, next start). A direct branch whose target lies outside its
function makes the target a new start, until no new start appears.

Emission runs in worker processes, one chunk per task. Each worker loads the modules itself, lifts one function at a
time and resolves its jump tables (recomp/jumptables.py), so memory per worker does not grow with the module.
Chunks are sized from a per-instruction estimate of the C they produce, so their names and contents only depend on
the input; a chunk whose text did not change is not rewritten and keeps its mtime.
"""
import argparse
import json
import multiprocessing as mp
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'recomp'))

import patches  # noqa: E402
import regs  # noqa: E402
import reuse  # noqa: E402
from emitter import GENERATED_MARKER, Emitter, _sext, chunk_text, fname, header  # noqa: E402
from layout import layout, write as write_layout  # noqa: E402
from lifter import hx  # noqa: E402
from module import Module  # noqa: E402
from versions import detect, gen_dir_for  # noqa: E402  (the dump's version: --out and --patches defaults)

# Estimated bytes of C per instruction, by class, for chunking (estimate_sizes()).
# Least squares over every function of main, subsdk0 and sdk (1.2.1) gives 62 / 75 / 48 bytes per instruction, 38
# per function and 4.5 per instruction of a function with a `br` (switches; the all-label fallback costs about 60
# per instruction but is rare); the median error per function is 7 %.
EST_INT = 62
EST_SIMD = 75
EST_SIMD_LDST = 48
EST_FN = 38          # per function: signature, FN_ENTER, closing brace
EST_BR_LABELS = 10   # per instruction of a function with a `br`: switch cases, or labels if it falls back


# ------------------------------------------------------------------------------------------------ discovery

def discover(mod):
    """Function starts of mod as a sorted int64 array of word indices into mod.words, plus discovery statistics."""
    w = mod.words
    n = len(w)

    def idx(mask):
        return np.flatnonzero(mask).astype(np.int64)

    seeds = (np.asarray(mod.seeds(), dtype=np.int64) - mod.lo) >> 2

    # B and BL: imm26. BL targets are function starts; B targets join the fixpoint below.
    b_all = idx((w & 0x7C000000) == 0x14000000)
    imm = _sext(w[b_all] & 0x03FFFFFF, 26)
    is_bl = (w[b_all] >> 31).astype(bool)
    bl_tgt = b_all[is_bl] + imm[is_bl]
    br_src, br_tgt = [b_all[~is_bl]], [b_all[~is_bl] + imm[~is_bl]]
    # B.cond (the lifter accepts o1 = 1 too), CBZ/CBNZ: imm19 at bit 5. TBZ/TBNZ: imm14 at bit 5.
    for mask, val, nb in ((0xFE000010, 0x54000000, 19), (0x7E000000, 0x34000000, 19), (0x7E000000, 0x36000000, 14)):
        s = idx((w & mask) == val)
        br_src.append(s)
        br_tgt.append(s + _sext((w[s] >> 5) & ((1 << nb) - 1), nb))
    br_src, br_tgt = np.concatenate(br_src), np.concatenate(br_tgt)
    ok = (br_tgt >= 0) & (br_tgt < n)
    br_src, br_tgt = br_src[ok], br_tgt[ok]

    # ADR: pc + imm21. ADRP: page + (imm21 << 12), then ADD (imm, 64-bit, unshifted) of the same register within
    # 8 instructions. Targets must be aligned and in .text.
    def imm21(s):
        v = w[s]
        return _sext(((v >> 5) & 0x7FFFF) << 2 | ((v >> 29) & 3), 21)

    pc0 = np.int64(mod.lo)
    adr = idx((w & 0x9F000000) == 0x10000000)
    # Clang's jump tables add a table entry to an ADR anchor, the first case block, then `br`. That anchor is not a
    # function (it would split the switch): an ADR with a `br` in the next 16 instructions is not a seed, nor is one
    # whose register is the base of an ADD (shifted or extended register) in the next 4 instructions
    # (`adr xA, L; ldrb wO, [..]; add xA, xA, wO, lsl #2`), however far the scheduler moved the `br`.
    br = idx((w & 0xFFFFFC1F) == 0xD61F0000)
    nxt = np.searchsorted(br, adr)
    has_br = nxt < len(br)
    near = np.zeros(len(adr), dtype=bool)
    near[has_br] = br[nxt[has_br]] - adr[has_br] <= 16
    rd = w[adr] & 31
    for k in range(1, 5):
        x = w[np.minimum(adr + k, n - 1)]
        near |= (((x & 0xFF200000) == 0x8B000000) | ((x & 0xFFE00000) == 0x8B200000)) & (((x >> 5) & 31) == rd)
    adr = adr[~near]
    adr_bytes = pc0 + adr * 4 + imm21(adr)
    is_adrp = (w & 0x9F000000) == 0x90000000
    add = idx((w & 0xFFC00000) == 0x91000000)
    rn = ((w[add] >> 5) & 31).astype(np.int64)
    found = np.full(len(add), -1, dtype=np.int64)
    # An instruction between the two that writes the register (data processing, or a load) ends the search: in
    # `adrp x12, P; add x12, x10, x11; add x12, x12, #0x10` the last add is not P + 0x10. Taken as one, it made a
    # function start in the middle of main+0x35b1c0, whose switch then lost three of its four cases (issue #40: "no
    # function at guest pc main+0x35bdf8").
    dp = ((w & 0x1C000000) == 0x10000000) | ((w & 0x0E000000) == 0x0A000000)
    load = ((w & 0x0A000000) == 0x08000000) & ((w >> 22) & 1 == 1)
    writes = (dp | load) & ~is_adrp
    clobbered = np.zeros(len(add), dtype=bool)
    for k in range(1, 9):
        p = add - k
        cand = (found < 0) & (p >= 0) & ~clobbered
        pc = np.where(cand, p, 0)
        same = (w[pc] & 31).astype(np.int64) == rn
        hit_k = cand & is_adrp[pc] & same
        found[hit_k] = p[hit_k]
        clobbered |= cand & ~hit_k & writes[pc] & same
    hit = found >= 0
    p = found[hit]
    page = ((pc0 + p * 4) & ~np.int64(0xFFF)) + (imm21(p) << 12)
    add_bytes = page + ((w[add[hit]] >> 10) & 0xFFF).astype(np.int64)
    mat = np.concatenate([adr_bytes, add_bytes])
    mat = mat[(mat >= mod.lo) & (mat < mod.hi) & (mat % 4 == 0)]
    mat = (mat - pc0) >> 2

    bl_tgt = bl_tgt[(bl_tgt >= 0) & (bl_tgt < n)]
    starts = np.unique(np.concatenate([seeds, bl_tgt, mat]))
    stats = {'seeds': int(len(seeds)), 'bl_targets': int(len(np.unique(bl_tgt))),
             'materialised_targets': int(len(np.unique(mat))), 'initial_starts': int(len(starts))}

    rounds = 0
    while True:
        rounds += 1
        f = np.searchsorted(starts, br_src, side='right') - 1
        live = f >= 0
        f = np.where(live, f, 0)
        lo = starts[f]
        hi = np.where(f + 1 < len(starts), starts[np.minimum(f + 1, len(starts) - 1)], n)
        out = live & ((br_tgt < lo) | (br_tgt >= hi))
        new = np.setdiff1d(br_tgt[out], starts, assume_unique=False)
        if not len(new):
            break
        starts = np.union1d(starts, new)
    stats['rounds'] = rounds
    stats['functions'] = int(len(starts))
    return starts, stats


def estimate_sizes(mod, starts):
    """Estimated bytes of C per function (for chunking only; the manifest records the real sizes)."""
    w = mod.words
    cost = np.full(len(w), EST_INT, dtype=np.int64)
    cost[(w & 0x0E000000) == 0x0E000000] = EST_SIMD                    # FP/AdvSIMD data processing
    cost[((w & 0x0A000000) == 0x08000000) & (((w >> 26) & 1) == 1)] = EST_SIMD_LDST  # FP/SIMD load/store
    has_br = np.zeros(len(w), dtype=np.int64)
    has_br[np.flatnonzero((w & 0xFFFFFC1F) == 0xD61F0000)] = 1           # BR Xn
    csum = np.concatenate([[0], np.cumsum(cost)])
    bsum = np.concatenate([[0], np.cumsum(has_br)])
    ends = np.append(starts[1:], len(w))
    size = csum[ends] - csum[starts] + EST_FN
    with_br = (bsum[ends] - bsum[starts]) > 0
    size[with_br] += (ends[with_br] - starts[with_br]) * EST_BR_LABELS
    return size


def partition(est, max_fns, max_bytes, big_fn):
    """Contiguous [i0, i1) function ranges: at most max_fns functions and about max_bytes of C each; a function
    estimated above big_fn gets a file of its own so large functions compile in parallel."""
    chunks, i0, size = [], 0, 0
    for i, s in enumerate(est.tolist()):
        if s > big_fn:
            if i > i0:
                chunks.append((i0, i))
            chunks.append((i, i + 1))
            i0, size = i + 1, 0
            continue
        if i > i0 and (i - i0 >= max_fns or size + s > max_bytes):
            chunks.append((i0, i))
            i0, size = i, 0
        size += s
    if len(est) > i0:
        chunks.append((i0, len(est)))
    return chunks


def write_if_changed(path, text):
    """Returns True if the file was written. An unchanged file keeps its mtime, so the build skips it. A changed one
    is written under a temporary name and renamed into place, so a reader never sees it half written."""
    data = text.encode()
    if (nul := data.find(b'\0')) >= 0:
        # Generated C and JSON never hold a NUL: one here was made in this process's memory, before any write
        raise CorruptText(f'{path.name}: the generated text has a NUL byte at {nul} of {len(data)}')
    try:
        if path.stat().st_size == len(data) and path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    for attempt in range(3):  # #434: a chunk with a NUL byte in it reached the compiler; read back, to tell where
        tmp.write_bytes(data)
        back = tmp.read_bytes()
        if back == data:
            break
        diff = next((i for i, (a, b) in enumerate(zip(back, data)) if a != b), min(len(back), len(data)))
        print(f'gen: {path.name} read back differently (attempt {attempt + 1}, {len(back)} of {len(data)} bytes, '
              f'first difference at {diff}, {back.count(0)} NUL): writing again', file=sys.stderr)
    else:
        tmp.unlink(missing_ok=True)
        raise OSError(f'{path.name}: written three times and read back differently (the disk or the memory)')
    try:
        _retry(os.replace, tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return True


class CorruptText(Exception):
    """The text of a chunk had a NUL byte before it was written."""


def _retry(fn, *args):
    """Windows refuses to rewrite or delete a file another process has open or mapped (clang maps its sources, so a
    build running on the output holds them; so can a scanner or an editor). Waits up to 30 s for it."""
    for i in range(120):
        try:
            return fn(*args)
        except OSError as e:
            if i == 119 or isinstance(e, FileNotFoundError):
                raise
            time.sleep(0.25)


# ------------------------------------------------------------------------------------------------ workers

_W = {}  # worker state: 'mods' {name: (path, base)}, 'starts' {name: sorted array}, 'emitters' {name: Emitter}


def _worker_init(mods, starts, table, opts, image=None):
    _W['mods'] = mods
    _W['image'] = image or {}   # {module: [(offset, bytes)]}: enabled code mods (--image)
    _W['starts'] = starts
    _W['patches'] = table
    _W['opts'] = opts   # Emitter keyword arguments
    _W['emitters'] = {}


def _emitter(name):
    e = _W['emitters'].get(name)
    if e is None:
        path, base = _W['mods'][name]
        mod = Module(name, path, base, 'c', _W['image'].get(name, ()))
        e = _W['emitters'][name] = Emitter(mod, set(_W['starts'][name].tolist()),
                                           _W['patches'].for_module(name, base),
                                           spins=_W['patches'].spins_for(name, base),
                                           spanned=_W['patches'].spans_for(name, base), **_W['opts'])
    return e


def _emit_chunk(task):
    """Worker: write one chunk. Returns its statistics."""
    name, number, path, fns = task
    t0 = time.perf_counter()
    e = _emitter(name)
    e.stats.clear()
    e.unsupported.clear()
    error = None
    for attempt in (1, 2):
        text = chunk_text(name, number, e, fns)
        try:
            written, error = write_if_changed(Path(path), text), None
            break
        except CorruptText as ex:  # once more from scratch: memory that flips a byte does not do it twice in the same place
            print(f'gen: {ex}: building the chunk again', file=sys.stderr)
            written, error = False, f'{path}: {ex}'
        except OSError as ex:
            written, error = False, f'{path}: {ex}'
            break
    return {'module': name, 'number': number, 'file': Path(path).name, 'functions': len(fns), 'bytes': len(text),
            'written': written, 'error': error, 'seconds': time.perf_counter() - t0, 'stats': dict(e.stats),
            'unsupported': dict(e.unsupported), **reuse.describe(text.encode())}


# ------------------------------------------------------------------------------------------------ driver

def table_text(name, addrs):
    lines = [header(f'{name} function table'), '#include "cpu.h"\n\n']
    lines += [f'void {fname(a)}(Cpu *c);\n' for a in addrs]
    lines.append(f'\nconst uint64_t {name}_fn_addrs[] = {{\n')
    lines.append(',\n'.join(hx(a) for a in addrs))
    lines.append(f'\n}};\nconst GuestFn {name}_fn_ptrs[] = {{\n')
    lines.append(',\n'.join(fname(a) for a in addrs))
    lines.append(f'\n}};\nconst uint64_t {name}_fn_count = {len(addrs)};\n')
    return ''.join(lines)


def remove_stale(moddir, name, nchunks, errors):
    """Delete chunks an earlier run wrote beyond this run's count, and temporary files an interrupted run left."""
    pat = re.compile(re.escape(name) + r'_(\d{4})\.c')
    removed = 0
    for p in moddir.iterdir():
        m = pat.fullmatch(p.name)
        if (m and int(m.group(1)) >= nchunks) or (p.name.startswith('.') and p.name.endswith('.tmp')):
            try:
                _retry(p.unlink)
                removed += 1
            except OSError as ex:
                errors.append(f'{p}: {ex}')
    return removed


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--exefs', type=Path, required=True)
    ap.add_argument('--out', type=Path, default=None,
                    help='where the C goes (default: the dump\u2019s version: build/generated, build/generated-180)')
    ap.add_argument('--modules', default='', help='comma-separated; default: every module of the ExeFS')
    ap.add_argument('--jobs', type=int, default=os.cpu_count() or 4)
    ap.add_argument('--limit', type=int, default=0, help='emit only the first N functions of each module')
    ap.add_argument('--chunk-fns', type=int, default=3000, help='functions per chunk at most')
    ap.add_argument('--chunk-bytes', type=int, default=3000000, help='estimated bytes of C per chunk')
    ap.add_argument('--big-fn', type=int, default=300000, help='estimated bytes of C from which a function gets '
                                                               'its own chunk')
    ap.add_argument('--patches', type=Path, default=None,
                    help='code patch table (recomp/patches.py; default: the dump\u2019s version)')
    ap.add_argument('--mods', type=Path,
                    help='mods with code patches (<mod>/mod.json "patches", merged into the table; default: '
                         'the mods/ beside --exefs when there is one)')
    ap.add_argument('--reg-locals', type=int, default=regs.LOCALS,
                    help=f'guest registers per function kept in C locals (recomp/regs.py; default {regs.LOCALS}, 0: none)')
    ap.add_argument('--image', type=Path,
                    help='the enabled code mods\' bytes (JSON from tools/prepare/prepare.py), lifted in place')
    ap.add_argument('--no-callee-saved-trust', action='store_true',
                    help='reload X19-X29 and SP after every call too, instead of trusting AAPCS64 (slower; for '
                         'telling a broken callee from a generator bug)')
    ap.add_argument('--records', type=Path, help='the chunks\' records (recomp/reuse.py; default: chunks.json in --out)')
    ap.add_argument('--keep', type=Path, help='chunks (a JSON list) whose C nobody needs if their inputs are the same: '
                                              'their objects are good')
    args = ap.parse_args()
    opts = {'reg_locals': args.reg_locals, 'callee_saved': not args.no_callee_saved_trust}

    t0 = time.perf_counter()
    version = None
    if args.out is None or args.patches is None:
        try:
            version = detect(args.exefs)
        except (FileNotFoundError, ValueError) as e:
            raise SystemExit(f'cannot detect the game version of {args.exefs}: {e}') from None
    if args.out is None:
        args.out = gen_dir_for(version)
        print(f'{version.name}: writing {args.out} with {version.patches.name}', file=sys.stderr)
    if args.patches is None:
        args.patches = version.patches
    mods = layout(args.exefs)
    write_layout(mods, args.out)
    table = patches.load(args.patches, mods)
    bases = {n: b for n, b, _ in mods}
    if args.mods is not None:
        patches.load_mods(table, args.mods, bases)
    elif (args.exefs.parent / 'mods').is_dir():
        patches.load_mods(table, args.exefs.parent / 'mods', bases)
    image = patches.load_image(table, args.image) if args.image else {}
    write_if_changed(args.out / 'patches.h', patches.header_text(table, GENERATED_MARKER, args.patches))
    want = args.modules.split(',') if args.modules else [n for n, _, _ in mods]
    unknown = set(want) - {n for n, _, _ in mods}
    if unknown:
        raise SystemExit(f'not in {args.exefs}: {", ".join(sorted(unknown))}')

    args.records = args.records or args.out / 'chunks.json'
    records, code = reuse.load(args.records), reuse.code_digest()
    keep = set(json.loads(args.keep.read_text())) if args.keep else set()
    paths, starts_abs, info, tasks, entries, kept = {}, {}, {}, [], {}, []
    for name, base, _ in mods:
        if name not in want:
            continue
        t = time.perf_counter()
        path = args.exefs / name
        mod = Module(name, path, base, 'c', image.get(name, ()))
        patches.check(table, mod, name)
        starts, dstats = discover(mod)
        est = estimate_sizes(mod, starts)
        abs_starts = mod.lo + starts * 4
        n = len(starts) if not args.limit else min(args.limit, len(starts))
        ends = np.append(abs_starts[1:], mod.hi)
        chunks = partition(est[:n], args.chunk_fns, args.chunk_bytes, args.big_fn)
        moddir = args.out / name
        moddir.mkdir(parents=True, exist_ok=True)
        inputs = reuse.Inputs(code, mod, path, abs_starts, opts, table.for_module(name, base),
                              table.spins_for(name, base), table.spans_for(name, base))
        for number, (i0, i1) in enumerate(chunks):
            fns = list(zip(abs_starts[i0:i1].tolist(), ends[i0:i1].tolist()))
            p = moddir / f'{name}_{number:04d}.c'
            entries[p.stem] = entry = inputs.entry(number, fns)
            if reuse.standing(records.get(p.stem), entry, p, keep):
                kept.append({**records[p.stem], 'written': False, 'error': None, 'seconds': 0.0})
            else:
                tasks.append((int(est[i0:i1].sum()), (name, number, str(p), fns)))
        paths[name] = (str(path), base)
        starts_abs[name] = abs_starts
        info[name] = {'base': base, 'lo': mod.lo, 'hi': mod.hi, 'emitted': abs_starts[:n].tolist(),
                      'chunks': len(chunks), 'discover': dstats, 'discover_seconds': time.perf_counter() - t,
                      'moddir': moddir}
        print(f'{name}: {dstats["functions"]} functions ({dstats["seeds"]} seeds, {dstats["rounds"]} rounds), '
              f'{len(chunks)} chunks, discovery {time.perf_counter() - t:.1f}s', file=sys.stderr, flush=True)
        del mod

    # Largest chunks first, so the pool does not end on a long tail.
    tasks.sort(key=lambda t: -t[0])
    results = {name: [] for name in info}
    for r in kept:
        results[r['module']].append(r)
    print(f'{len(kept)} of {len(kept) + len(tasks)} chunks kept: their inputs are the same', file=sys.stderr, flush=True)
    done_at, errors = {}, []
    t_emit = time.perf_counter()
    # An executor, not mp.Pool: a Pool replaces a worker that died (killed, out of memory, a crash in numpy) and waits
    # for its lost chunk forever; setup sat at 0 % CPU with only the two-minute stack dumps in its log (#506). The
    # executor raises BrokenProcessPool, and generate fails with its error instead.
    ctx = mp.get_context('spawn')
    with ProcessPoolExecutor(max(1, min(args.jobs, len(tasks))), mp_context=ctx, initializer=_worker_init,
                             initargs=(paths, starts_abs, table, opts, image)) as pool:
        futures = [pool.submit(_emit_chunk, t) for _, t in tasks]
        try:
            for i, r in enumerate(f.result() for f in as_completed(futures)):
                results[r['module']].append(r)
                if r['error']:
                    errors.append(r['error'])
                done_at[r['module']] = time.perf_counter() - t_emit
                if (i + 1) % 200 == 0 or i + 1 == len(tasks):
                    print(f'emitted {i + 1}/{len(tasks)} chunks, {time.perf_counter() - t_emit:.0f}s',
                          file=sys.stderr, flush=True)
        except BrokenProcessPool as e:
            for f in futures:
                f.cancel()
            done = sum(len(rs) for rs in results.values())
            raise SystemExit(f'a generate worker process ended without its result (killed, out of memory or crashed; '
                             f'{done} of {len(tasks)} chunks done): {e}') from None

    records = {}
    for name, d in info.items():
        rs = sorted(results[name], key=lambda r: r['number'])
        for r in rs:
            stem = Path(r['file']).stem
            records[stem] = {**{k: v for k, v in r.items() if k not in ('written', 'error', 'seconds')},
                             'entry': entries[stem]}
        moddir = d['moddir']
        stats, unsupported = Counter(), Counter()
        for r in rs:
            stats.update(r['stats'])
            unsupported.update(r['unsupported'])
        t = time.perf_counter()
        text = table_text(name, d['emitted'])
        table_written = write_if_changed(moddir / f'{name}_table.c', text)
        records[f'{name}_table'] = {'entry': '', **reuse.describe(text.encode())}
        removed = remove_stale(moddir, name, d['chunks'], errors)
        manifest = {
            'module': name,
            'marker': GENERATED_MARKER,
            'base': f'{d["base"]:#x}',
            'text': [f'{d["lo"]:#x}', f'{d["hi"]:#x}'],
            'function_count': len(d['emitted']),
            'chunks': [r['file'] for r in rs],
            'table': f'{name}_table.c',
            'chunk_info': [{'file': r['file'], 'functions': r['functions'], 'bytes': r['bytes'],
                            'seconds': round(r['seconds'], 2)} for r in rs],
            'stats': {
                **d['discover'],
                'emitted_functions': stats['functions'],
                'instructions': stats['instructions'],
                'jump_tables': stats['jump_tables'],
                'jump_table_targets': stats['jump_table_targets'],
                'all_label_fallbacks': stats['all_label_fallbacks'],
                'br_dispatch': stats['br_dispatch'],
                'traps': stats['traps'],
                'patched_sites': stats['patched_sites'],
                'local_flag_functions': stats['local_flag_functions'],
                'flag_reads_direct': stats['flag_reads_direct'],
                'flag_reads_packed': stats['flag_reads_packed'],
                'flag_entry_functions': stats['flag_entry_functions'],
                'flag_entry_reads': stats['flag_entry_reads'],
                'flag_reads_after_call': stats['flag_reads_after_call'],
                'flag_publishing_exits': stats['flag_publishing_exits'],
                'spin_gates': stats['spin_gates'],
                'loop_barriers': stats['loop_barriers'],
                'unsupported': stats['unsupported'],
                'external_branches': stats['external_branches'],
                'external_calls': stats['external_calls'],
                'c_bytes': sum(r['bytes'] for r in rs),
                'largest_chunk_bytes': max((r['bytes'] for r in rs), default=0),
                'chunks_written': sum(r['written'] for r in rs) + table_written,
                'stale_chunks_removed': removed,
            },
            'unsupported_census': dict(unsupported.most_common(50)),
            'timings': {
                'discover_s': round(d['discover_seconds'], 2),
                'emit_wall_s': round(done_at.get(name, 0.0), 2),
                'emit_worker_s': round(sum(r['seconds'] for r in rs), 2),
                'table_s': round(time.perf_counter() - t, 2),
            },
        }
        write_if_changed(moddir / 'manifest.json', json.dumps(manifest, indent=1) + '\n')
        s = manifest['stats']
        print(f'{name}: {s["emitted_functions"]} functions, {len(rs)} chunks, {s["c_bytes"] / 1e6:.0f} MB of C, '
              f'{s["jump_tables"]} jump tables, {s["all_label_fallbacks"]} all-label fallbacks, '
              f'{s["br_dispatch"]} br via dispatch, {s["traps"]} traps ({s["unsupported"]} unsupported)',
              file=sys.stderr)
    print(f'total {time.perf_counter() - t0:.0f}s', file=sys.stderr)
    if errors:
        print(f'{len(errors)} files could not be written or removed (held open by another process?):',
              file=sys.stderr)
        for e in errors:
            print(f'  {e}', file=sys.stderr)
        return 1
    write_if_changed(args.records, json.dumps(records))
    return 0


if __name__ == '__main__':
    sys.exit(main())
