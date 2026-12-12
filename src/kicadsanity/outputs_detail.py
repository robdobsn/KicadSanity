"""What changed inside a fabrication output, in that file's own terms (PLAN-OUTPUTS G2).

Each reader turns one file into rows keyed by something stable - a pad by its reference and
pin, a hole by its size and position, a BOM line by its reference, a net by its name - and
``describe`` turns two such readings into short sentences: *U1 pin 3 moved 0.10 mm*,
*1 hole added: 0.5 mm non-plated at (145.0, -105.0)*, *R5 value 10k -> 4k7*. Only KiCad's own
dialects are read (RS-274X as pcbnew writes it, Excellon as pcbnew writes it, the kicadsexpr
netlist, IPC-D-356, its CSVs and JSON); anything unknown is left as opaque text.

Coordinates are compared at 0.001 mm (the gerber precision): below that is rounding, never a
change.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from . import sexpr

TOLERANCE_MM = 0.001
MAX_LINES = 12  # per file; the rest is "and n more"
# the file's bytes differ, but everything the reader sees is the same: the objects are written
# in another order (a board re-saved by KiCad lists its footprints anew). Not a change.
EQUIVALENT = "same content, written in another order"
NOT_CLASSIFIED = "differs only in a way not classified"


def _fmt(mm: float) -> str:
    return f"{mm:.3f}".rstrip("0").rstrip(".") if abs(mm) >= 0.001 else "0"


def _pos(x: float, y: float) -> str:
    return f"({_fmt(x)}, {_fmt(y)})"


def _capped(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_LINES:
        return lines
    return lines[:MAX_LINES] + [f"... and {len(lines) - MAX_LINES} more"]


def _counts(word: str, added: int, removed: int) -> list[str]:
    out = []
    if added:
        out.append(f"{added} {word}{'' if added == 1 else 's'} added")
    if removed:
        out.append(f"{removed} {word}{'' if removed == 1 else 's'} removed")
    return out


# -- gerber (RS-274X as pcbnew writes it) ------------------------------------------------


@dataclass
class GerberLayer:
    function: str = ""  # TF.FileFunction, e.g. "Copper,L1,Top"
    apertures: dict[str, str] = field(default_factory=dict)  # D-code -> shape description
    pads: dict[tuple[str, str], list[tuple[str, float, float]]] = field(default_factory=dict)
    # (ref, pin) -> [(shape, x, y)]  flashes that carry a TO.P attribute
    flashes: Counter = field(default_factory=Counter)  # (shape, x, y, net, polarity) - others
    draws: Counter = field(default_factory=Counter)  # (shape, x1, y1, x2, y2, net, polarity)
    regions: Counter = field(default_factory=Counter)  # (net, polarity, vertices)
    nets: set[str] = field(default_factory=set)

    @property
    def objects(self) -> int:
        return (
            sum(len(v) for v in self.pads.values())
            + sum(self.flashes.values())
            + sum(self.draws.values())
            + sum(self.regions.values())
        )


_COORD = re.compile(r"^(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0([123])$")
_ADD = re.compile(r"^ADD(\d+)([A-Za-z_]\w*)(?:,(.*))?$")
_FS = re.compile(r"^FSLAX(\d)(\d)Y(\d)(\d)$")


def read_gerber(text: str) -> GerberLayer:
    layer = GerberLayer()
    macros: dict[str, str] = {}
    scale = 1e-6
    in_macro: str | None = None
    macro_lines: list[str] = []
    polarity = "D"
    aperture = ""
    net = ""
    pin: tuple[str, str] | None = None
    x = y = 0
    region: list[tuple] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if in_macro is not None:
            if line.endswith("%"):
                macro_lines.append(line.rstrip("%").rstrip("*"))
                macros[in_macro] = "\n".join(macro_lines)
                in_macro = None
            else:
                macro_lines.append(line.rstrip("*"))
            continue
        if line.startswith("%"):
            body = line.strip("%").rstrip("*")
            if body.startswith("AM"):
                in_macro = body[2:]
                macro_lines = []
                if line.endswith("*%"):  # one-line macro
                    macros[in_macro] = ""
                    in_macro = None
                continue
            if body.startswith("TF.FileFunction,"):
                layer.function = body[len("TF.FileFunction,") :]
            elif body.startswith("FSLAX"):
                m = _FS.match(body)
                if m:
                    scale = 10 ** -int(m.group(2))
            elif body.startswith("MOIN"):
                scale *= 25.4
            elif body.startswith("LP"):
                polarity = body[2:3]
            elif body.startswith("ADD"):
                m = _ADD.match(body)
                if m:
                    code, template, params = m.group(1), m.group(2), m.group(3) or ""
                    shape = f"{template}({macros[template]})" if template in macros else template
                    layer.apertures[code] = f"{shape},{params}" if params else shape
            elif body.startswith("TO.N,"):
                net = body[5:]
            elif body.startswith("TO.P,"):
                parts = body[5:].split(",")
                pin = (parts[0], parts[1]) if len(parts) >= 2 else None
            elif body == "TD":
                net, pin = "", None
            elif body.startswith("TD."):
                what = body[3:]
                if what == "N":
                    net = ""
                elif what == "P":
                    pin = None
            continue
        cmd = line.rstrip("*")
        if cmd == "G36":
            region = []
            continue
        if cmd == "G37":
            if region:
                layer.regions[(net, polarity, _canonical_outline(region))] += 1
                layer.nets.add(net)
            region = None
            continue
        if re.fullmatch(r"D(\d+)", cmd) and int(cmd[1:]) >= 10:
            aperture = layer.apertures.get(cmd[1:], cmd)
            continue
        m = _COORD.match(cmd)
        if not m:
            continue  # G01/G02/G03/G75/M02 and anything else modal
        nx = int(m.group(1)) if m.group(1) is not None else x
        ny = int(m.group(2)) if m.group(2) is not None else y
        i = int(m.group(3)) if m.group(3) is not None else 0
        j = int(m.group(4)) if m.group(4) is not None else 0
        op = m.group(5)

        # keep coordinates as whole micrometres: exact, and 0.001 mm is the tolerance
        def um(v: int, scale: float = scale) -> int:
            return round(v * scale * 1000)

        if region is not None:
            if op in ("1", "2"):
                region.append((um(nx), um(ny), um(i), um(j)) if (i or j) else (um(nx), um(ny)))
        elif op == "3":
            if pin is not None:
                layer.pads.setdefault(pin, []).append((aperture, um(nx) / 1000, um(ny) / 1000))
            else:
                layer.flashes[(aperture, um(nx), um(ny), net, polarity)] += 1
            layer.nets.add(net)
        elif op == "1":
            a, b = (um(x), um(y)), (um(nx), um(ny))
            if i or j:
                key = (aperture, a, b, (um(i), um(j)), net, polarity)
            else:
                key = (aperture, min(a, b), max(a, b), (), net, polarity)
            layer.draws[key] += 1
            layer.nets.add(net)
        x, y = nx, ny
    return layer


def _canonical_outline(points: list[tuple]) -> tuple:
    """A closed outline the same wherever it starts: KiCad may begin a refilled or re-placed
    shape at another vertex (photogate's logo, 2026-10-17: every point the same, read as
    'filled area changed'). Started at its smallest point; a closing repeat dropped first.
    Outlines with arcs are kept as written."""
    pts = list(points)
    if any(len(p) != 2 for p in pts):
        return tuple(pts)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    if not pts:
        return ()
    start = pts.index(min(pts))
    return tuple(pts[start:] + pts[:start])


def _moved_pairs(removed: Counter, added: Counter, same: int) -> tuple[list[float], int, int]:
    """Greedy match of removed and added items whose key[:same] is equal (shape, net...)
    and whose position (key[1], key[2]) differs: distances moved, then the unmatched counts."""
    moved: list[float] = []
    left_removed = Counter(removed)
    left_added = Counter(added)
    for key in list(left_removed):
        while left_removed[key] > 0:
            candidates = [
                k for k in left_added
                if left_added[k] > 0 and k[0] == key[0] and k[3:] == key[3:]
            ]  # fmt: skip
            if not candidates:
                break
            best = min(candidates, key=lambda k: math.dist(k[1:3], key[1:3]))
            moved.append(math.dist(best[1:3], key[1:3]) / 1000)
            left_removed[key] -= 1
            left_added[best] -= 1
    return moved, sum(left_added.values()), sum(left_removed.values())


def _without_net(items: Counter, net_at: int) -> Counter:
    return Counter({k[:net_at] + k[net_at + 1:]: n for k, n in items.items()})


def _geometry_nets(items: Counter, net_at: int) -> dict[tuple, set[str]]:
    out: dict[tuple, set[str]] = {}
    for k in items:
        out.setdefault(k[:net_at] + k[net_at + 1:], set()).add(k[net_at])
    return out


def _only_renamed(a, b) -> bool:
    """Tracks and flashes are the same copper on both sides, whatever their nets are called."""
    return (_without_net(a.draws, 4) == _without_net(b.draws, 4)
            and _without_net(a.flashes, 3) == _without_net(b.flashes, 3))  # fmt: skip


def _renamed_nets(a, b) -> set[tuple[str, str]]:
    """(old name, new name) for nets whose copper is unchanged and only the name differs."""
    pairs: set[tuple[str, str]] = set()
    for items_a, items_b, net_at in ((a.draws, b.draws, 4), (a.flashes, b.flashes, 3)):
        na, nb = _geometry_nets(items_a, net_at), _geometry_nets(items_b, net_at)
        for geo, names in na.items():
            other = nb.get(geo)
            if other and len(names) == 1 and len(other) == 1 and names != other:
                pairs.add((next(iter(names)), next(iter(other))))
    # a name seen going two ways is no rename: something moved
    olds = Counter(o for o, _ in pairs)
    news = Counter(n for _, n in pairs)
    return {(o, n) for o, n in pairs if olds[o] == 1 and news[n] == 1}


def describe_gerber(a_text: str, b_text: str) -> list[str]:
    a, b = read_gerber(a_text), read_gerber(b_text)
    out: list[str] = []
    # pads with a reference and pin: the most telling
    for key in sorted(set(a.pads) | set(b.pads)):
        ref, pin = key
        # a pin may have several pads (a connector's two mounting pads are both "1"): the
        # order they are written in is no difference (CTL-Foot-Dist, 2026-10-17)
        pa, pb = sorted(a.pads.get(key, [])), sorted(b.pads.get(key, []))
        if not pa:
            out.append(f"{ref} pin {pin}: pad added")
        elif not pb:
            out.append(f"{ref} pin {pin}: pad removed")
        elif pa != pb:
            (sa, xa, ya), (sb, xb, yb) = pa[0], pb[0]
            d = math.dist((xa, ya), (xb, yb))
            if sa != sb and d <= TOLERANCE_MM:
                out.append(f"{ref} pin {pin}: pad shape changed")
            elif sa != sb:
                out.append(f"{ref} pin {pin}: pad shape changed and moved {_fmt(d)} mm")
            elif d > TOLERANCE_MM:
                out.append(f"{ref} pin {pin}: moved {_fmt(d)} mm")
    # other flashes (vias, unattributed pads)
    removed, added = a.flashes - b.flashes, b.flashes - a.flashes
    if removed or added:
        moved, n_added, n_removed = _moved_pairs(removed, added, 1)
        if moved:
            plural = "" if len(moved) == 1 else "s"
            out.append(f"{len(moved)} via{plural}/pad{plural} moved (up to {_fmt(max(moved))} mm)")
        out += _counts("via/pad", n_added, n_removed)
    # tracks
    removed, added = a.draws - b.draws, b.draws - a.draws
    if removed or added:
        out += _counts("track segment", sum(added.values()), sum(removed.values()))
    # copper that is where it was, under another net name: KiCad's Update PCB from Schematic
    # adopts its own net names (photogate 2026-10-17: '44 track segments added, 44
    # removed' for not one moved track)
    renamed = _renamed_nets(a, b)
    if renamed:
        if _only_renamed(a, b):
            out = [line for line in out
                   if not re.match(r"\d+ (track segment|via/pad)s? (added|removed)", line)]  # fmt: skip  # noqa: E501
        else:
            renamed = set()  # copper moved too: the counts above say so, no rename is claimed
        out += [f"net {old or '(no net)'} renamed {new or '(no net)'} (same copper)"
                for old, new in sorted(renamed)]  # fmt: skip
    # filled areas
    removed, added = a.regions - b.regions, b.regions - a.regions
    if removed or added:
        nets = sorted({k[0] or "(no net)" for k in list(removed) + list(added)})
        out.append(f"filled area{'' if len(nets) == 1 else 's'} changed: {', '.join(nets)}")
    # nets and apertures
    gone_by_rename = {old for old, _ in renamed}
    came_by_rename = {new for _, new in renamed}
    for net in sorted(b.nets - a.nets - came_by_rename):
        out.append(f"net {net or '(no net)'}: now on this layer")
    for net in sorted(a.nets - b.nets - gone_by_rename):
        out.append(f"net {net or '(no net)'}: no longer on this layer")
    shapes_a, shapes_b = set(a.apertures.values()), set(b.apertures.values())
    if shapes_a != shapes_b and not out:
        out.append(f"aperture list changed ({len(shapes_a)} -> {len(shapes_b)} shapes)")
    if not out:
        pads_a = {k: sorted(v) for k, v in a.pads.items()}
        pads_b = {k: sorted(v) for k, v in b.pads.items()}
        if a.objects and (pads_a, a.flashes, a.draws, a.regions, a.nets, shapes_a) == (
            pads_b, b.flashes, b.draws, b.regions, b.nets, shapes_b
        ):
            return [EQUIVALENT]  # the same objects, written in another order (a re-saved board)
        out.append(f"drawing differs in a way not classified ({a.objects} -> {b.objects} objects)")
    return _capped(out)


# -- Excellon drill (as pcbnew writes it) --------------------------------------------------


def read_excellon(text: str) -> Counter:
    """(size mm, plated, x, y) -> count. Slots (G85) count as one hole at each end."""
    holes: Counter = Counter()
    tools: dict[str, tuple[float, bool]] = {}
    plated = True
    size = 0.0
    inches = False
    current: tuple[float, bool] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("; #@! TA.AperFunction,"):
            plated = "NonPlated" not in line
        elif line == "INCH":
            inches = True
        elif re.fullmatch(r"T\d+C[\d.]+", line):
            code, _, dia = line.partition("C")
            size = float(dia) * (25.4 if inches else 1)
            tools[code] = (round(size, 3), plated)
        elif re.fullmatch(r"T\d+", line):
            current = tools.get(line)
        elif current and (line.startswith("X") or line.startswith("Y")):
            for part in line.split("G85"):
                m = re.match(r"^(?:X(-?[\d.]+))?(?:Y(-?[\d.]+))?", part)
                if m and (m.group(1) or m.group(2)):
                    x = float(m.group(1) or 0) * (25.4 if inches else 1)
                    y = float(m.group(2) or 0) * (25.4 if inches else 1)
                    holes[(current[0], current[1], round(x, 3), round(y, 3))] += 1
    return holes


def describe_excellon(a_text: str, b_text: str) -> list[str]:
    a, b = read_excellon(a_text), read_excellon(b_text)
    out: list[str] = []
    removed, added = a - b, b - a
    # a hole of the same size and plating that moved
    left_removed, left_added = Counter(removed), Counter(added)
    for key in list(left_removed):
        while left_removed[key] > 0:
            same = [k for k in left_added if left_added[k] > 0 and k[:2] == key[:2]]
            if not same:
                break
            best = min(same, key=lambda k: math.dist(k[2:], key[2:]))
            out.append(f"{_fmt(key[0])} mm hole moved {_fmt(math.dist(best[2:], key[2:]))} mm "
                       f"from {_pos(*key[2:])}")  # fmt: skip
            left_removed[key] -= 1
            left_added[best] -= 1
    for word, left in (("added", left_added), ("removed", left_removed)):
        for key, n in sorted(left.items()):
            plating = "plated" if key[1] else "non-plated"
            for _ in range(n):
                out.append(f"hole {word}: {_fmt(key[0])} mm {plating} at {_pos(*key[2:])}")
    total_a, total_b = sum(a.values()), sum(b.values())
    if total_a != total_b:
        out.insert(0, f"holes: {total_a} -> {total_b}")
    return _capped(out) or [EQUIVALENT if a == b else NOT_CLASSIFIED]


# -- CSV: position and BOM ----------------------------------------------------------------


def read_csv_rows(text: str, key: str) -> dict[str, dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text))
    rows: dict[str, dict[str, str]] = {}
    for row in reader:
        k = (row.get(key) or "").strip()
        if k:
            rows[k] = {c: (v or "").strip() for c, v in row.items() if c}
    return rows


def describe_position(a_text: str, b_text: str) -> list[str]:
    a, b = read_csv_rows(a_text, "Ref"), read_csv_rows(b_text, "Ref")
    out: list[str] = []
    for ref in sorted(set(a) | set(b), key=_ref_key):
        ra, rb = a.get(ref), b.get(ref)
        if ra is None:
            out.append(f"{ref}: added ({rb.get('Package', '')} on the {rb.get('Side', '')})")
        elif rb is None:
            out.append(f"{ref}: removed")
        else:
            bits = []
            try:
                d = math.dist(
                    (float(ra["PosX"]), float(ra["PosY"])), (float(rb["PosX"]), float(rb["PosY"]))
                )
                if d > TOLERANCE_MM:
                    bits.append(f"moved {_fmt(d)} mm")
                if abs(float(ra["Rot"]) - float(rb["Rot"])) > 1e-6:
                    bits.append(f"rotated {_fmt(float(ra['Rot']))} -> {_fmt(float(rb['Rot']))}")
            except (KeyError, ValueError):
                pass
            for col, word in (("Side", "side"), ("Package", "package"), ("Val", "value")):
                if ra.get(col) != rb.get(col):
                    bits.append(f"{word} {ra.get(col)} -> {rb.get(col)}")
            if bits:
                out.append(f"{ref}: {', '.join(bits)}")
    return _capped(out) or [EQUIVALENT if a == b else NOT_CLASSIFIED]


def describe_bom(a_text: str, b_text: str) -> list[str]:
    a, b = read_csv_rows(a_text, "Reference"), read_csv_rows(b_text, "Reference")
    out: list[str] = []
    for ref in sorted(set(a) | set(b), key=_ref_key):
        ra, rb = a.get(ref), b.get(ref)
        if ra is None:
            out.append(f"{ref}: added ({rb.get('Value', '')}, {rb.get('Footprint', '')})")
        elif rb is None:
            out.append(f"{ref}: removed ({ra.get('Value', '')})")
        else:
            bits = [
                f"{col} {ra.get(col) or '(empty)'} -> {rb.get(col) or '(empty)'}"
                for col in ra
                if col != "Reference" and ra.get(col) != rb.get(col)
            ]
            if bits:
                out.append(f"{ref}: {', '.join(bits)}")
    return _capped(out) or [EQUIVALENT if a == b else NOT_CLASSIFIED]


def _ref_key(ref: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z_]*)(\d*)(.*)$", ref)
    return (m.group(1), int(m.group(2) or 0), m.group(3)) if m else (ref, 0, "")


# -- netlists: KiCad s-expression (schematic) and IPC-D-356 (board) -----------------------


@dataclass
class Nets:
    nets: dict[str, frozenset[str]] = field(default_factory=dict)  # name -> {"U1.3", ...}
    parts: dict[str, tuple[str, str]] = field(default_factory=dict)  # ref -> (value, footprint)
    fields: dict[str, dict[str, str]] = field(default_factory=dict)  # ref -> its other fields


def read_kicad_netlist(text: str) -> Nets:
    doc = sexpr.parse(text)
    result = Nets()
    comps = doc.root.find("components")
    for comp in comps.find_all("comp") if comps else []:
        ref = comp.find("ref")
        value = comp.find("value")
        fp = comp.find("footprint")
        if ref and ref.arg(0):
            result.parts[ref.arg(0)] = (
                value.arg(0) if value else "",
                fp.arg(0) if fp else "",
            )
            own: dict[str, str] = {}
            holder = comp.find("fields")
            for fld in holder.find_all("field") if holder else []:
                name = fld.find("name")
                if name is not None and name.arg(0):  # (field (name "X") "the value")
                    atoms = [i.value for i in fld.items[1:] if isinstance(i, sexpr.Atom)]
                    own[name.arg(0)] = atoms[0] if atoms else ""
            for prop in comp.find_all("property"):  # the same again, and the last word
                name, val = prop.find("name"), prop.find("value")
                if name is not None and name.arg(0):
                    own[name.arg(0)] = (val.arg(0) if val is not None else "") or ""
            for skip in ("Sheetname", "Sheetfile", "Footprint", "Value", "Reference"):
                own.pop(skip, None)
            result.fields[ref.arg(0)] = own
    nets = doc.root.find("nets")
    for net in nets.find_all("net") if nets else []:
        name = net.find("name")
        pins = set()
        for node in net.find_all("node"):
            ref, pin = node.find("ref"), node.find("pin")
            if ref and pin:
                pins.add(f"{ref.arg(0)}.{pin.arg(0)}")
        result.nets[name.arg(0) if name else ""] = frozenset(pins)
    return result


_D356 = re.compile(r"^3[0-9]7(?P<net>\S+)\s+(?P<ref>\S+)?\s*(?:-(?P<pin>\S+))?")


def read_ipcd356(text: str) -> Nets:
    result = Nets()
    members: dict[str, set[str]] = {}
    for line in text.splitlines():
        if not line.startswith("3"):
            continue
        m = _D356.match(line)
        if not m:
            continue
        net = m.group("net")
        ref, pin = m.group("ref"), m.group("pin")
        if ref and ref != "VIA" and pin:
            members.setdefault(net, set()).add(f"{ref}.{pin}")
        else:
            members.setdefault(net, set())
    result.nets = {n: frozenset(p) for n, p in members.items()}
    return result


def describe_nets(a: Nets, b: Nets) -> list[str]:
    out: list[str] = []
    # a net whose pins are all the same but whose name changed: say so once, not as two nets
    by_pins_a = {pins: name for name, pins in a.nets.items() if pins}
    renamed: dict[str, str] = {}
    for name, pins in b.nets.items():
        old = by_pins_a.get(pins)
        if old and old != name and old not in b.nets and name not in a.nets:
            renamed[old] = name
    for old, new in sorted(renamed.items()):
        out.append(f"net {old} renamed {new} (same pins)")
    for name in sorted(set(a.nets) | set(b.nets)):
        if name in renamed or name in renamed.values():
            continue
        pa, pb = a.nets.get(name), b.nets.get(name)
        if pa is None:
            out.append(f"net {name}: added ({len(pb)} pins)")
        elif pb is None:
            out.append(f"net {name}: removed ({len(pa)} pins)")
        elif pa != pb:
            gained, lost = sorted(pb - pa, key=_ref_key), sorted(pa - pb, key=_ref_key)
            bits = []
            if gained:
                bits.append("gained " + ", ".join(gained[:6]) + (" ..." if len(gained) > 6 else ""))
            if lost:
                bits.append("lost " + ", ".join(lost[:6]) + (" ..." if len(lost) > 6 else ""))
            out.append(f"net {name}: {'; '.join(bits)}")
    for ref in sorted(set(a.parts) | set(b.parts), key=_ref_key):
        pa, pb = a.parts.get(ref), b.parts.get(ref)
        if pa is None:
            out.append(f"{ref}: added ({pb[0]})")
        elif pb is None:
            out.append(f"{ref}: removed ({pa[0]})")
        elif pa != pb:
            bits = []
            if pa[0] != pb[0]:
                bits.append(f"value {pa[0]} -> {pb[0]}")
            if pa[1] != pb[1]:
                bits.append(f"footprint {pa[1] or '(none)'} -> {pb[1] or '(none)'}")
            out.append(f"{ref}: {', '.join(bits)}")
    for ref in sorted(set(a.fields) & set(b.fields), key=_ref_key):
        fa, fb = a.fields[ref], b.fields[ref]
        bits = []
        # empty fields dropped by the dozen (F-BLANKFIELDS: 358 per part on photogate)
        # are one line, not 358
        blank_gone = [n for n in fa if n not in fb and not (fa[n] or "").strip()]
        if len(blank_gone) > 3:
            bits.append(f"{len(blank_gone)} empty fields removed")
        for name in sorted(set(fa) | set(fb)):
            if name not in fb and len(blank_gone) > 3 and name in blank_gone:
                continue
            if name not in fb:
                bits.append(f"field '{name}' removed (was {fa[name] or 'empty'})")
            elif name not in fa:
                bits.append(f"field '{name}' added ({fb[name] or 'empty'})")
            elif fa[name] != fb[name]:
                bits.append(f"{name}: {fa[name] or '(empty)'} -> {fb[name] or '(empty)'}")
        if bits:
            out.append(f"{ref}: {'; '.join(bits)}")
    same = (a.nets, a.parts, a.fields) == (b.nets, b.parts, b.fields)
    return _capped(out) or [EQUIVALENT if same else NOT_CLASSIFIED]


# -- JSON: stats and the gerber job file --------------------------------------------------


def _flatten(data, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            out.update(_flatten(v, f"{prefix}{k}." if prefix or True else k))
    elif isinstance(data, list):
        # a list's order is no difference: stats.json lists the drill-hole groups in the
        # order KiCad met them, which a re-saved board changes (CTL-Foot-Noise, 2026-10-17)
        for n, v in enumerate(sorted(data, key=lambda v: json.dumps(v, sort_keys=True))):
            out.update(_flatten(v, f"{prefix}{n}."))
    else:
        out[prefix.rstrip(".")] = str(data)
    return out


_SKIP_JSON = ("metadata.", "GeneralSpecs.GenerationSoftware", "Header.")


def _loads(text: str):
    """JSON as the recorder normalised it: dropping a dated line that was the last entry of
    an object leaves a trailing comma (stats.json's "copper_area" lines - CTL-Foot-Noise,
    2026-10-17, read as 'not readable as JSON')."""
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


def describe_json(a_text: str, b_text: str) -> list[str]:
    try:
        a, b = _flatten(_loads(a_text)), _flatten(_loads(b_text))
    except ValueError:
        return ["differs (not readable as JSON)"]
    out: list[str] = []
    for key in sorted(set(a) | set(b)):
        if key.startswith(_SKIP_JSON) or "CreationDate" in key:
            continue
        va, vb = a.get(key), b.get(key)
        if va != vb:
            was = va if va is not None else "(absent)"
            now = vb if vb is not None else "(absent)"
            out.append(f"{key}: {was} -> {now}")
    return _capped(out) or [EQUIVALENT]  # every key that counts compared: nothing differs


# -- entry point --------------------------------------------------------------------------


def describe(kind: str, a: bytes, b: bytes) -> list[str]:
    """Short sentences about how B differs from A, for one recorded file of ``kind``
    (see outputs.kind_of). Never raises: an unreadable file is said to be unreadable."""
    ta = a.decode("utf-8", errors="replace")
    tb = b.decode("utf-8", errors="replace")
    try:
        if kind == "gerber":
            return describe_gerber(ta, tb)
        if kind == "drill":
            return describe_excellon(ta, tb)
        if kind == "position":
            return describe_position(ta, tb)
        if kind == "bom":
            return describe_bom(ta, tb)
        if kind == "netlist":
            return describe_nets(read_kicad_netlist(ta), read_kicad_netlist(tb))
        if kind == "ipcd356":
            return describe_nets(read_ipcd356(ta), read_ipcd356(tb))
        if kind in ("stats", "gbrjob"):
            return describe_json(ta, tb)
    except Exception as e:  # a reader tripped on something new: say so, never crash
        return [f"could not read the difference ({type(e).__name__}: {e})"]
    return []
