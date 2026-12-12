"""What makes two symbols, footprints or 3D models "the same".

Two kinds of difference, kept apart because a person decides differently about them:

* **logical** - changes how the part works or is checked: a symbol's pins (number, name,
  electrical type) and the footprint it names; a footprint's pads, keepout areas and zones,
  courtyard and its type attributes; a model's geometry.
* **style** - everything else: a symbol's drawing, text and where its pins are drawn; a
  footprint's silkscreen, fabrication and user layers, text and model references; how a
  model looks.

"Same thing" means no logical difference. Each entity carries both signatures (short hashes),
so a catalogue can group by either without re-reading files.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter

from . import sexpr, stepgeom

_GRAPHICS = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_text", "fp_text_box")
_SYMBOL_GRAPHICS = ("polyline", "rectangle", "circle", "arc", "bezier", "text", "text_box")
_LOGICAL_LAYERS = ("F.CrtYd", "B.CrtYd")
_ATTRS = ("smd", "through_hole", "board_only", "exclude_from_pos_files", "exclude_from_bom",
          "allow_missing_courtyard", "allow_soldermask_bridges", "dnp")  # fmt: skip


def _num(text: str | None) -> float:
    try:
        return round(float(text or 0), 4)
    except ValueError:
        return 0.0


def _digest(value) -> str:
    return hashlib.sha1(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _points(node: sexpr.SList) -> list:
    out = []
    for key in ("start", "end", "mid", "center"):
        n = node.find(key)
        if n is not None:
            out.append((key, tuple(_num(v) for v in n.atoms()[:2])))
    pts = node.find("pts")
    if pts is not None:
        out.append(
            ("pts", tuple(tuple(_num(v) for v in p.atoms()[:2]) for p in pts.find_all("xy")))
        )
    return out


# -- symbols -------------------------------------------------------------------------------


def _pins(node: sexpr.SList) -> list[sexpr.SList]:
    return [n for n in node.walk() if n.head == "pin" and n.find("number") is not None]


def symbol_logical(node: sexpr.SList) -> dict:
    pins = sorted(
        (
            p.find("number").arg(0) or "",
            (p.get("name") or "").replace("~", ""),
            p.arg(0) or "",
        )
        for p in _pins(node)
    )
    return {"pins": pins, "footprint": node.prop("Footprint") or ""}


def symbol_style(node: sexpr.SList) -> dict:
    pins = sorted(
        (
            p.find("number").arg(0) or "",
            tuple(_num(v) for v in (p.find("at").atoms() if p.find("at") else [])[:3]),
            _num(p.get("length")),
            p.arg(1) or "",
        )
        for p in _pins(node)
    )
    graphics = sorted(
        (
            n.head,
            n.get("layer") or "",
            str(_points(n)),
            n.arg(0) if n.head.startswith("text") else "",
        )
        for n in node.walk()
        if n.head in _SYMBOL_GRAPHICS
    )
    return {"pins": pins, "graphics": graphics}


# -- footprints ----------------------------------------------------------------------------


def footprint_logical(node: sexpr.SList) -> dict:
    pads = []
    for pad in node.find_all("pad"):
        at = [_num(v) for v in (pad.find("at").atoms() if pad.find("at") else [])] + [0.0] * 3
        size = [_num(v) for v in (pad.find("size").atoms() if pad.find("size") else [])]
        drill = pad.find("drill")
        layers = pad.find("layers")
        pads.append(
            (
                pad.arg(0) or "",
                pad.arg(1) or "",
                pad.arg(2) or "",
                tuple(at[:3]),
                tuple(size[:2]),
                tuple(
                    _num(v) if v.replace(".", "").replace("-", "").isdigit() else v
                    for v in (drill.atoms() if drill else [])
                ),  # fmt: skip
                tuple(sorted(layers.atoms())) if layers else (),
            )
        )
    keepouts = sorted(
        (
            str(_points(z.find("polygon") or z)),
            z.find("keepout").dumps() if z.find("keepout") else "",
            tuple(sorted((z.find("layers") or z.find("layer") or sexpr.SList()).atoms())),
        )
        for z in node.find_all("zone")
    )
    courtyard = sorted(
        (n.head, n.get("layer") or "", str(_points(n)))
        for n in node.lists()
        if n.head in _GRAPHICS and (n.get("layer") or "") in _LOGICAL_LAYERS
    )
    attr = node.find("attr")
    attrs = sorted(a for a in (attr.atoms() if attr else []) if a in _ATTRS)
    jumpers = [n.dumps() for n in node.find_all("net_tie_pad_groups")]
    return {"pads": sorted(pads, key=repr), "keepouts": keepouts, "courtyard": courtyard,
            "attrs": attrs, "jumpers": jumpers}  # fmt: skip


def footprint_style(node: sexpr.SList) -> dict:
    graphics = Counter()
    shapes = []
    for n in node.lists():
        if n.head in _GRAPHICS and (n.get("layer") or "") not in _LOGICAL_LAYERS:
            graphics[(n.head, n.get("layer") or "")] += 1
            shapes.append((n.head, n.get("layer") or "", str(_points(n))))
    models = sorted(m.arg(0) or "" for m in node.find_all("model"))
    return {"graphics": {f"{k[0]}@{k[1]}": v for k, v in sorted(graphics.items())},
            "shapes": sorted(shapes), "models": models}  # fmt: skip


# -- 3D models -----------------------------------------------------------------------------


def model_logical(data: bytes) -> str:
    """A hash of the geometry (vertices, rounded, order-free) - the same shape saved twice by
    different tools still matches. Falls back to the bytes for anything that is not STEP."""
    try:
        points = stepgeom.vertices(data)
    except Exception:
        points = ()
    if points:
        return _digest(sorted({tuple(round(v, 2) for v in p) for p in points}))
    return hashlib.sha256(data).hexdigest()[:16]


# -- comparing -----------------------------------------------------------------------------

IDENTICAL, STYLE, LOGICAL = "identical", "style", "logical"


def signatures(kind: str, node: sexpr.SList) -> tuple[str, str]:
    """(logical hash, style hash) for a symbol or footprint node."""
    if kind == "symbol":
        logical, style = symbol_logical(node), symbol_style(node)
        if not logical["pins"]:  # a graphic symbol: its drawing is what it is
            logical = logical | {"drawing": style["graphics"]}
        return _digest(logical), _digest(style)
    logical, style = footprint_logical(node), footprint_style(node)
    if not logical["pads"]:  # a logo, a fiducial's art: the drawing is what it is
        logical = logical | {"drawing": style["shapes"]}
    return _digest(logical), _digest(style)


def compare(kind: str, a: sexpr.SList, b: sexpr.SList) -> tuple[str, list[str]]:
    """(identical | style | logical, what differs - in words a person can act on)."""
    if kind == "symbol":
        la, lb = symbol_logical(a), symbol_logical(b)
        sa, sb = symbol_style(a), symbol_style(b)
    else:
        la, lb = footprint_logical(a), footprint_logical(b)
        sa, sb = footprint_style(a), footprint_style(b)
    notes = _explain(kind, la, lb)
    if notes:
        return LOGICAL, notes
    notes = _explain_style(kind, sa, sb)
    return (STYLE, notes) if notes else (IDENTICAL, [])


def _explain(kind: str, a: dict, b: dict) -> list[str]:
    notes = []
    if kind == "symbol":
        if a["pins"] != b["pins"]:
            only_a = sorted(set(map(tuple, a["pins"])) - set(map(tuple, b["pins"])))
            only_b = sorted(set(map(tuple, b["pins"])) - set(map(tuple, a["pins"])))
            if len(a["pins"]) != len(b["pins"]):
                notes.append(f"{len(a['pins'])} pins here, {len(b['pins'])} there")
            for number, name, kind_ in only_a[:3]:
                other = next((p for p in only_b if p[0] == number), None)
                if other:
                    notes.append(f"pin {number}: {name or '(unnamed)'} {kind_} here, "
                                 f"{other[1] or '(unnamed)'} {other[2]} there")  # fmt: skip
                else:
                    notes.append(f"pin {number} ({name}) only here")
        if a["footprint"] != b["footprint"]:
            notes.append(f"footprint '{a['footprint']}' here, '{b['footprint']}' there")
        return notes
    if a["pads"] != b["pads"]:
        if len(a["pads"]) != len(b["pads"]):
            notes.append(f"{len(a['pads'])} pads here, {len(b['pads'])} there")
        else:
            here = {p[0]: p for p in a["pads"]}
            for p in b["pads"]:
                q = here.get(p[0])
                if q is not None and q != p:
                    fields = (("position", 3), ("size", 4), ("shape", 2), ("drill", 5))
                    what = next((w for w, i in fields if q[i] != p[i]), "layers")
                    notes.append(f"pad {p[0]}: {what} differs")
                    if len(notes) >= 3:
                        break
    if a["keepouts"] != b["keepouts"]:
        notes.append("keepout areas / zones differ")
    if a["courtyard"] != b["courtyard"]:
        notes.append("courtyard differs")
    if a["attrs"] != b["attrs"]:
        notes.append(f"type attributes {a['attrs']} here, {b['attrs']} there")
    if a["jumpers"] != b["jumpers"]:
        notes.append("net-tie / jumper pad groups differ")
    return notes


def _explain_style(kind: str, a: dict, b: dict) -> list[str]:
    notes = []
    if kind == "symbol":
        if a["pins"] != b["pins"]:
            notes.append("pins are drawn in different places or lengths")
        if a["graphics"] != b["graphics"]:
            notes.append("the drawing or text differs")
        return notes
    if a["graphics"] != b["graphics"] or a["shapes"] != b["shapes"]:
        layers = sorted({k.split("@")[1] for k in set(a["graphics"]) ^ set(b["graphics"])})
        notes.append("graphics differ" + (f" on {', '.join(layers)}" if layers else
                                          " (same layers, different shapes)"))  # fmt: skip
    if a["models"] != b["models"]:
        notes.append("3D model reference differs")
    return notes
