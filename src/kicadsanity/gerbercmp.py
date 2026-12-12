"""Two sets of fabrication files, made by different tools, compared as boards.

``outputs_detail`` compares KiCad's files with KiCad's, exactly. A board imported from EasyEDA
has to be proven against the files EasyEDA itself produced: other file names, another drill
format (3.3 digits, no decimal point), its own drill origin, other aperture shapes and text
drawn with other strokes. Here every layer is read as objects - pads (flashes), tracks
(draws), filled areas (regions), holes - each set is lined up on its own (the shift that
lines up most objects), and objects are matched by position and size within a tolerance.

What counts: copper pads and tracks, holes, the outline, paste and mask openings. Filled
areas (pours) and silkscreen are reported but not judged: a pour is refilled by the tool
that writes it, and text is stroked differently by every tool.
"""

from __future__ import annotations

import math
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .outputs_detail import read_gerber

TOLERANCE_MM = 0.005

# layer key -> file name endings (Protel extensions, both tools use them) and X2 functions
# (regular expressions, matched at the start). A file's X2 function wins over its name: KiCad
# names a 4-layer board's bottom Copper,L4,Bot, and its Protel endings for inner layers need
# not be EasyEDA's (.G1/.G2, which write no X2 attributes).
LAYERS = {
    "top copper": ((".gtl",), (r"Copper,L1,Top",)),
    "inner copper 1": ((".g1",), (r"Copper,L2,Inr",)),
    "inner copper 2": ((".g2",), (r"Copper,L3,Inr",)),
    "bottom copper": ((".gbl",), (r"Copper,L\d+,Bot",)),
    "outline": ((".gko", ".gm1"), ("Profile",)),
    "top mask": ((".gts",), ("Soldermask,Top",)),
    "bottom mask": ((".gbs",), ("Soldermask,Bot",)),
    "top paste": ((".gtp",), ("Paste,Top",)),
    "bottom paste": ((".gbp",), ("Paste,Bot",)),
    "top silkscreen": ((".gto",), ("Legend,Top",)),
    "bottom silkscreen": ((".gbo",), ("Legend,Bot",)),
}
JUDGED = ("top copper", "inner copper 1", "inner copper 2", "bottom copper", "outline",
          "top paste", "bottom paste", "top mask", "bottom mask")  # fmt: skip
DRILL_ENDINGS = (".drl", ".xln", ".exc")


# -- reading -------------------------------------------------------------------------------------


def _files(where: Path) -> dict[str, str]:
    """name -> text, from a folder or a zip of fabrication files."""
    out: dict[str, str] = {}
    if where.is_file() and where.suffix.lower() == ".zip":
        with zipfile.ZipFile(where) as z:
            for name in z.namelist():
                if not name.endswith("/"):
                    out[Path(name).name] = z.read(name).decode("utf-8", errors="replace")
    else:
        for f in sorted(where.iterdir()):
            if f.is_file():
                out[f.name] = f.read_text(encoding="utf-8", errors="replace")
    return out


def _function(text: str) -> str:
    m = re.search(r"%TF\.FileFunction,([^*]*)\*%", text)
    return m.group(1) if m else ""


def layers_of(files: dict[str, str]) -> dict[str, str]:
    """layer key -> gerber text. A file that says its function (X2) is placed by it alone; a
    file that does not, by its name."""
    out: dict[str, str] = {}
    for key, (endings, functions) in LAYERS.items():
        for name, text in files.items():
            fn = _function(text)
            if (any(re.match(f, fn) for f in functions) if fn
                    else name.lower().endswith(endings)):  # fmt: skip
                out.setdefault(key, text)
    return out


def read_drills(text: str) -> list[tuple[float, float, float]]:
    """(diameter, x, y) of every hole in an Excellon file - with or without decimal points
    (EasyEDA: ``METRIC,LZ`` and ``;FILE_FORMAT=3:3``, so ``X100000`` is 100.000 mm), with
    coordinates that carry over from the line before (modal), inches or millimetres."""
    tools: dict[str, float] = {}
    holes: list[tuple[float, float, float]] = []
    inches = False
    whole, decimals, zeros = 3, 3, "LZ"
    current = None
    x = y = 0.0
    in_header = True

    def number(s: str) -> float:
        if "." in s:
            v = float(s)
        else:
            sign = -1 if s.startswith("-") else 1
            digits = s.lstrip("+-")
            if zeros == "TZ":  # trailing zeros kept: pad on the left
                digits = digits.rjust(whole + decimals, "0")
            else:  # leading zeros kept (or none omitted): pad on the right
                digits = digits.ljust(whole + decimals, "0")
            v = sign * int(digits) / 10**decimals
        return v * (25.4 if inches else 1)

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r";FILE_FORMAT=(\d+):(\d+)", line)
        if m:
            whole, decimals = int(m.group(1)), int(m.group(2))
            continue
        if line.startswith(("METRIC", "INCH")):
            inches = line.startswith("INCH")
            if ",TZ" in line:
                zeros = "TZ"
            elif ",LZ" in line:
                zeros = "LZ"
            m = re.search(r",(0+)\.(0+)", line)
            if m:
                whole, decimals = len(m.group(1)), len(m.group(2))
            continue
        if line in ("%", "M95"):
            in_header = False
            continue
        m = re.fullmatch(r"T(\d+)C([\d.]+).*", line)
        if m:
            tools[str(int(m.group(1)))] = float(m.group(2)) * (25.4 if inches else 1)
            continue
        m = re.fullmatch(r"T(\d+)", line)
        if m and not in_header or (m and m.group(1) != "0" and str(int(m.group(1))) in tools):
            current = tools.get(str(int(m.group(1))))
            continue
        if current is not None and line[0] in "XY":
            for part in line.split("G85"):  # a slot: a hole at each end
                m = re.match(r"^(?:X([-+]?[\d.]+))?(?:Y([-+]?[\d.]+))?", part)
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        x = number(m.group(1))
                    if m.group(2):
                        y = number(m.group(2))
                    holes.append((round(current, 3), x, y))
    return holes


def _extent(shape: str) -> tuple[float, float] | None:
    """(width, height) of a standard aperture; None for a macro (shape unknown here)."""
    m = re.match(r"^([CROP]),([\d.]+)(?:X([\d.]+))?", shape)
    if not m:
        return None
    a = float(m.group(2))
    b = float(m.group(3)) if m.group(3) and m.group(1) in "RO" else a
    return (round(a, 3), round(b, 3))


@dataclass
class Objects:
    flashes: list[tuple[float, float, tuple | None]] = field(default_factory=list)  # x, y, extent
    draws: list[tuple[float, float, float, float, float | None]] = field(default_factory=list)
    # (area mm2, centre x, centre y, width, height) - the centre of the bounding box
    regions: list[tuple[float, float, float, float, float]] = field(default_factory=list)
    holes: list[tuple[float, float, float]] = field(default_factory=list)  # dia, x, y


# a flash smaller than this is a custom pad's anchor mark, not copper: KiCad flashes a 1 nm
# circle at the anchor of a pad drawn as an outline (U15's corner pads, liquid-sensor)
ANCHOR_MM = 0.01


def objects_of(text: str) -> Objects:
    g = read_gerber(text)
    o = Objects()

    def keep(ext) -> bool:
        return ext is None or max(ext) >= ANCHOR_MM

    for items in g.pads.values():
        for shape, x, y in items:
            if keep(_extent(shape)):
                o.flashes.append((x, y, _extent(shape)))
    for (shape, x, y, _net, _pol), n in g.flashes.items():
        if keep(_extent(shape)):
            o.flashes += [(x / 1000, y / 1000, _extent(shape))] * n
    for (shape, a, b, _arc, _net, _pol), n in g.draws.items():
        ext = _extent(shape)
        width = ext[0] if ext else None
        o.draws += [(a[0] / 1000, a[1] / 1000, b[0] / 1000, b[1] / 1000, width)] * n
    for (_net, _pol, pts), n in g.regions.items():
        xy = [(p[0] / 1000, p[1] / 1000) for p in pts]
        if not xy:
            continue
        area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1], strict=True))) / 2  # noqa: E501
        xs, ys = [p[0] for p in xy], [p[1] for p in xy]
        o.regions += [(area, (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
                       max(xs) - min(xs), max(ys) - min(ys))] * n  # fmt: skip
    return o


# a pad drawn as a flash in one set and as an outline in the other is the same pad when the
# outline's centre is this close to the flash
SAME_PAD_MM = 0.05


def _openings_missing(mine: list, theirs: list) -> list:
    """Centres in ``mine`` with nothing in ``theirs`` within SAME_PAD_MM."""
    return [(x, y) for x, y in mine
            if not any(abs(x - u) <= SAME_PAD_MM and abs(y - v) <= SAME_PAD_MM for u, v in theirs)]  # fmt: skip  # noqa: E501


def _custom_pads(a: list, b: list) -> tuple[list, list, list]:
    """Unmatched flashes of macro shapes (size unknown) on both sides, within SAME_PAD_MM of
    each other: [(distance, (fa, fb))], what is left of a, what is left of b."""
    pairs, left_a, used = [], [], set()
    for fa in a:
        if fa[2] is not None:
            left_a.append(fa)
            continue
        best = None
        for i, fb in enumerate(b):
            if i in used or fb[2] is not None:
                continue
            d = math.dist(fa[:2], fb[:2])
            if d <= SAME_PAD_MM and (best is None or d < best[0]):
                best = (d, i)
        if best is None:
            left_a.append(fa)
        else:
            used.add(best[1])
            pairs.append((best[0], (fa, b[best[1]])))
    return pairs, left_a, [fb for i, fb in enumerate(b) if i not in used]


def _pads_drawn_otherwise(flashes: list, regions: list, shift=(0.0, 0.0)) -> tuple[list, int]:
    """Flashes left unmatched that sit on a small filled area of the other set: the same pad,
    drawn as an outline there. Returns (flashes still unmatched, how many were such pads)."""
    small = [(r[1] + shift[0], r[2] + shift[1]) for r in regions if max(r[3], r[4]) < 6]
    left, found = [], 0
    for f in flashes:
        if any(abs(f[0] - x) <= SAME_PAD_MM and abs(f[1] - y) <= SAME_PAD_MM for x, y in small):
            found += 1
        else:
            left.append(f)
    return left, found


# -- pours: filled areas in file order, with their polarity ---------------------------------------
#
# EasyEDA draws a pour as filled areas and then clear-polarity areas cut out of them (the
# clearance round other nets' pads and tracks); KiCad draws the finished fill. The two can only
# be compared once each set's areas are painted in order. Seen for real (robot-proto-a,
# 2026-11-15): KiCad's EasyEDA importer kept the filled areas and dropped the cut-outs, so the
# imported pour ran over other nets' pads - shorts on the made board - while every pad and track
# still matched.

POUR_CELL_MM = 0.05


def regions_in_order(text: str) -> list[tuple[bool, list[list[tuple[float, float]]]]]:
    """(dark?, contours in mm) for every filled area, in file order. Arcs inside an area are
    taken as straight lines between their ends (pours are polygons in both tools)."""
    scale, dark, out = 1e-6, True, []
    contours: list[list[tuple[float, float]]] | None = None
    x = y = 0.0
    for m in re.finditer(r"%([^%]*)%|([^*%]*)\*", text):
        if m.group(1) is not None:
            body = m.group(1).rstrip("*")
            fs = re.match(r"FSLAX(\d)(\d)Y\d\d", body)
            if fs:
                scale = 10 ** -int(fs.group(2)) * (25.4 if "MOIN" in text[:2000] else 1)
            elif body.startswith("LP"):
                dark = body[2:3] == "D"
            continue
        cmd = m.group(2).strip()
        if cmd == "G36":
            contours = []
            continue
        if cmd == "G37":
            if contours:
                out.append((dark, [c for c in contours if len(c) >= 3]))
            contours = None
            continue
        c = re.search(r"(?:X(-?\d+))?(?:Y(-?\d+))?(?:I-?\d+)?(?:J-?\d+)?D0([123])$", cmd)
        if not c or (c.group(1) is None and c.group(2) is None):
            continue
        x = int(c.group(1)) * scale if c.group(1) is not None else x
        y = int(c.group(2)) * scale if c.group(2) is not None else y
        if contours is not None:
            if c.group(3) == "2" or not contours:
                contours.append([(x, y)])
            else:
                contours[-1].append((x, y))
    return out


def _paint(grid: list[bytearray], x0: float, y0: float, contour, value: int) -> None:
    """Fill one closed contour (even-odd) into ``grid`` at cell centres."""
    rows, cols = len(grid), len(grid[0])
    pts = [((px - x0) / POUR_CELL_MM, (py - y0) / POUR_CELL_MM) for px, py in contour]
    edges = list(zip(pts, pts[1:] + pts[:1], strict=True))
    ys = [p[1] for p in pts]
    lo, hi = max(0, int(min(ys))), min(rows - 1, int(max(ys)) + 1)
    by_row: dict[int, list] = {}
    for (ax, ay), (bx, by) in edges:
        if ay == by:
            continue
        r0, r1 = max(lo, int(min(ay, by) - 0.5) + 1), min(hi, int(max(ay, by) - 0.5))
        for r in range(r0, r1 + 1):
            yc = r + 0.5
            if min(ay, by) <= yc < max(ay, by):
                by_row.setdefault(r, []).append(ax + (yc - ay) * (bx - ax) / (by - ay))
    fill = b"\x01" if value else b"\x00"
    for r, xs in by_row.items():
        xs.sort()
        for a, b in zip(xs[::2], xs[1::2], strict=False):
            c0, c1 = max(0, int(a + 0.5)), min(cols, int(b + 0.5))
            if c1 > c0:
                grid[r][c0:c1] = fill * (c1 - c0)


@dataclass
class PourResult:
    first_mm2: float
    second_mm2: float
    only_first_mm2: float
    only_second_mm2: float
    worst_second: list[tuple[float, float, float]]  # (mm2, x, y) - 2 mm tiles, most first
    worst_first: list[tuple[float, float, float]]


def compare_pours(a: str, b: str, shift: tuple[float, float]) -> PourResult | None:
    """The filled areas of two copper layers painted with their polarity and compared cell by
    cell (``shift`` added to ``a``). None when neither has any."""
    ra = [(d, [[(x + shift[0], y + shift[1]) for x, y in c] for c in cs])
          for d, cs in regions_in_order(a)]  # fmt: skip
    rb = regions_in_order(b)
    every = [p for _, cs in ra + rb for c in cs for p in c]
    if not every:
        return None
    x0, y0 = min(p[0] for p in every) - 1, min(p[1] for p in every) - 1
    cols = int((max(p[0] for p in every) + 1 - x0) / POUR_CELL_MM) + 1
    rows = int((max(p[1] for p in every) + 1 - y0) / POUR_CELL_MM) + 1
    grids = []
    for regions in (ra, rb):
        g = [bytearray(cols) for _ in range(rows)]
        for dark, contours in regions:
            if len(contours) == 1:
                _paint(g, x0, y0, contours[0], 1 if dark else 0)
            else:  # several contours in one area: each is filled on its own
                for c in contours:
                    _paint(g, x0, y0, c, 1 if dark else 0)
        grids.append(g)
    cell = POUR_CELL_MM**2
    tile = int(2 / POUR_CELL_MM)
    n_a = n_b = only_a = only_b = 0
    tiles_a: Counter = Counter()
    tiles_b: Counter = Counter()
    for r in range(rows):
        ga, gb = grids[0][r], grids[1][r]
        n_a += ga.count(1)
        n_b += gb.count(1)
        if ga == gb:
            continue
        for c in range(cols):
            if ga[c] != gb[c]:
                key = (r // tile, c // tile)
                if ga[c]:
                    only_a += 1
                    tiles_a[key] += 1
                else:
                    only_b += 1
                    tiles_b[key] += 1

    def where(tiles: Counter) -> list[tuple[float, float, float]]:
        size = tile * POUR_CELL_MM
        return [(n * cell, x0 + (k[1] + 0.5) * size, y0 + (k[0] + 0.5) * size)
                for k, n in tiles.most_common(5)]  # fmt: skip

    return PourResult(n_a * cell, n_b * cell, only_a * cell, only_b * cell, where(tiles_b),
                      where(tiles_a))  # fmt: skip


# the second set may have this much pour copper the first has not before it is called out (mm2):
# rasterising at 0.05 mm leaves a little along every edge
POUR_EXTRA_MM2 = 5.0


# -- lining up and matching ----------------------------------------------------------------------


def best_shift(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> tuple[float, float]:
    """The shift (dx, dy) to add to ``a`` that puts most of its points on points of ``b``."""
    if not a or not b:
        return (0.0, 0.0)
    votes: Counter = Counter()
    for xa, ya in a[:400]:
        for xb, yb in b[:400]:
            votes[(round(xb - xa, 2), round(yb - ya, 2))] += 1
    (dx, dy), _ = votes.most_common(1)[0]
    # refine to the mean of the exact differences of the points that agree
    near = [(xb - xa, yb - ya) for xa, ya in a for xb, yb in b
            if abs(xb - xa - dx) < 0.02 and abs(yb - ya - dy) < 0.02]  # fmt: skip
    if near:
        dx = sum(d[0] for d in near) / len(near)
        dy = sum(d[1] for d in near) / len(near)
    return (round(dx, 4), round(dy, 4))


def match(a: list[tuple], b: list[tuple], key, tol: float) -> tuple[int, list, list]:
    """Pair items of ``a`` and ``b`` whose ``key`` values agree within ``tol``. Returns
    (matched, only in a, only in b)."""
    cell = max(tol * 4, 0.01)
    grid: dict[tuple[int, int], list[int]] = {}
    keys_b = [key(item) for item in b]
    for i, k in enumerate(keys_b):
        grid.setdefault((round(k[0] / cell), round(k[1] / cell)), []).append(i)
    used = [False] * len(b)
    only_a, matched = [], 0
    for item in a:
        k = key(item)
        cx, cy = round(k[0] / cell), round(k[1] / cell)
        hit = None
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for i in grid.get((gx, gy), []):
                    if not used[i] and all(
                        (u is None or v is None) or abs(u - v) <= tol for u, v in zip(k, keys_b[i], strict=True)  # noqa: E501
                    ):
                        hit = i
                        break
                if hit is not None:
                    break
            if hit is not None:
                break
        if hit is None:
            only_a.append(item)
        else:
            used[hit] = True
            matched += 1
    return matched, only_a, [b[i] for i in range(len(b)) if not used[i]]


def _shifted_flash(f, s):
    return (f[0] + s[0], f[1] + s[1], f[2])


def _shifted_draw(d, s):
    return (d[0] + s[0], d[1] + s[1], d[2] + s[0], d[3] + s[1], d[4])


def _draw_key(d):
    # a segment is the same whichever end it starts at: order the ends
    p, q = sorted([(d[0], d[1]), (d[2], d[3])])
    return (p[0], p[1], q[0], q[1], d[4])


def _flash_key(f):
    w, h = f[2] if f[2] else (None, None)
    if w is not None and h is not None and w < h:  # a rectangle turned 90 degrees is the same
        w, h = h, w
    return (f[0], f[1], w, h)


@dataclass
class LayerResult:
    layer: str
    judged: bool
    lines: list[str] = field(default_factory=list)
    ok: bool = True


@dataclass
class Comparison:
    shift: tuple[float, float]
    drill_shift: tuple[float, float]
    layers: list[LayerResult] = field(default_factory=list)

    @property
    def same_board(self) -> bool:
        return all(r.ok for r in self.layers if r.judged)


def _where(x: float, y: float) -> str:
    return f"({x:.3f}, {y:.3f})"


def compare(a_path: Path, b_path: Path, tol: float = TOLERANCE_MM) -> Comparison:
    """``a``: the reference (e.g. EasyEDA's own files); ``b``: the files to prove."""
    fa, fb = _files(a_path), _files(b_path)
    la, lb = layers_of(fa), layers_of(fb)
    oa = {k: objects_of(t) for k, t in la.items()}
    ob = {k: objects_of(t) for k, t in lb.items()}
    # the shift that lines the copper up; it must fit every layer
    pts_a = [
        (f[0], f[1]) for k in ("top copper", "bottom copper") if k in oa for f in oa[k].flashes
    ]
    pts_b = [
        (f[0], f[1]) for k in ("top copper", "bottom copper") if k in ob for f in ob[k].flashes
    ]
    shift = best_shift(pts_a, pts_b)
    # a hole is a hole once: EasyEDA lists every via in its plated-holes file AND in a vias file
    holes_a = sorted({(h[0], round(h[1], 3), round(h[2], 3)) for n, t in fa.items()
                      if n.lower().endswith(DRILL_ENDINGS) for h in read_drills(t)})  # fmt: skip
    holes_b = sorted({(h[0], round(h[1], 3), round(h[2], 3)) for n, t in fb.items()
                      if n.lower().endswith(DRILL_ENDINGS) for h in read_drills(t)})  # fmt: skip
    drill_shift = best_shift([(h[1], h[2]) for h in holes_a], [(h[1], h[2]) for h in holes_b])
    result = Comparison(shift, drill_shift)

    for layer in LAYERS:
        if layer not in oa and layer not in ob:
            continue
        judged = layer in JUDGED
        r = LayerResult(layer, judged)
        if layer not in oa or layer not in ob:
            r.lines.append(f"only in {'the first' if layer in oa else 'the second'} set")
            r.ok = (
                not judged
                or (layer in ob and not (ob[layer].flashes or ob[layer].draws))
                or (layer in oa and not (oa[layer].flashes or oa[layer].draws))
            )
            result.layers.append(r)
            continue
        a, b = oa[layer], ob[layer]
        if layer.endswith("silkscreen"):
            r.lines.append(f"{len(a.draws)} / {len(b.draws)} strokes, {len(a.regions)} / "
                           f"{len(b.regions)} filled areas - text is drawn differently by each "
                           "tool: compare by eye")  # fmt: skip
            result.layers.append(r)
            continue
        fm, fa_only, fb_only = match([_shifted_flash(f, shift) for f in a.flashes], b.flashes,
                                     _flash_key, tol)  # fmt: skip
        dm, da_only, db_only = match([_shifted_draw(d, shift) for d in a.draws], b.draws,
                                     _draw_key, tol)  # fmt: skip
        fa_only, outlined_b = _pads_drawn_otherwise(fa_only, b.regions)
        fb_only, outlined_a = _pads_drawn_otherwise(fb_only, a.regions, shift)
        # custom-shaped pads: each tool flashes its own macro, KiCad at the pad's anchor, EasyEDA
        # at the shape's centre - paired by place, their shapes not compared
        custom, fa_only, fb_only = _custom_pads(fa_only, fb_only)
        r.lines.append(f"pads/flashes: {fm} matched, {len(fa_only)} only in the first, "
                       f"{len(fb_only)} only in the second")  # fmt: skip
        if outlined_a or outlined_b:
            r.lines.append(f"pads drawn as an outline in the other set (same place): "
                           f"{outlined_b + outlined_a}")  # fmt: skip
        if custom:
            worst = max(d for d, _ in custom)
            r.lines.append(f"custom-shaped pads paired by place (shape not compared): "
                           f"{len(custom)}, reference points up to {worst:.3f} mm apart")  # fmt: skip  # noqa: E501
        if a.draws or b.draws:
            r.lines.append(f"tracks/lines: {dm} matched, {len(da_only)} only in the first, "
                           f"{len(db_only)} only in the second")  # fmt: skip
        for f in fa_only[:5]:
            r.lines.append(f"  only in the first: flash at {_where(f[0], f[1])} {f[2] or ''}")
        for f in fb_only[:5]:
            r.lines.append(f"  only in the second: flash at {_where(f[0], f[1])} {f[2] or ''}")
        for d in da_only[:3]:
            r.lines.append(f"  only in the first: line {_where(d[0], d[1])}-{_where(d[2], d[3])}")
        for d in db_only[:3]:
            r.lines.append(f"  only in the second: line {_where(d[0], d[1])}-{_where(d[2], d[3])}")
        ra_only: list = []
        rb_only: list = []
        if layer.endswith(("paste", "mask")):
            # no pours on paste or mask: every filled area is an opening, and must be there in
            # the other set too - as an area or a pad at the same place (liquid-sensor: 86
            # paste openings EasyEDA drew as areas were missing from KiCad's import)
            ra_only = _openings_missing(
                [(x[1] + shift[0], x[2] + shift[1]) for x in a.regions],
                [(x[1], x[2]) for x in b.regions] + [f[:2] for f in b.flashes],
            )
            rb_only = _openings_missing(
                [(x[1], x[2]) for x in b.regions],
                [(x[1] + shift[0], x[2] + shift[1]) for x in a.regions]
                + [(f[0] + shift[0], f[1] + shift[1]) for f in a.flashes])  # fmt: skip
            if a.regions or b.regions:
                r.lines.append(f"openings drawn as areas: {len(a.regions)} / {len(b.regions)}; "
                               f"{len(ra_only)} only in the first, {len(rb_only)} only in the "
                               "second")  # fmt: skip
            for x, y in ra_only[:5]:
                r.lines.append(f"  only in the first: opening at {_where(x, y)}")
            for x, y in rb_only[:5]:
                r.lines.append(f"  only in the second: opening at {_where(x, y)}")
        pour_extra = False
        if not layer.endswith(("paste", "mask")) and (a.regions or b.regions):
            p = compare_pours(la[layer], lb[layer], shift)
            if p is not None:
                r.lines.append(f"pours (filled areas, cut-outs taken off): {p.first_mm2:.1f} / "
                               f"{p.second_mm2:.1f} mm2; {p.only_first_mm2:.1f} mm2 only in "
                               f"the first, {p.only_second_mm2:.1f} mm2 only in the second")
                pour_extra = p.only_second_mm2 > POUR_EXTRA_MM2
                if pour_extra:
                    r.lines.append("  the second set has pour copper where the first has none: "
                                   "check it does not run over other nets (a short)")  # fmt: skip
                for mm2, x, y in p.worst_second[:3]:
                    r.lines.append(f"  most only in the second: {mm2:.1f} mm2 near {_where(x, y)}")
                for mm2, x, y in p.worst_first[:3]:
                    r.lines.append(f"  most only in the first: {mm2:.1f} mm2 near {_where(x, y)}")
        r.ok = not (fa_only or fb_only or da_only or db_only or ra_only or rb_only or pour_extra)
        result.layers.append(r)

    if holes_a or holes_b:
        r = LayerResult("drill", True)
        hm, ha_only, hb_only = match(
            [(h[1] + drill_shift[0], h[2] + drill_shift[1], h[0]) for h in holes_a],
            [(h[1], h[2], h[0]) for h in holes_b], lambda h: h, tol)  # fmt: skip
        r.lines.append(f"holes: {hm} matched, {len(ha_only)} only in the first, "
                       f"{len(hb_only)} only in the second")  # fmt: skip
        for h in ha_only[:5]:
            r.lines.append(f"  only in the first: {h[2]} mm at {_where(h[0], h[1])}")
        for h in hb_only[:5]:
            r.lines.append(f"  only in the second: {h[2]} mm at {_where(h[0], h[1])}")
        r.ok = not (ha_only or hb_only)
        result.layers.append(r)
    return result


def report(c: Comparison, first: str, second: str) -> str:
    out = [f"first:  {first}", f"second: {second}",
           f"lined up: the first set shifted by ({c.shift[0]:+.3f}, {c.shift[1]:+.3f}) mm; "
           f"its drill files by ({c.drill_shift[0]:+.3f}, {c.drill_shift[1]:+.3f}) mm", ""]  # fmt: skip  # noqa: E501
    for r in c.layers:
        mark = ("same" if r.ok else "DIFFERENT") if r.judged else "not judged"
        out.append(f"{r.layer:18} {mark}")
        out += [f"    {line}" for line in r.lines]
    out += ["", "SAME BOARD: copper, holes, outline, paste and mask openings all match."
            if c.same_board else "NOT THE SAME BOARD in the layers marked DIFFERENT."]  # fmt: skip
    return "\n".join(out)
