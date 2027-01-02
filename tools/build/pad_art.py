#!/usr/bin/env python3
"""Draws the controllers of the HDrumble page (runtime/ui/menu/hdrumble_page.cpp) from the drawings pad_*.svg beside it (our own,
no maker's artwork) and writes them as the C data it includes: RGBA pixels, one zstd frame per picture. build.py
--target windows calls it before that file is compiled; the result is made in build/, never committed.

Each SVG is the whole controller, as a viewer shows it. Its shapes with display="none" are the lit parts, named by their
class (grips, triggers, speaker): a part's picture has only the pixels that differ from the controller with that part
lit, and the page draws it on top. The icon is the controller alone, small, with thicker and lighter lines. Only what
these drawings use of SVG is read: path, circle and ellipse, one linear and one radial gradient, a clip path, and the mirroring matrix.

Usage: uv run tools/build/pad_art.py OUT.inc
"""

import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

ART = Path(__file__).resolve().parent
PADS = {"ds": "dualsense", "xb": "xbox", "sw": "switch"}
PARTS = ("grips", "triggers", "speaker")
SIZE, ICON = (690, 480), (184, 128)
# the icon's lines: thin ones vanish at 35 pixels' height
ICON_WIDTH = {4.0: 11.0, 3.5: 8.0, 3.0: 6.0}
ICON_COLOUR = {"#a9a498": "#d0cabd", "#b9b3a6": "#d9d4c8", "#45433f": "#5a5751"}
CURVE = 16   # segments per Bezier curve
NS = "{http://www.w3.org/2000/svg}"

Line = tuple[np.ndarray, bool]   # points, closed


def path_lines(d: str) -> list[Line]:
    """The path's subpaths as polylines."""
    tokens = re.findall(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)", d)
    out: list[Line] = []
    pts: list[np.ndarray] = []
    at = ctrl = np.zeros(2)
    i, cmd = 0, ""

    def take(n: int) -> np.ndarray:
        nonlocal i
        v = np.array([float(t) for t in tokens[i : i + n]])
        i += n
        return v

    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
        rel, c = cmd.islower(), cmd.upper()
        base = at if rel else np.zeros(2)
        if c == "Z":
            out.append((np.array(pts), True))
            at, pts = pts[0], []
            continue
        if c == "M":
            if pts:
                out.append((np.array(pts), False))
            at = base + take(2)
            pts, cmd = [at], "l" if rel else "L"
        elif c in "LHV":
            new = at.copy()
            if c == "L":
                new = base + take(2)
            else:
                new["HV".index(c)] = base["HV".index(c)] + take(1)[0]
            at = new
            pts.append(at)
        elif c in "CSQ":
            v = take({"C": 6, "S": 4, "Q": 4}[c]).reshape(-1, 2) + base
            if c == "S":
                v = np.vstack([2 * at - ctrl, v])
            ctrl = v[-2]
            t = np.linspace(0, 1, CURVE + 1)[1:, None]
            if c == "Q":
                curve = (1 - t) ** 2 * at + 2 * t * (1 - t) * v[0] + t**2 * v[1]
            else:
                curve = (1 - t) ** 3 * at + 3 * t * (1 - t) ** 2 * v[0] + 3 * t**2 * (1 - t) * v[1] + t**3 * v[2]
            pts += list(curve)
            at = v[-1]
        else:
            raise SystemExit(f"pad_art.py: path command {cmd} is not read")
        if c not in "CS":
            ctrl = at
    if pts:
        out.append((np.array(pts), False))
    return out


def shape_lines(el: ET.Element) -> list[Line]:
    tag = el.tag.removeprefix(NS)
    if tag == "path":
        return path_lines(el.attrib["d"])
    if tag not in ("circle", "ellipse"):
        raise SystemExit(f"pad_art.py: <{tag}> is not read")
    rx, ry = (float(el.get(k) or el.attrib["r"]) for k in ("rx", "ry"))
    a = np.linspace(0, 2 * np.pi, 64, endpoint=False)
    return [(np.stack([float(el.attrib["cx"]) + rx * np.cos(a), float(el.attrib["cy"]) + ry * np.sin(a)], 1), True)]


class Canvas:
    """One drawing's pixels: premultiplied RGBA, and each shape's distances kept for the pictures that share it."""

    def __init__(self, svg: ET.Element, size: tuple[int, int]) -> None:
        self.x0, self.y0, w, _ = map(float, svg.attrib["viewBox"].split())
        self.scale, self.size = size[0] / w, size
        self.fields: dict[str, tuple] = {}

    def field(self, el: ET.Element, lines: list[Line], margin: float) -> tuple:
        """(rows, columns, distance to the outline in pixels, inside), over the shape's box only. A distance over the
        margin may be any larger one, infinity too: nothing is painted there, and each segment only looks that near."""
        key = f"{el.get('d') or sorted(el.attrib.items())}{el.get('transform')}{margin}"
        if key in self.fields:
            return self.fields[key]
        px = [((p - (self.x0, self.y0)) * self.scale, closed) for p, closed in lines]
        every = np.vstack([p for p, _ in px])
        lo = np.maximum(np.floor(every.min(0) - margin), 0).astype(int)
        hi = np.minimum(np.ceil(every.max(0) + margin), self.size).astype(int)
        rows, cols = slice(lo[1], hi[1]), slice(lo[0], hi[0])
        ys, xs = (np.arange(lo[i], hi[i], dtype=np.float32) + 0.5 for i in (1, 0))
        dist = np.full((len(ys), len(xs)), np.inf, np.float32)
        winding = np.zeros(dist.shape, np.int16)
        for p, closed in px:
            ends = np.roll(p, -1, 0) if closed else p[1:]
            for (ax, ay), (bx, by) in zip(p.astype(np.float32), ends.astype(np.float32)):
                dx, dy = bx - ax, by - ay
                if dx == 0 and dy == 0:
                    continue
                near = (slice(*np.searchsorted(ys, (min(ay, by) - margin, max(ay, by) + margin))),
                        slice(*np.searchsorted(xs, (min(ax, bx) - margin, max(ax, bx) + margin))))  # fmt: skip
                y, x = ys[near[0], None], xs[near[1]]
                t = np.clip(((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy), 0, 1)
                np.minimum(dist[near], (x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2, out=dist[near])
                if closed:   # a ray to the left crosses it on the rows between its ends only
                    across = slice(*np.searchsorted(ys, (min(ay, by), max(ay, by))))
                    left = dx * (ys[across, None] - ay) - dy * (xs - ax) > 0
                    winding[across] += left if by > ay else -(~left).astype(np.int16)
        self.fields[key] = (rows, cols, np.sqrt(dist), winding != 0)
        return self.fields[key]


def rgb(colour: str) -> np.ndarray:
    return np.array([int(colour[i : i + 2], 16) for i in (1, 3, 5)], np.float32) / 255


def draw(svg: ET.Element, canvas: Canvas, lit: str = "", icon: bool = False) -> np.ndarray:
    """The controller with one part lit ("" none): straight RGBA bytes."""
    w, h = canvas.size
    out = np.zeros((h, w, 4), np.float32)
    ids = {el.attrib["id"]: el for el in svg.iter() if "id" in el.attrib}

    def colour(c: str) -> np.ndarray:
        return rgb(ICON_COLOUR.get(c, c) if icon else c)

    def over(rows: slice, cols: slice, paint: np.ndarray, alpha: np.ndarray) -> None:
        part = out[rows, cols]
        part *= 1 - alpha[..., None]
        part[..., :3] += paint * alpha[..., None]
        part[..., 3] += alpha

    def coverage(dist: np.ndarray, inside: np.ndarray) -> np.ndarray:
        return np.clip(0.5 + np.where(inside, dist, -dist), 0, 1)

    for el in svg:
        if el.tag == f"{NS}defs" or (el.get("display") == "none" and el.get("class") != lit):
            continue
        lines = shape_lines(el)
        if "transform" in el.attrib:
            a, b, c, d, e, f = map(float, re.findall(r"-?[\d.]+", el.attrib["transform"]))
            lines = [(p @ np.array([[a, b], [c, d]]) + (e, f), closed) for p, closed in lines]
        width = float(el.get("stroke-width", 0))
        width = (ICON_WIDTH.get(width, width) if icon else width) * canvas.scale
        rows, cols, dist, inside = canvas.field(el, lines, width / 2 + 1)
        fill = el.get("fill", "none")
        if fill != "none":
            alpha = coverage(dist, inside)
            paint = np.zeros((*alpha.shape, 3), np.float32)
            if fill.startswith("url"):
                grad = ids[fill[5:-1]]
                box = np.vstack([p for p, _ in lines])
                lo, span = box.min(0), np.ptp(box, 0)
                y, x = np.mgrid[rows, cols] + 0.5
                u, v = (x / canvas.scale + canvas.x0 - lo[0]) / span[0], (y / canvas.scale + canvas.y0 - lo[1]) / span[1]
                t = np.hypot(u - 0.5, v - 0.5) * 2 if grad.tag == f"{NS}radialGradient" else v   # the linear one is vertical
                at = [float(s.attrib["offset"]) for s in grad]
                stops = np.array([[*colour(s.attrib["stop-color"]), float(s.get("stop-opacity", 1))] for s in grad])
                for i in range(3):
                    paint[..., i] = np.interp(t, at, stops[:, i])
                alpha = alpha * np.interp(t, at, stops[:, 3]).astype(np.float32)
            else:
                paint[:] = colour(fill)
            if "clip-path" in el.attrib:
                clip = ids[el.attrib["clip-path"][5:-1]][0]
                c_rows, c_cols, c_dist, c_inside = canvas.field(clip, shape_lines(clip), 1)
                mask = np.zeros((h, w), np.float32)
                mask[c_rows, c_cols] = coverage(c_dist, c_inside)
                alpha = alpha * mask[rows, cols]
            over(rows, cols, paint, alpha)
        if "stroke" in el.attrib:
            over(rows, cols, colour(el.attrib["stroke"]), np.clip(0.5 + width / 2 - dist, 0, 1))
    out[..., :3] /= np.maximum(out[..., 3:], 1e-6)
    out[out[..., 3] <= 0] = 0
    return (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)


def pictures() -> dict[str, np.ndarray]:
    """Name: RGBA rows, in the order the file lists them."""
    out, icons = {}, {}
    for pad, name in PADS.items():
        svg = ET.parse(ART / f"pad_{name}.svg").getroot()
        canvas = Canvas(svg, SIZE)
        base = out[f"{pad}_base"] = draw(svg, canvas)
        classes = {el.get("class") for el in svg}
        for part in (p for p in PARTS if p in classes):
            lit = draw(svg, canvas, part)
            lit[(lit == base).all(-1)] = 0
            out[f"{pad}_{part}"] = lit
        icons[f"{pad}_icon"] = draw(svg, Canvas(svg, ICON), icon=True)
    return out | icons


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    from compression import zstd   # Python 3.14

    data, table = [], []
    for name, px in pictures().items():
        z = zstd.compress(px.tobytes(), 19)
        rows = "\n".join(",".join(map(str, z[i : i + 32])) + "," for i in range(0, len(z), 32))
        data.append(f"static const unsigned char k_{name}[{len(z)}] = {{\n{rows}\n}};\n")
        table.append(f'    {{"hdpad:{name}", k_{name}, sizeof k_{name}, {px.shape[1]}, {px.shape[0]}}},\n')
    out = Path(sys.argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "// Drawn by tools/build/pad_art.py: the HDrumble page's controllers, RGBA rows. Generated, never committed.\n"
        + "".join(data)
        + "static const struct HdPadArt { const char *name; const unsigned char *z; unsigned z_n; unsigned short w, h; } kHdPadArt[] = {\n"
        + "".join(table)
        + "};\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
