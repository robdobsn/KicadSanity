"""Courtyards that are not courtyards.

Seen for real on EasyEDA imports: the footprint's 'courtyard' is a 0.5 mm square at its origin
(EasyEDA's origin marker), and for parts on the back of the board it sits on the FRONT courtyard
layer. KiCad's DRC then reports ``courtyards_overlap`` between parts on opposite sides of the
board - and says nothing when two parts on the same side really do sit on top of each other.
Promoted to a library (which holds every footprint front-side up) the same marker ends up on
``B.CrtYd``.

(KiCad's EasyEDA importer gets it right for parts on the FRONT: pads + 0.25 mm. Only parts on
the back are left with the marker.)

``problem()`` says what is wrong, ``rebuild()`` draws a real courtyard by the importer's own
rule, so the same part has the same courtyard whichever side it came in on: the rectangle round
the pads (and the body outline on the fabrication layer, when there is one), 0.25 mm clear, on
the side the part is on. The silkscreen is not counted - the importer does not, and silk is
drawn where there is room, not where the body is.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import sexpr

CLEARANCE_MM = 0.25  # KiCad library convention for ordinary parts
LINE_MM = 0.05
GRID_MM = 0.01
_SHAPES = ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc")

Box = tuple[float, float, float, float]  # x0, y0, x1, y1


@dataclass
class Facts:
    side: str  # "F" or "B": where the part's pads are
    pads: Box | None
    drawn: Box | None  # the body outline: fabrication-layer graphics on the part's side
    right: list[sexpr.SList]  # courtyard shapes on the part's side
    wrong: list[sexpr.SList]  # courtyard shapes on the other side


def _layer(node: sexpr.SList) -> str:
    return node.get("layer") or ""


def _points(node: sexpr.SList) -> list[tuple[float, float]]:
    found = []
    for key in ("start", "end", "mid"):
        n = node.find(key)
        if n is not None:
            found.append((float(n.arg(0)), float(n.arg(1))))
    if node.head == "fp_circle":
        c, e = node.find("center"), node.find("end")
        if c is not None and e is not None:
            cx, cy = float(c.arg(0)), float(c.arg(1))
            r = math.hypot(float(e.arg(0)) - cx, float(e.arg(1)) - cy)
            found = [(cx - r, cy - r), (cx + r, cy + r)]
    pts = node.find("pts")
    if pts is not None:
        found += [(float(p.arg(0)), float(p.arg(1))) for p in pts.find_all("xy")]
    return found


def _box(points: list[tuple[float, float]]) -> Box | None:
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _join(a: Box | None, b: Box | None) -> Box | None:
    if a is None or b is None:
        return a or b
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _pad_box(pad: sexpr.SList, turned: float) -> list[tuple[float, float]]:
    at, size = pad.find("at"), pad.find("size")
    if at is None or size is None:
        return []
    x, y = float(at.arg(0)), float(at.arg(1))
    w, h = float(size.arg(0)), float(size.arg(1))
    # a pad's angle in a board file includes the footprint's: take that off again
    angle = math.radians((float(at.arg(2) or 0) - turned) % 180)
    half_w = (abs(w * math.cos(angle)) + abs(h * math.sin(angle))) / 2
    half_h = (abs(w * math.sin(angle)) + abs(h * math.cos(angle))) / 2
    return [(x - half_w, y - half_h), (x + half_w, y + half_h)]


def facts(footprint: sexpr.SList) -> Facts:
    """Works for a library footprint and for a footprint on a board (both are in the
    footprint's own frame)."""
    side = "B" if (footprint.get("layer") or "F.Cu").startswith("B.") else "F"
    other = "F" if side == "B" else "B"
    at = footprint.find("at")
    on_board = at is not None and footprint.find("uuid") is not None
    turned = float(at.arg(2) or 0) if on_board and at is not None else 0.0
    pad_points: list[tuple[float, float]] = []
    for pad in footprint.find_all("pad"):
        pad_points += _pad_box(pad, turned)
    drawn: list[tuple[float, float]] = []
    right, wrong = [], []
    for kind in _SHAPES:
        for node in footprint.find_all(kind):
            layer = _layer(node)
            if layer == f"{side}.Fab":
                drawn += _points(node)
            elif layer == f"{side}.CrtYd":
                right.append(node)
            elif layer == f"{other}.CrtYd":
                wrong.append(node)
    return Facts(side, _box(pad_points), _box(drawn), right, wrong)


def _is_marker(courtyard: Box, pads: Box) -> bool:
    """A courtyard far smaller than the pads it should surround: narrower AND shorter than
    them, with under a third of their area. (A courtyard a person drew may well leave a pad
    sticking out - a connector's shield tabs, a module's antenna end. That is their call.)"""
    cw, ch = courtyard[2] - courtyard[0], courtyard[3] - courtyard[1]
    pw, ph = pads[2] - pads[0], pads[3] - pads[1]
    return cw < pw and ch < ph and cw * ch < pw * ph / 3


def problem(footprint: sexpr.SList) -> str:
    """'' when the courtyard is believable (or there is none: that is KiCad's own check)."""
    found = facts(footprint)
    if found.pads is None or not (found.right or found.wrong):
        return ""
    box = _box([p for node in found.right + found.wrong for p in _points(node)])
    placeholder = box is not None and _is_marker(box, found.pads)
    size = f"{box[2] - box[0]:.2f} x {box[3] - box[1]:.2f} mm" if box else ""
    pads = f"{found.pads[2] - found.pads[0]:.2f} x {found.pads[3] - found.pads[1]:.2f} mm"
    if placeholder and found.wrong and not found.right:
        return (
            f"the courtyard is only a marker ({size}; the pads alone span {pads}) and it is on "
            "the wrong side of the part"
        )
    if placeholder:
        return f"the courtyard is only a marker ({size}; the pads alone span {pads})"
    if found.wrong and not found.right:
        return "the courtyard is on the wrong side of the part"
    return ""


def _out(value: float, up: bool) -> float:
    scaled = value / GRID_MM
    return round((math.ceil(scaled - 1e-6) if up else math.floor(scaled + 1e-6)) * GRID_MM, 4)


def rebuild(footprint: sexpr.SList) -> str:
    """Replace the courtyard (both sides) with a real rectangle. Returns what was done, or ''
    when there is nothing to build one from."""
    found = facts(footprint)
    body = _join(found.pads, found.drawn)
    if body is None:
        return ""
    # a single bare pad with nothing drawn (a test pad): nothing is mounted there, so the
    # courtyard is the pad itself - two test pads side by side are not a collision
    bare = len(footprint.find_all("pad")) == 1 and found.drawn is None
    clear = 0.0 if bare else CLEARANCE_MM
    x0, y0 = _out(body[0] - clear, False), _out(body[1] - clear, False)
    x1, y1 = _out(body[2] + clear, True), _out(body[3] + clear, True)
    for node in found.right + found.wrong:
        footprint.remove(node)
    indent = footprint.child_indent()
    newline = "\r\n" if "\r\n" in indent else "\n"
    text = "\n".join(
        [
            "(fp_rect",
            f"\t(start {x0:g} {y0:g})",
            f"\t(end {x1:g} {y1:g})",
            "\t(stroke",
            f"\t\t(width {LINE_MM:g})",
            "\t\t(type solid)",
            "\t)",
            "\t(fill no)",
            f'\t(layer "{found.side}.CrtYd")',
            ")",
        ]
    )
    rect = sexpr.parse(text).root.relayout(indent.count("\t"), newline)
    shapes = [n for n in footprint.lists() if n.head in _SHAPES + ("property",)]
    footprint.insert_after(rect, shapes[-1] if shapes else None)
    size = f"courtyard {x1 - x0:.2f} x {y1 - y0:.2f} mm"
    if bare:
        return f"{size} on the pad itself (bare pad: nothing is mounted), {found.side}.CrtYd"
    source = "the pads and the body outline" if found.drawn else "the pads"
    return f"{size} drawn round {source}, {CLEARANCE_MM:g} mm clear, on {found.side}.CrtYd"
