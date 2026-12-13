"""Builds the test board: a small I2C sensor breakout, written the way KiCad's EasyEDA importer
writes a board brought over from EasyEDA. The fix, swap, promotion and wizard tests start from
it (tests/conftest.py, the ``main`` board).

    uv run python tests/boards/make_test_board.py

The parts are EasyEDA library parts (public LCSC parts) as the importer writes them, kept in
easyeda-parts.sexpr without positions or nets. The circuit, the layout and the problems are
this file's own. What an import typically brings, and what the tests look for:

- symbols embedded in the schematic, one copy per placed part (``FDV301N``, ``FDV301N_1``),
  no Footprint field, pins with no electrical type; 'Supplier Part' / 'Supplier' fields
- footprints in no library and not linked to their symbols, no footprint type (SMD/THT)
- paste removed from the resistor pads and drawn as paste-layer zones instead
- loose drilled pads (Pad_gge...) as mounting holes, with no symbol
- 3D models named by a JLC model id, on a path that does not exist
- a text font that is not installed (the resistors' values)
- power that only arrives through connectors: no power flags

and two layout traps for the standard-footprint swap, both checked by KiCad's own DRC:

- R5: an SCL track under it clears the imported pads but not the stock 0603 pads
- Q1: a +3V3 track under its body is clear of the imported pads; the stock SOT-23's pad 3
  reaches under the body and would short it
"""

import json
import uuid
from pathlib import Path

from kicadsanity import sexpr

HERE = Path(__file__).parent
NAME = "I2C Sensor Breakout V1.0"
OUT = HERE / NAME
NS = uuid.UUID("6d2b3c1e-5f0a-4f4e-9a59-1c0de0b0a4d1")
ROOT_UUID = str(uuid.uuid5(NS, "root sheet"))

R10K, R33 = "0603WAF1002T5E", "0603WAF330JT5E"
CONN, FET, ESD = "SM04B-SRSS-TB (LF)(SN)", "FDV301N", "ESD5341N-ES"
QWIIC = "CONN-SMD_4P-P1.00_SM04B-SRSS-TB-LF-SN"
SOT23 = "SOT-23_L2.9-W1.3-P1.90-LS2.4-BR"

# reference, symbol, footprint, board x, y, sheet x, y, nets by pin
PARTS = [
    ("CN1", CONN, QWIIC, 110, 104.5, 30.48, 40.64,
     {"1": "GND", "2": "+3V3", "3": "SDA", "4": "SCL", "5": "GND", "6": "GND"}),
    ("CN2", CONN, QWIIC, 124, 104.5, 30.48, 81.28,
     {"1": "GND", "2": "+3V3", "3": "SDA", "4": "SCL", "5": "GND", "6": "GND"}),
    ("CN3", CONN, QWIIC, 117, 121.5, 30.48, 121.92,
     {"1": "GND", "2": "VCC", "3": "SDA5", "4": "SCL5", "5": "GND", "6": "GND"}),
    ("U1", "VEML3328", "SENSOR-SMD_VEML3328", 117, 104, 223.52, 50.8,
     {"1": "GND", "2": "SDA_S", "3": "SCL_S", "4": "+3V3"}),
    ("C2", "CL10B104KO8NNNC", "C0603", 117, 107, 248.92, 50.8, {"1": "+3V3", "2": "GND"}),
    ("R5", R33, "R0603", 114.5, 110, 177.8, 40.64, {"1": "SDA_S", "2": "SDA"}),
    ("R6", R33, "R0603", 119.5, 110, 177.8, 60.96, {"1": "SCL_S", "2": "SCL"}),
    ("R1", R10K, "R0603", 108, 110, 76.2, 40.64, {"1": "SDA", "2": "+3V3"}),
    ("R2", R10K, "R0603", 111, 110, 91.44, 40.64, {"1": "SCL", "2": "+3V3"}),
    ("R3", R10K, "R0603", 123, 110, 152.4, 96.52, {"1": "SDA5", "2": "VCC"}),
    ("R4", R10K, "R0603", 126, 110, 167.64, 96.52, {"1": "SCL5", "2": "VCC"}),
    ("Q1", FET, SOT23, 112, 115, 106.68, 101.6, {"1": "+3V3", "2": "SDA", "3": "SDA5"}),
    ("Q2", FET, SOT23, 122, 115, 106.68, 139.7, {"1": "+3V3", "2": "SCL", "3": "SCL5"}),
    ("U2", ESD, "DFN1006-2L-RD", 110.5, 119.5, 63.5, 157.48, {"1": "SDA5", "2": "GND"}),
    ("U3", ESD, "DFN1006-2L-RD", 112.3, 119.5, 78.74, 157.48, {"1": "SCL5", "2": "GND"}),
    ("U4", ESD, "DFN1006-2L-RD", 121.7, 119.5, 93.98, 157.48, {"1": "VCC", "2": "GND"}),
    ("C1", "CL10A106KP8NNNC", "C0603", 125, 119.5, 124.46, 157.48, {"1": "VCC", "2": "GND"}),
]  # fmt: skip
HOLES = [(103.5, 103.5), (130.5, 103.5), (103.5, 122.5), (130.5, 122.5)]
OUTLINE = (100, 100, 134, 126)
# The two traps (see above). Each starts on a pad of its own net: a track that touches no pad
# of its net takes the net of whatever pad it ends up under.
TRACKS = [
    ([(110.2468, 110), (110.2468, 111.5), (113, 111.5), (113.5, 110.682), (116, 110.682)],
     "SCL"),  # from R2 pad 1, 0.15 mm under R5's pads
    ([(113.15, 115.95), (111.6, 115.95), (111.6, 113)], "+3V3"),  # from Q1's gate, under it
]  # fmt: skip
POWER = {"GND", "VCC", "+3V3"}

UUID_HEADS = {"property", "fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_text",
              "pad", "zone"}  # fmt: skip


def uid(*key: object) -> str:
    return str(uuid.uuid5(NS, "/".join(map(str, key))))


def num(v: float) -> str:
    text = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def node(text: str) -> sexpr.SList:
    return sexpr.parse(text).root


def templates() -> tuple[dict, dict]:
    root = sexpr.load(HERE / "easyeda-parts.sexpr").root
    return ({f.arg(0): f for f in root.find_all("footprint")},
            {s.arg(0): s for s in root.find_all("symbol")})  # fmt: skip


# -- the board ---------------------------------------------------------------------------


def place(template: sexpr.SList, name: str, ref: str, value: str, x: float, y: float,
          nets: dict[str, str]) -> str:  # fmt: skip
    fp = template.clone()
    fp.set_arg(0, name)
    layer = fp.find("layer")
    fp.insert_after(node(f'(uuid "{uid(ref, "fp")}")'), layer)
    fp.insert_after(node(f"(at {num(x)} {num(y)})"), fp.find("uuid"))
    fp.set_prop("Reference", ref)
    fp.set_prop("Value", value)
    for zone in fp.find_all("zone"):  # zones inside a footprint are in board coordinates
        for xy in (n for n in zone.walk() if n.head == "xy"):
            xy.set_arg(0, num(float(xy.arg(0)) + x))
            xy.set_arg(1, num(float(xy.arg(1)) + y))
    for i, item in enumerate(list(fp.walk())):
        if item.head in UUID_HEADS:
            item.insert_after(node(f'(uuid "{uid(ref, i)}")'))
        if item.head == "pad" and item.arg(0) in nets:
            item.insert_after(node(f'(net "{nets[item.arg(0)]}")'), item.find("layers"))
    return "\t" + fp.relayout(1, "\n").dumps().strip()


def board(fps: dict, syms: dict) -> str:
    out = [BOARD_HEAD]
    for ref, sym, fp, x, y, _sx, _sy, nets in PARTS:
        out.append(place(fps[fp], fp, ref, syms[sym].prop("Value"), x, y, nets))
    for i, (x, y) in enumerate(HOLES, 1):
        name = f"Pad_gge{1000 + i}"
        out.append(place(fps["Pad_gge2564"], name, name, name, x, y, {}))
    for t, (points, net) in enumerate(TRACKS):
        for i, ((x1, y1), (x2, y2)) in enumerate(zip(points, points[1:], strict=False)):
            out.append(f"\t(segment\n\t\t(start {num(x1)} {num(y1)})\n\t\t(end {num(x2)} "
                       f'{num(y2)})\n\t\t(width 0.2)\n\t\t(layer "F.Cu")\n\t\t(net "{net}")'
                       f'\n\t\t(uuid "{uid("track", t, i)}")\n\t)')  # fmt: skip
    x1, y1, x2, y2 = OUTLINE
    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1], strict=True)):
        out.append(f"\t(gr_line\n\t\t(start {num(a[0])} {num(a[1])})\n\t\t(end {num(b[0])} "
                   f"{num(b[1])})\n\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)"
                   f'\n\t\t(layer "Edge.Cuts")\n\t\t(uuid "{uid("edge", i)}")\n\t)')  # fmt: skip
    out.append("\t(embedded_fonts no)\n)\n")
    return "\n".join(out)


# -- the schematic -----------------------------------------------------------------------


def _at(n: sexpr.SList) -> tuple[float, float, int]:
    a = n.find("at").atoms()
    return float(a[0]), float(a[1]), int(float(a[2])) if len(a) > 2 else 0


def pins(sym: sexpr.SList) -> dict[str, tuple[float, float, int]]:
    return {p.find("number").arg(0): _at(p) for p in sym.walk() if p.head == "pin"}


def lib_copy(template: sexpr.SList, name: str, ref: str) -> str:
    sym = template.clone()
    old = sym.arg(0)
    sym.set_arg(0, name)
    for unit in sym.find_all("symbol"):
        unit.set_arg(0, name + unit.arg(0)[len(old):])
    sym.set_prop("Reference", ref)
    return "\t\t" + sym.relayout(2, "\n").dumps().strip()


def instance(sym: sexpr.SList, lib_id: str, ref: str, x: float, y: float) -> str:
    props = []
    for p in sym.find_all("property"):
        px, py, ang = _at(p)
        value = ref if p.arg(0) == "Reference" else p.arg(1)
        kept = [c.clone() for c in p.lists() if c.head in ("hide", "effects")]
        body = "".join("\n\t\t\t" + c.relayout(3, "\n").dumps().strip() for c in kept)
        props.append(f"\t\t(property {sexpr.quote(p.arg(0))} {sexpr.quote(value)}\n"
                     f"\t\t\t(at {num(x + px)} {num(y - py)} {ang})\n\t\t\t(show_name no)\n"
                     f"\t\t\t(do_not_autoplace no){body}\n\t\t)")  # fmt: skip
    pin_list = "".join(f'\n\t\t(pin "{n}"\n\t\t\t(uuid "{uid(ref, "pin", n)}")\n\t\t)'
                       for n in pins(sym))  # fmt: skip
    return (f'\t(symbol\n\t\t(lib_id {sexpr.quote(lib_id)})\n\t\t(at {num(x)} {num(y)} 0)\n'
            "\t\t(unit 0)\n\t\t(body_style 0)\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n"
            "\t\t(on_board yes)\n\t\t(in_pos_files yes)\n\t\t(dnp no)\n"
            f'\t\t(uuid "{uid(ref, "symbol")}")\n' + "\n".join(props) + pin_list
            + f'\n\t\t(instances\n\t\t\t(project "{NAME}"\n\t\t\t\t(path "/{ROOT_UUID}"\n'
            f'\t\t\t\t\t(reference "{ref}")\n\t\t\t\t\t(unit 0)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)')


def label(net: str, x: float, y: float, pin_angle: int, key: str) -> str:
    angle = (pin_angle + 180) % 360  # pointing away from the part
    justify = "right" if angle in (180, 270) else "left"
    return (f'\t(global_label "{net}"\n\t\t(shape bidirectional)\n\t\t(at {num(x)} {num(y)} '
            f"{angle})\n\t\t(fields_autoplaced yes)\n\t\t(effects\n\t\t\t(font\n\t\t\t\t(size "
            f"1.27 1.27)\n\t\t\t)\n\t\t\t(justify {justify})\n\t\t)\n\t\t(uuid "
            f'"{uid(key)}")\n\t\t(property "Intersheetrefs" "${{INTERSHEET_REFS}}"\n\t\t\t(at '
            f"{num(x)} {num(y)} 0)\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)"
            "\n\t\t\t\t)\n\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)\n\t)")


def schematic(syms: dict) -> str:
    libs, placed, used = [], [], {}
    for name in sorted(POWER):
        libs.append(lib_copy(syms[name], name, "#PWR"))
    power_no = 0
    for ref, sym, _fp, _x, _y, sx, sy, nets in PARTS:
        n = used.get(sym, 0)
        used[sym] = n + 1
        name = sym if n == 0 else f"{sym}_{n}"  # the importer's one copy per placed part
        libs.append(lib_copy(syms[sym], name, ref))
        placed.append(instance(syms[sym], name, ref, sx, sy))
        for number, (px, py, ang) in pins(syms[sym]).items():
            x, y, net = sx + px, sy - py, nets[number]
            if net in POWER:
                power_no += 1
                pref = f"#PWR{power_no:02d}"
                (ox, oy, _), = pins(syms[net]).values()
                placed.append(instance(syms[net], net, pref, x - ox, y + oy))
            else:
                placed.append(label(net, x, y, ang, f"{ref}.{number}"))
    head = (f'(kicad_sch\n\t(version 20260306)\n\t(generator "eeschema")\n'
            f'\t(generator_version "10.0")\n\t(uuid "{ROOT_UUID}")\n\t(paper "A4")\n'
            '\t(title_block\n\t\t(title "I2C Sensor Breakout")\n\t\t(date "2026-12-13")\n'
            '\t\t(rev "1.0")\n\t)\n\t(lib_symbols\n')  # fmt: skip
    tail = ('\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n'
            "\t(embedded_fonts no)\n)\n")  # fmt: skip
    return head + "\n".join(libs) + "\n\t)\n" + "\n".join(placed) + "\n" + tail


def project() -> str:
    rules = {"min_clearance": 0.127, "min_copper_edge_clearance": 0.25, "min_hole_clearance": 0.25,
             "min_hole_to_hole": 0.25, "min_through_hole_diameter": 0.3,
             "min_track_width": 0.127, "min_via_annular_width": 0.1, "min_via_diameter": 0.5}
    default = {"name": "Default", "clearance": 0.127, "track_width": 0.127, "via_diameter": 0.6,
               "via_drill": 0.3, "priority": 2147483647}  # fmt: skip
    data = {"board": {"design_settings": {"rules": rules}},
            "meta": {"filename": f"{NAME}.kicad_pro", "version": 3},
            "net_settings": {"classes": [default], "meta": {"version": 4}},
            "sheets": [[ROOT_UUID, "Root"]]}  # fmt: skip
    return json.dumps(data, indent=2) + "\n"


BOARD_HEAD = """(kicad_pcb
	(version 20260206)
	(generator "pcbnew")
	(generator_version "10.0")
	(general
		(thickness 1.6)
		(legacy_teardrops no)
	)
	(paper "A4")
	(layers
		(0 "F.Cu" signal "TopLayer")
		(2 "B.Cu" signal "BottomLayer")
		(9 "F.Adhes" user "F.Adhesive")
		(11 "B.Adhes" user "B.Adhesive")
		(13 "F.Paste" user "TopPasteMaskLayer")
		(15 "B.Paste" user "BottomPasteMaskLayer")
		(5 "F.SilkS" user "TopSilkLayer")
		(7 "B.SilkS" user "BottomSilkLayer")
		(1 "F.Mask" user "TopSolderMaskLayer")
		(3 "B.Mask" user "BottomSolderMaskLayer")
		(17 "Dwgs.User" user "Document")
		(19 "Cmts.User" user "User.Comments")
		(21 "Eco1.User" user "Multi-Layer")
		(23 "Eco2.User" user "Mechanical")
		(25 "Edge.Cuts" user "BoardOutLine")
		(27 "Margin" user)
		(31 "F.CrtYd" user "F.Courtyard")
		(29 "B.CrtYd" user "B.Courtyard")
		(35 "F.Fab" user "3DModel")
		(33 "B.Fab" user "BottomAssembly")
		(39 "User.1" user "DRCError")
		(41 "User.2" user)
		(43 "User.3" user "ComponentShapeLayer")
		(45 "User.4" user "LeadShapeLayer")
		(47 "User.5" user "PinSoldering")
	)
	(setup
		(pad_to_mask_clearance 0)
		(allow_soldermask_bridges_in_footprints no)
		(tenting
			(front yes)
			(back yes)
		)
		(zone_defaults)
		(aux_axis_origin 100 126)
		(pcbplotparams
			(layerselection 0x00000000_00000000_55555555_5755f5ff)
			(plot_on_all_layers_selection 0x00000000_00000000_00000000_00000000)
			(outputformat 1)
			(outputdirectory "Gerber")
		)
	)"""


def main() -> None:
    fps, syms = templates()
    OUT.mkdir(exist_ok=True)
    for suffix, text in ((".kicad_pro", project()), (".kicad_sch", schematic(syms)),
                         (".kicad_pcb", board(fps, syms))):  # fmt: skip
        (OUT / (NAME + suffix)).write_text(text, encoding="utf-8", newline="\n")
    print(f"written: {OUT}")


if __name__ == "__main__":
    main()
