"""Where does a 3D model belong on a footprint?

A STEP file has its own origin and its own idea of "up" and "front". This works out the
candidates: every axis-aligned way of standing the model on the board, each centred on the
footprint's body and sat on the board surface, scored by how well its outline matches the body.

What a bounding box cannot tell is which way round a (nearly) symmetric part goes - a module
with a USB connector at one end fits equally well turned by 180 degrees. So the result is a
short ranked LIST; ``render`` draws the top few and a person picks the right picture.

Frames: footprint coordinates have y DOWN; KiCad's model offset has y UP, in millimetres.
KiCad's model transform is translate(offset) * Rz(-rz) * Ry(-ry) * Rx(-rx) (``modelalign``).
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import sexpr
from ..modelalign import _rotation, rotated_box
from ..stepgeom import BBox

BODY_LAYERS = ("F.Fab", "F.CrtYd")  # the drawn body first; the courtyard is a looser stand-in
# ways of standing the model up: (rx, ry), what it means, and how likely CAD exports make it
# (KiCad turns by MINUS the angle, so rx = -90 is what brings the model's +Y to the top)
_UPS = (
    ((0, 0), "as delivered (Z up)", 1.00),
    ((-90, 0), "Y up", 0.97),
    ((90, 0), "Y down", 0.95),
    ((0, 90), "X up", 0.94),
    ((0, -90), "X down", 0.94),
    ((180, 0), "upside down", 0.92),
)
_FLIPPED = {  # each way up, turned over
    (0.0, 0.0): (180.0, 0.0), (180.0, 0.0): (0.0, 0.0),
    (-90.0, 0.0): (90.0, 0.0), (90.0, 0.0): (-90.0, 0.0),
    (0.0, 90.0): (0.0, -90.0), (0.0, -90.0): (0.0, 90.0),
}  # fmt: skip
_SLAB = 0.15  # the bottom / top share of the height that is compared, see `_stood`
_LEVEL_MM = 0.05  # vertices this close in height are one horizontal level
_SEAT_SHARE = 0.5  # a level is the seat if its corners span this much of the model's plan


@dataclass(frozen=True)
class Body:
    """The footprint's body in its own coordinates (mm, y down)."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float
    basis: str  # which layer (or "pads") it was measured from
    through_hole: bool
    rows_along: str = ""  # "x" / "y": the pads form two long rows running that way, else ""

    @property
    def size(self) -> tuple[float, float]:
        return (self.max_x - self.min_x, self.max_y - self.min_y)

    @property
    def centre(self) -> tuple[float, float]:
        return ((self.min_x + self.max_x) / 2, (self.min_y + self.max_y) / 2)


@dataclass(frozen=True)
class Placement:
    rotate: tuple[float, float, float]
    offset: tuple[float, float, float]
    score: float  # 0..1: how well the model's outline matches the body, times the prior
    fit: float  # 0..1: the outline match alone
    label: str
    size: tuple[float, float, float]  # the model's extent when stood this way


def _points(item: sexpr.SList) -> list[tuple[float, float]]:
    found = []
    for node in item.walk():
        if node.head in ("start", "end", "mid", "center", "xy"):
            try:
                x, y = (float(v) for v in node.atoms()[:2])
            except ValueError:
                continue
            found.append((x, y))
    if item.head == "fp_circle" and len(found) >= 2:  # centre + a point on the circle
        (cx, cy), (ex, ey) = found[0], found[1]
        r = ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5
        return [(cx - r, cy - r), (cx + r, cy + r)]
    return found


def _pad_rows(footprint: sexpr.SList) -> str:
    """ "x" or "y" if (nearly) all pads sit in two parallel rows of four or more running that
    way - a module, a SOIC, a pin header pair. Such a part's long side runs along its rows,
    which tells a near-square courtyard's two possible turns apart."""
    centres = []
    for pad in footprint.find_all("pad"):
        at = pad.find("at")
        if at is not None and (pad.arg(0) or ""):
            centres.append(tuple(float(v) for v in at.atoms()[:2]))
    for axis, other, name in ((0, 1, "y"), (1, 0, "x")):  # two x values -> rows run along y
        lines: dict[float, list[float]] = {}
        for c in centres:
            lines.setdefault(round(c[axis], 1), []).append(c[other])
        long_lines = [v for v in lines.values() if len(v) >= 4]
        if len(long_lines) == 2 and sum(len(v) for v in long_lines) >= 0.8 * len(centres):
            return name
    return ""


def body_of(footprint: sexpr.SList) -> Body | None:
    body = _body_of(footprint)
    if body is None:
        return None
    return Body(body.min_x, body.min_y, body.max_x, body.max_y, body.basis, body.through_hole,
                _pad_rows(footprint))  # fmt: skip


def _body_of(footprint: sexpr.SList) -> Body | None:
    through = any(p.arg(1) == "thru_hole" for p in footprint.find_all("pad"))
    for layer in BODY_LAYERS:
        pts = [
            p
            for item in footprint.lists()
            if (item.head or "").startswith("fp_") and item.get("layer") == layer
            and item.head != "fp_text"
            for p in _points(item)
        ]  # fmt: skip
        if len(pts) >= 2:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return Body(min(xs), min(ys), max(xs), max(ys), layer, through)
    pts = []
    for pad in footprint.find_all("pad"):
        at, size = pad.find("at"), pad.find("size")
        if at is None or size is None:
            continue
        x, y = (float(v) for v in at.atoms()[:2])
        w, h = (float(v) for v in size.atoms()[:2])
        pts += [(x - w / 2, y - h / 2), (x + w / 2, y + h / 2)]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return Body(min(xs), min(ys), max(xs), max(ys), "pads", through)


def _ratio(a: float, b: float) -> float:
    return min(a, b) / max(a, b) if max(a, b) > 0 else 0.0


def _rect(slab) -> tuple[float, float, float, float] | None:
    if len(slab) < 3:
        return None
    xs, ys = [p[0] for p in slab], [p[1] for p in slab]
    return (min(xs), min(ys), max(xs), max(ys))


def _area(r) -> float:
    return (r[2] - r[0]) * (r[3] - r[1]) if r else 0.0


def _seat(turned) -> float:
    """The height of the face the part SITS on: the lowest horizontal level whose corners span
    a good part of the model's plan - a module's PCB underside, a connector's base, the feet
    of a chip's leads. What hangs below that (through-hole pins, locating pegs, a component on
    the underside of a module) belongs in or under the board, and must not lift the part off
    it. Without such a level: the lowest point."""
    low, high = min(p[2] for p in turned), max(p[2] for p in turned)
    plan = _area(_rect(turned))
    if plan <= 0 or high <= low:
        return low
    levels: dict[int, list] = {}
    for p in turned:
        # (long pins put the seat high up - a through-hole LED, a toggle switch - but the
        # top face of the part is never what it sits on)
        if p[2] <= low + 0.8 * (high - low):
            levels.setdefault(round(p[2] / _LEVEL_MM), []).append(p)
    for key in sorted(levels):
        if _area(_rect(levels[key])) >= _SEAT_SHARE * plan:
            return min(p[2] for p in levels[key])
    return low


def _stood(points, up: tuple[float, float]):
    """(seat height, the points near the seat, base share 0..1) when the model is stood with
    this side up; (None, (), 0.5) without points.

    Parts sit on their wide side. So (a) the way up whose BOTTOM spreads wider than its top is
    the likelier one, and (b) it is what is AT THE SEAT that belongs on the footprint - not
    the bounding box, which a USB connector overhanging one end would pull off-centre."""
    if not points:
        return None, (), 0.5
    turn = _rotation(up[0], up[1], 0.0)
    turned = [turn(p) for p in points]
    seat, high = _seat(turned), max(p[2] for p in turned)
    height = high - seat
    if height <= 0:
        return seat, tuple(turned), 0.5
    slab = tuple(p for p in turned if seat - _LEVEL_MM <= p[2] <= seat + _SLAB * height)
    top = [p for p in turned if p[2] >= high - _SLAB * height]
    total = _area(_rect(slab)) + _area(_rect(top))
    return seat, slab, (_area(_rect(slab)) / total if total > 0 else 0.5)


def candidates(box: BBox, body: Body, limit: int = 8, points=()) -> list[Placement]:
    """Placements for a person to choose from: the likeliest way up in its four turns, then
    those four flipped over (8 - the default), then the other ways of standing the model.

    ``points``: the model's vertices (``stepgeom.vertices``). With them, upside-down ways of
    standing the model are ranked down, and the model is centred by what touches the board."""
    found = []
    body_w, body_h = body.size
    cx, cy = body.centre
    for (rx, ry), name, prior in _UPS:
        seat, slab, share = _stood(points, (rx, ry))  # the same whichever way it is turned
        for rz in (0, 90, 180, 270):
            rotate = (float(rx), float(ry), float(rz))
            turned = rotated_box(box, rotate)
            about_z = _rotation(0.0, 0.0, float(rz))
            base = _rect([about_z(p) for p in slab])
            if base is None:
                base = (turned.min[0], turned.min[1], turned.max[0], turned.max[1])
            prior_used = prior * (0.7 + 0.3 * share)
            fit = _ratio(base[2] - base[0], body_w) * _ratio(base[3] - base[1], body_h)
            wide, deep = turned.size[0], turned.size[1]
            if body.rows_along and max(wide, deep) >= 1.1 * min(wide, deep):
                along_rows = (deep > wide) == (body.rows_along == "y")
                prior_used *= 1.25 if along_rows else 1.0  # the long side runs along the rows
            z = -(turned.min[2] if seat is None else seat)  # the seat on the board's surface
            offset = (cx - (base[0] + base[2]) / 2, -cy - (base[1] + base[3]) / 2, z)
            found.append(
                Placement(
                    rotate,
                    tuple(round(v, 4) + 0.0 for v in offset),
                    round(fit * prior_used, 4),
                    round(fit, 4),
                    f"{name}, turned {rz}°" if rz else name,
                    tuple(round(v, 3) for v in turned.size),
                )
            )

    # The answer is a set a person can work through, not a ranking to be trusted blindly:
    #   the likeliest way up, in all FOUR turns (a near-square footprint fits turned by 90
    #   degrees almost as well, and only the eye knows where the connector belongs),
    #   then the same four FLIPPED OVER (in case "which side is the top" was judged wrong),
    #   then - beyond the usual limit - the other ways of standing it up.
    def family(p: Placement) -> tuple[float, float]:
        return p.rotate[:2]

    best_of: dict[tuple[float, float], float] = {}
    for p in found:
        best_of[family(p)] = max(best_of.get(family(p), 0.0), p.score)
    up = max(best_of, key=lambda f: (best_of[f], -abs(f[0]) - abs(f[1])))
    flipped = _FLIPPED[up]
    order = [up, flipped] + sorted((f for f in best_of if f not in (up, flipped)),
                                   key=lambda f: -best_of[f])  # fmt: skip
    found.sort(key=lambda p: (order.index(family(p)), -p.score, p.rotate[2]))
    return found[:limit]
