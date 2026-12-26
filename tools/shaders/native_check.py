"""The C translator against the Python one: the same GLSL, compute form and reflection for every extracted program.

Why: the setup translates with the C one (sm86/native) and every rule is written and tested in the Python one, so a
change of either is not finished until both give the same text for the whole copy (~2 min, no glslc).

Usage: uv run tools/shaders/native_check.py [--shaders build/shaders] [--native LIB] [--sample N] [--jobs N]
Prints the time each took and the first difference of the first programs that differ; exit 1 when any does.
"""

import argparse
import csv
import difflib
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/shaders"), str(ROOT / "sm86/native")]

import native_build  # noqa: E402
import translate  # noqa: E402
from extract import mesh_primitive_header, trim  # noqa: E402

SHOWN = 5


def outcome(call: partial) -> tuple[list[str], float]:
    """The lines a translation gives (or its refusal) and its seconds of CPU."""
    t0 = time.process_time()
    try:
        src, refl, compute = call()
        lines = [*src.split("\n"), json.dumps(refl), *(compute or "").split("\n")]
    except (translate.glsl.Unsupported, translate.NativeUnsupported) as e:
        lines = [f"unsupported: {e}"]
    except (KeyError, ValueError, IndexError) as e:  # as translate_one: the C one names no exception
        lines = [f"unsupported: {type(e).__name__}"]
    return lines, time.process_time() - t0


def one(shaders: Path, job: tuple[str, str]) -> tuple[str, str, float, float]:
    """(sha1, the first difference or "", seconds of the Python one, seconds of the C one)."""
    sha, stage = job
    blob, ctl = (shaders / f"{sha}.code").read_bytes(), (shaders / f"{sha}.ctl").read_bytes()
    c1, gsph = shaders / f"{sha}.c1", shaders / f"{sha}.gsph"
    given = (c1.read_bytes() if c1.exists() else b"",
             gsph.read_bytes() if ctl[0x56] == 7 and gsph.exists() else mesh_primitive_header(ctl, blob))  # fmt: skip
    code = trim(blob, stage)
    py, tp = outcome(partial(translate.python_source, stage, code, ctl, *given))
    c, tc = outcome(partial(translate._native.translate, code, ctl, stage, *given))
    if py == c or (py[0].startswith("unsupported") and c[0].startswith("unsupported")):
        return sha, "", tp, tc
    diff = [ln[:300] for ln in difflib.unified_diff(py, c, "python", "c", lineterm="", n=0)][3:9]
    return sha, "\n  ".join([f"{stage}:", *diff]), tp, tc


def init(native: Path) -> None:
    translate._dec, translate._native = translate.Decoder(translate.SPEC), translate.Translator(native)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--shaders", type=Path, default=ROOT / "build/shaders")
    ap.add_argument("--native", type=Path, help="the library (default: built from sm86/native)")
    ap.add_argument("--sample", type=int, default=0, help="only N programs spread over the list")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    args = ap.parse_args()
    native = args.native or native_build.library([os.environ.get("CC", "cc")], ROOT / "build/sm86/native")
    with (args.shaders / "index.csv").open() as f:
        jobs = [(r["sha1"], r["stage"]) for r in csv.DictReader(f)]
    if args.sample:
        jobs = jobs[:: max(1, len(jobs) // args.sample)]
    with ProcessPoolExecutor(args.jobs, initializer=init, initargs=(native,)) as pool:
        res = list(pool.map(partial(one, args.shaders), jobs, chunksize=16))
    bad = [(sha, diff) for sha, diff, _, _ in res if diff]
    for sha, diff in bad[:SHOWN]:
        print(sha, diff)
    print(f"{len(res)} programs, {len(bad)} differ; Python {sum(r[2] for r in res):.1f} s of CPU, "
          f"C {sum(r[3] for r in res):.1f} s")  # fmt: skip
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
