# /// script
# dependencies = ["numpy"]
# ///
"""The worst piece of a picture against another's: the mean error of each square of a grid, and where the largest is.

Why: a picture was taken as good from its mean error, or from our own captures alone, with a leaf, a window or the
water broken: a small fault moves the mean of a whole frame by nothing. vsref.py and dircmp.py say the worst piece and
order by it.

Usage: a module for the tools of this folder (from pieces import worst_piece), not a command.
"""

import numpy as np

COLS, ROWS = 32, 18


def worst_piece(a: np.ndarray, b: np.ndarray) -> tuple[float, tuple[int, int, int, int]]:
    """The largest mean error (0-1) of a square of the grid, and the square: x, y, width, height in a's pixels."""
    d = np.abs(a - b).mean(2)
    ys = np.linspace(0, d.shape[0], min(ROWS, d.shape[0]) + 1).astype(int)
    xs = np.linspace(0, d.shape[1], min(COLS, d.shape[1]) + 1).astype(int)
    sums = np.add.reduceat(np.add.reduceat(d, ys[:-1], 0), xs[:-1], 1)
    means = sums / np.outer(np.diff(ys), np.diff(xs))
    r, c = np.unravel_index(int(means.argmax()), means.shape)
    return float(means[r, c]), (int(xs[c]), int(ys[r]), int(xs[c + 1] - xs[c]), int(ys[r + 1] - ys[r]))
