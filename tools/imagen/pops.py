# /// script
# dependencies = ["numpy", "pillow"]
# ///
"""Isolated single-frame pops in flight thumbnails: something drawn or missing for one frame only (the flickering
trees, 06/11/2026; looking at it by eye missed and invented cases). Per 10x10 block, frame k is far from both
neighbours while they agree; an event is a frame with at least MIN such blocks (under 250: not a cut) whose neighbours
have under a quarter as many (a moving object pops every frame, a flicker once). Validated by hand on arb2/arb6: trees,
a cactus and a bus that vanishes.
Usage: uv run tools/imagen/pops.py DIR... [--min N] [--sheet OUT.png]  ->  dump, frame, blocks, bounding box
(thumbnail pixels); totals. --sheet: one row per event, frames k-1, k, k+1, to tell a flicker from an animation.
--ab build/run/NAME.frames.tsv: pops and frames in the A and in the B blocks of an MKW_AB run, by its `ab` column.
Only frames whose neighbours are both in the dump count: the runner leaves one thumbnail a second of a clean run unless
it was started with MKW_FLIGHT_THUMBS=1, and those are no neighbours (02/01/2027: four false pops in 50 frames)."""

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runner"))
from abstat import read_rows  # noqa: E402

B = 10


def events(d: Path, mn: int) -> tuple[set[int], list[tuple[int, str]]]:
    """The frames that could be judged (both neighbours there) and the pops among them."""
    ps = sorted(d.glob("f*.png"))
    nr = [int(p.stem[1:]) for p in ps]
    judged = {nr[k] for k in range(2, len(ps) - 2) if nr[k + 2] - nr[k - 2] == 4}
    if not judged:
        return judged, []

    def block_means(p: Path) -> np.ndarray:
        f = np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)
        h, w, _ = f.shape
        return f[: h // B * B, : w // B * B].reshape(h // B, B, w // B, B, 3).mean(axis=(1, 3))

    # only the block means are kept: the whole frames took ~415 MB per 600-frame dump
    blk = np.stack([block_means(p) for p in ps])
    n = len(ps)
    h, w = blk.shape[1] * B, blk.shape[2] * B
    pops = np.zeros((n, h // B, w // B), bool)
    for k in range(1, n - 1):
        a, b, c = blk[k - 1], blk[k], blk[k + 1]
        pops[k] = (np.abs(b - (a + c) / 2).max(-1) > 25) & (np.abs(a - c).max(-1) < 10)
    cnt = pops.sum(axis=(1, 2))
    out = []
    for k in range(2, n - 2):
        if nr[k] in judged and mn <= cnt[k] < 250 and cnt[k - 1] < cnt[k] / 4 and cnt[k + 1] < cnt[k] / 4:
            ys, xs = np.nonzero(pops[k])
            box = f"x{xs.min() * B}-{xs.max() * B + B} y{ys.min() * B}-{ys.max() * B + B}"
            out.append((nr[k], f"{ps[k].stem[1:].lstrip('0')} {int(cnt[k])} {box}"))
    return judged, out


def ab_blocks(a: argparse.Namespace, found: list[set[int]], rows: list[tuple[Path, int]]) -> None:
    side = {int(r["frame"]): int(r["ab"]) for r in read_rows(a.ab) if r["ab_block"] >= 0}
    seen = set().union(*found)
    for k, name in ((1, "B (on)"), (0, "A (off)")):
        pops = sorted({f for _, f in rows if side.get(f) == k})
        print(f"{name}: {len(pops)} pops in {sum(side.get(f) == k for f in seen)} race frames {pops}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+", type=Path, help="flight dumps (folders of f*.png) or folders of them")
    ap.add_argument("--min", type=int, default=12)
    ap.add_argument("--sheet", type=Path)
    ap.add_argument("--ab", type=Path, help="the run's frames.tsv")
    a = ap.parse_args()
    dumps = [
        p for d in a.dirs for p in ([d] if any(d.glob("f*.png")) else sorted(x for x in d.iterdir() if x.is_dir()))
    ]
    frames = total = 0
    rows = []
    # one process per dump: 7 dumps of 600 frames took 15 s in one core (08/11/2026)
    with ProcessPoolExecutor() as pool:
        found = list(pool.map(partial(events, mn=a.min), dumps))
    for d, (n, ev) in zip(dumps, found):
        frames, total = frames + len(n), total + len(ev)
        for f, e in ev:
            print(d.name, e)
            rows.append((d, f))
    print(f"{total} pops in {frames} frames with both neighbours, of {len(dumps)} dumps")
    if a.ab:
        ab_blocks(a, [n for n, _ in found], rows)
    if a.sheet and rows:
        w, h = Image.open(next(rows[0][0].glob("f*.png"))).size
        sheet = Image.new("RGB", (3 * w, len(rows) * (h + 12)), "white")
        for i, (d, f) in enumerate(rows):
            for j in range(3):
                sheet.paste(Image.open(d / f"f{f + j - 1:06d}.png").convert("RGB"), (j * w, i * (h + 12) + 12))
            ImageDraw.Draw(sheet).text((2, i * (h + 12)), f"{d.name} f{f}", fill="black")
        sheet.save(a.sheet)


if __name__ == "__main__":
    main()
