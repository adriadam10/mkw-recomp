# /// script
# dependencies = ["numpy", "pillow"]
# ///
"""A player's clip searched for what is drawn or missing in one frame only, with the camera moving, in each view of a
split screen.

Why: pops.py compares a block with the same block of the frames beside it, which fits our thumbnails; in a clip of a race
everything moves, and 2,194 frames of #1535's were passed as clean while two of them had lost every tree of one view.
Here a cell counts if nothing like it stands in the cells around it in the frame before nor in the one after, and those
two do agree. Coins, explosions and a kart close to the camera come up too: the sheet tells them apart.

Usage: uv run tools/imagen/clip_pops.py CLIP [--views 1|2|4] [--top N] [--sheet OUT.jpg]
  Prints the N frames (20) with the most such cells: % of the view, seconds, view (1 first). Only the upper part of each
  view is looked at (the scenery; the karts and the HUD are below). --sheet: one row per frame, the ones before, it, after.
  Needs ffmpeg and ffprobe.
"""

import argparse
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

W, H = 96, 54  # cells of the whole picture
PART = 10.0  # seconds a worker takes
FAR = 30  # of 255: a cell unlike another


def far(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """How far each cell of a is from the nearest of the 3x3 around it in b."""
    h, w, _ = a.shape
    p = np.pad(b, ((1, 1), (1, 1), (0, 0)), mode="edge")
    return np.min(
        [np.abs(a - p[1 + y : 1 + y + h, 1 + x : 1 + x + w]).max(2) for y in (-1, 0, 1) for x in (-1, 0, 1)], 0
    )


def view_boxes(views: int) -> list[tuple[slice, slice]]:
    """The scenery of each view, in cells: two stand side by side, four in a square."""
    cols, rows = (1 if views == 1 else 2), (2 if views == 4 else 1)
    w, h = W // cols, H // rows
    return [
        (slice(r * h + h // 9, r * h + h * 5 // 9), slice(c * w, c * w + w)) for r in range(rows) for c in range(cols)
    ]


def pops(f: np.ndarray, views: int) -> list[tuple[float, int, int]]:
    """(% of the view, frame, view) of every frame but the first and the last."""
    f = f.astype(np.int16)
    out = []
    for i in range(1, len(f) - 1):
        s = np.minimum(far(f[i], f[i - 1]), far(f[i], f[i + 1])) - far(f[i - 1], f[i + 1])
        out += [(float((s[box] > FAR).mean() * 100), i, v + 1) for v, box in enumerate(view_boxes(views))]
    return out


def frames(clip: Path, start: float, seconds: float, w: int, h: int) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "fatal", "-threads", "2", "-ss", f"{start:.4f}", "-t", f"{seconds:.4f}", "-i", str(clip), "-fps_mode",
           "passthrough", "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]  # fmt: skip
    raw = subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


def part(job: tuple[Path, float, float, int]) -> list[tuple[float, float, int]]:
    clip, start, rate, views = job
    got = pops(frames(clip, start, PART + 2 / rate, W, H), views)  # two frames over: the next part's first two
    return [(share, start + i / rate, v) for share, i, v in got]


def probe(clip: Path) -> tuple[float, float]:
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate:format=duration", "-of",
           "default=nw=1:nk=1", str(clip)]  # fmt: skip
    rate, seconds = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.split()[:2]
    n, d = map(int, rate.split("/"))
    return n / d, float(seconds)


def sheet(clip: Path, rows: list[tuple[float, float, int]], rate: float, out: Path) -> None:
    from PIL import Image  # only the sheet needs it

    w, h = 640, 360
    im = Image.new("RGB", (3 * w, h * len(rows)))
    for y, (_, t, _) in enumerate(rows):
        for x, f in enumerate(frames(clip, max(0.0, t - 1.5 / rate), 3 / rate, w, h)[:3]):
            im.paste(Image.fromarray(f), (x * w, y * h))
    im.save(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("clip", type=Path)
    p.add_argument("--views", type=int, choices=(1, 2, 4), default=1)
    p.add_argument("--top", type=int, default=20)
    p.add_argument("--sheet", type=Path)
    a = p.parse_args()
    rate, seconds = probe(a.clip)
    jobs = [(a.clip, k * PART, rate, a.views) for k in range(int(seconds // PART) + 1)]
    with ProcessPoolExecutor(6) as ex:
        rows = sorted((r for got in ex.map(part, jobs) for r in got), reverse=True)[: a.top]
    for share, t, v in rows:
        print(f"{share:5.1f} %  {t:7.2f} s  view {v}")
    if a.sheet and rows:
        sheet(a.clip, rows, rate, a.sheet)


if __name__ == "__main__":
    main()
