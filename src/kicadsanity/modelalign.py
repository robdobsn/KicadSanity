"""Work out where a 3D model should sit on its footprint.

EasyEDA positions a model by putting the *centre of its bounding box* at a chosen point;
KiCad positions the *model's own origin*. KiCad's EasyEDA importer carries the point across
but does not compensate, so any model whose geometry is not centred on its origin lands in
the wrong place (measured: a JST connector 1.5 mm off, a capacitor sunk 0.4 mm into the
board). Everything needed to correct it is already in the imported board:

  * the model geometry (STEP)                          -> where the model is now
  * EasyEDA's body + lead outlines, kept by the importer as zones on User.3 / User.4
    inside each footprint (they are projections of the placed model) -> where it should be

KiCad's model transform is  translate(offset) * Rz(-rz) * Ry(-ry) * Rx(-rx); a footprint on
the back is additionally turned over (y and z negated) after its own rotation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import sexpr
from .stepgeom import BBox

OUTLINE_LAYERS = ("User.3", "User.4")  # EasyEDA ComponentShapeLayer / LeadShapeLayer
SIZE_TOLERANCE = 0.15  # mm, or 10 % - whichever is larger
MIN_CHANGE = 0.05  # mm; smaller corrections are rounding noise, not worth a diff


@dataclass
class Alignment:
    offset: tuple[float, float, float]
    previous: tuple[float, float, float]

    @property
    def moved(self) -> float:
        return math.dist(self.offset, self.previous)


def _rotation(rx: float, ry: float, rz: float):
    """KiCad's model rotation as a function on points: Rz(-rz) * Ry(-ry) * Rx(-rx)."""
    ax, ay, az = (math.radians(-a) for a in (rx, ry, rz))

    def apply(p: tuple[float, float, float]) -> tuple[float, float, float]:
        x, y, z = p
        y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
        x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
        x, y = x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az)
        return x, y, z

    return apply


def rotated_box(box: BBox, rotate: tuple[float, float, float]) -> BBox:
    turn = _rotation(*rotate)
    pts = [turn(c) for c in box.corners()]
    return BBox(
        tuple(min(p[i] for p in pts) for i in range(3)),
        tuple(max(p[i] for p in pts) for i in range(3)),
    )


def outline_points(footprint: sexpr.SList) -> list[tuple[float, float]]:
    """Every corner, in board coordinates, of the importer's body/lead outlines."""
    points: list[tuple[float, float]] = []
    for zone in footprint.find_all("zone"):
        layer = zone.get("layer")
        if layer is None and zone.find("layers"):
            layer = (zone.find("layers").atoms() or [None])[0]
        if layer not in OUTLINE_LAYERS:
            continue
        polygon = zone.find("polygon")
        pts = polygon.find("pts") if polygon is not None else None
        for xy in pts.find_all("xy") if pts is not None else []:
            x, y = (float(v) for v in xy.atoms()[:2])
            points.append((x, y))
    return points


def outline_box(footprint: sexpr.SList) -> tuple[float, float, float, float] | None:
    """(min x, min y, max x, max y) in board coordinates of the importer's body/lead outlines."""
    xs: list[float] = []
    ys: list[float] = []
    for zone in footprint.find_all("zone"):
        layer = zone.get("layer")
        if layer is None and zone.find("layers"):
            layer = (zone.find("layers").atoms() or [None])[0]
        if layer not in OUTLINE_LAYERS:
            continue
        polygon = zone.find("polygon")
        pts = polygon.find("pts") if polygon is not None else None
        for xy in pts.find_all("xy") if pts is not None else []:
            x, y = (float(v) for v in xy.atoms()[:2])
            xs.append(x)
            ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def board_to_footprint_3d(
    point: tuple[float, float], at: tuple[float, float, float], flipped: bool
) -> tuple[float, float]:
    """A board point in the footprint's 3D frame (x right, y up, as the model offset uses)."""
    dx, dy = point[0] - at[0], -(point[1] - at[1])  # 3D has y up, the board has y down
    theta = math.radians(at[2])
    x = dx * math.cos(theta) + dy * math.sin(theta)  # undo the footprint's rotation
    y = -dx * math.sin(theta) + dy * math.cos(theta)
    return (x, -y) if flipped else (x, y)


def _xyz(model: sexpr.SList, head: str, default: float) -> tuple[float, float, float]:
    node = model.find(head)
    xyz = node.find("xyz") if node is not None else None
    values = [float(v) for v in xyz.atoms()[:3]] if xyz is not None else []
    return tuple(values) if len(values) == 3 else (default, default, default)


def _sizes_agree(a: float, b: float) -> bool:
    return abs(a - b) <= max(SIZE_TOLERANCE, 0.1 * max(a, b))


PAD_SLACK = 0.5  # mm: a pad's centre this close to the model's edge still counts as under it
COURTYARD_CLEARANCE = 0.25  # KiCad's convention: the courtyard is the body + 0.25 mm


def _local_3d(x: float, y: float, flipped: bool) -> tuple[float, float]:
    """A point in the footprint's own frame (as its pads and graphics are written in the board
    file, y down; on the back already mirrored) in the model's frame (y up)."""
    return (x, y) if flipped else (x, -y)


def _placed_box(model: sexpr.SList, box: BBox) -> BBox:
    """The model's bounding box where KiCad puts it: rotated, then moved by its offset."""
    turned = rotated_box(box, _xyz(model, "rotate", 0.0))
    off = _xyz(model, "offset", 0.0)
    return BBox(tuple(a + b for a, b in zip(turned.min, off, strict=True)),
                tuple(a + b for a, b in zip(turned.max, off, strict=True)))  # fmt: skip


def _pads_3d(footprint: sexpr.SList, flipped: bool) -> list[tuple[float, float]]:
    return [_local_3d(*(float(v) for v in p.find("at").atoms()[:2]), flipped)
            for p in footprint.find_all("pad") if p.find("at") is not None]  # fmt: skip


def _courtyard_3d(footprint: sexpr.SList, flipped: bool):
    """The footprint's courtyard when it is one rectangle: (centre, (width, height)) in the
    model's frame, or None."""
    rects = [r for r in footprint.find_all("fp_rect") if (r.get("layer") or "").endswith("CrtYd")]
    if len(rects) != 1 or rects[0].find("start") is None or rects[0].find("end") is None:
        return None
    (x1, y1), (x2, y2) = ([float(v) for v in rects[0].find(h).atoms()[:2]]
                          for h in ("start", "end"))  # fmt: skip
    centre = _local_3d((x1 + x2) / 2, (y1 + y2) / 2, flipped)
    return centre, (abs(x2 - x1), abs(y2 - y1))


HOLE_SLACK = 0.5  # mm round a hole: model geometry this close to it is a pin, not the body
SUNK = 0.05  # mm: a through-hole body this far into the board is sunk


def _holes_3d(footprint: sexpr.SList, flipped: bool) -> list[tuple[float, float, float]]:
    """(x, y, radius + slack) of every drilled pad, in the model's frame."""
    holes = []
    for pad in footprint.find_all("pad"):
        drill, at = pad.find("drill"), pad.find("at")
        if drill is None or at is None:
            continue
        sizes = [float(a) for a in drill.atoms() if a.replace(".", "", 1).isdigit()]
        if sizes:
            x, y = _local_3d(*(float(v) for v in at.atoms()[:2]), flipped)
            holes.append((x, y, max(sizes) / 2 + HOLE_SLACK))
    return holes


def through_hole_z(
    footprint: sexpr.SList, model: sexpr.SList, vertices, xy: tuple[float, float], z: float
) -> float:
    """The height for a through-hole model: unchanged, unless its body is sunk into the board -
    then the body's underside is put on the board.

    The body is the model away from the holes (the pins go through the board, it does not).
    Measured from the geometry alone, so running it again changes nothing.

    Seen for real (2026-11-15, liquid-sensor): KiCad's EasyEDA importer gives a
    through-hole model EasyEDA's height of its *lowest point* (the pin tips) as the offset of its
    *origin*, so the B0505S module sank 4 mm into the board, the BNCs 3.55 mm, the jack 2.7 mm.
    A part meant to sit in a board cut-out would be lifted too - none has been seen yet."""
    if not vertices:
        return z
    flipped = (footprint.get("layer") or "").startswith("B.")
    holes = _holes_3d(footprint, flipped)
    turn = _rotation(*_xyz(model, "rotate", 0.0))
    def clear_of_holes(p) -> bool:
        return all(math.hypot(p[0] + xy[0] - hx, p[1] + xy[1] - hy) > r for hx, hy, r in holes)

    body = [p[2] for p in map(turn, vertices) if clear_of_holes(p)]
    if not body or z + min(body) >= -SUNK:
        return z
    return -min(body) + 0.0


def check_without_outline(
    footprint: sexpr.SList, model: sexpr.SList, box: BBox, has_through_holes: bool,
    vertices=None,
) -> Alignment | str | None:
    """No EasyEDA outline to align to: judge the model by the footprint itself. None = it sits
    where it should (over its pads) - nothing to say. Otherwise a correction, when the
    courtyard is the body's own rectangle (its size agrees with the model's), or a sentence
    saying what is wrong.

    Seen for real (2026-10-02): U1 (a XIAO module) and U14 (a connector) on
    sound-main were reported as 'cannot be made yet - no body outline', though both
    models sit right; the check had simply nothing to measure against."""
    flipped = (footprint.get("layer") or "").startswith("B.")
    if _xyz(model, "scale", 1.0) != (1.0, 1.0, 1.0):
        return None  # a scaled model was placed by hand: not second-guessed
    placed = _placed_box(model, box)
    pads = _pads_3d(footprint, flipped)
    if not pads:
        return None
    cx, cy = sum(p[0] for p in pads) / len(pads), sum(p[1] for p in pads) / len(pads)
    lo, hi = placed.min, placed.max
    off_x = max(lo[0] - PAD_SLACK - cx, cx - hi[0] - PAD_SLACK, 0.0)
    off_y = max(lo[1] - PAD_SLACK - cy, cy - hi[1] - PAD_SLACK, 0.0)
    sunk = not has_through_holes and lo[2] > 0.5  # an SMD body floating above the board
    previous = _xyz(model, "offset", 0.0)
    if has_through_holes and not (off_x or off_y):
        z = through_hole_z(footprint, model, vertices, previous[:2], previous[2])
        if abs(z - previous[2]) >= MIN_CHANGE:
            return Alignment((previous[0], previous[1], round(z, 4)), previous)
    if not (off_x or off_y or sunk):
        return None  # over its pads, on the board: right
    court = _courtyard_3d(footprint, flipped)
    turned = rotated_box(box, _xyz(model, "rotate", 0.0))
    if court is not None:
        (tx, ty), (w, h) = court
        w, h = w - 2 * COURTYARD_CLEARANCE, h - 2 * COURTYARD_CLEARANCE
        if _sizes_agree(turned.size[0], w) and _sizes_agree(turned.size[1], h):
            xy = (tx - turned.centre[0], ty - turned.centre[1])
            z = (through_hole_z(footprint, model, vertices, xy, previous[2]) if has_through_holes
                 else -turned.min[2])  # fmt: skip
            offset = (round(xy[0], 4), round(xy[1], 4), round(z, 4))
            return Alignment(tuple(v + 0.0 for v in offset), previous)
    where = (f"{math.hypot(off_x, off_y):.1f} mm away from its pads" if off_x or off_y
             else f"{lo[2]:.1f} mm above the board")
    return (f"the model sits {where}, and neither a body outline nor a courtyard of the "
            "model's size says where it belongs - set its offset in KiCad (Footprint "
            "Properties, 3D Models)")  # fmt: skip


def _stale(outline: tuple[float, float, float, float], at: tuple[float, float, float]) -> bool:
    """An outline nowhere near its footprint. Seen (robot-main, a KiCad 8 board, 2026-10-03):
    every EasyEDA outline 280 mm from its part - the parts were moved, the outlines were not -
    and aligning to them would have thrown every model off the board."""
    centre = ((outline[0] + outline[2]) / 2, (outline[1] + outline[3]) / 2)
    reach = max(outline[2] - outline[0], outline[3] - outline[1]) + 5.0
    return math.dist(centre, at[:2]) > reach


def align(
    footprint: sexpr.SList, model: sexpr.SList, box: BBox, has_through_holes: bool,
    vertices=None,
) -> Alignment | str | None:
    """The corrected offset for ``model``, a sentence saying why it cannot be worked out, or
    None when there is nothing to correct."""
    outline = outline_box(footprint)
    at_atoms = [float(v) for v in footprint.find("at").atoms()[:3]]
    at = (at_atoms[0], at_atoms[1], at_atoms[2] if len(at_atoms) > 2 else 0.0)
    if outline is not None and _stale(outline, at):
        outline = None  # left behind when the part was moved: it says nothing about the part
    if outline is None:
        return check_without_outline(footprint, model, box, has_through_holes, vertices)
    flipped = (footprint.get("layer") or "").startswith("B.")
    if _xyz(model, "scale", 1.0) != (1.0, 1.0, 1.0):
        return "model is scaled; not aligning automatically"

    turned = rotated_box(box, _xyz(model, "rotate", 0.0))
    # Measure the outline in the footprint's own axes, as the model is. Taking its box on the
    # board instead is only right at multiples of 90 degrees. Seen for real (2026-11-15,
    # robot-proto-a): CN1 at -120 degrees had a board box of 9.8 x 10.5 mm round a 7.9 x
    # 8.6 mm body, failed the size test and kept the importer's offset, its leads ~2 mm off
    # their pads; LED14 (150), LED15/LED17 (+-30) likewise.
    local = [board_to_footprint_3d(p, at, flipped) for p in outline_points(footprint)]
    lo_x, hi_x = min(p[0] for p in local), max(p[0] for p in local)
    lo_y, hi_y = min(p[1] for p in local), max(p[1] for p in local)
    out_w, out_h = hi_x - lo_x, hi_y - lo_y
    if not (_sizes_agree(turned.size[0], out_w) and _sizes_agree(turned.size[1], out_h)):
        return (
            f"model is {turned.size[0]:.2f} x {turned.size[1]:.2f} mm but the body outline is "
            f"{out_w:.2f} x {out_h:.2f} mm - the model's rotation may be wrong, left alone"
        )

    tx, ty = (lo_x + hi_x) / 2, (lo_y + hi_y) / 2
    previous = _xyz(model, "offset", 0.0)
    xy = (tx - turned.centre[0], ty - turned.centre[1])
    z = (through_hole_z(footprint, model, vertices, xy, previous[2]) if has_through_holes
         else -turned.min[2])  # SMD: underside on the board
    offset = (round(xy[0], 4), round(xy[1], 4), round(z, 4))
    return Alignment(tuple(v + 0.0 for v in offset), previous)  # + 0.0 turns -0.0 into 0.0


def write_offset(model: sexpr.SList, offset: tuple[float, float, float]) -> None:
    xyz = model.find("offset").find("xyz")
    for index, value in enumerate(offset):
        xyz.set_arg(index, f"{value:.4f}".rstrip("0").rstrip(".") or "0", quoted=False)
