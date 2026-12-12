"""F-HOLESYM in the small: where the symbols go, and the holes it must leave to a person.
(The whole flow, judged by KiCad's ERC and DRC, is in test_wizard.)"""

from pathlib import Path

from kicadsanity import holesym, kicadenv, libindex, sexpr
from kicadsanity.project import FootprintUse, Pad

SHEET = """(kicad_sch
\t(version 20250114)
\t(uuid "11111111-2222-3333-4444-555555555555")
\t(paper "A4")
\t(lib_symbols)
\t(rectangle
\t\t(start 20 20)
\t\t(end 150 {bottom})
\t)
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
)
"""

BOARD = """(kicad_pcb
\t(footprint "MountingHole:MountingHole_2.7mm_M2.5_Pad"
\t\t(layer "F.Cu")
\t\t(uuid "aaaa")
\t\t(at 10 10)
\t\t(property "Reference" "H1")
\t\t(attr board_only exclude_from_pos_files exclude_from_bom)
\t\t(pad "1" thru_hole circle
\t\t\t(at 0 0)
\t\t\t(size 5.4 5.4)
\t\t\t(drill 2.7)
\t\t\t(layers "*.Cu" "*.Mask")
\t\t)
\t)
)
"""


def _hole(ref: str = "H1", net: str | None = None) -> FootprintUse:
    pad = Pad("1", "thru_hole", ["*.Cu"], net, None, (5.4, 5.4), 2.7)
    return FootprintUse(ref, "MountingHole_2.7mm_M2.5_Pad",
                        "MountingHole:MountingHole_2.7mm_M2.5_Pad", "F.Cu", "aaaa", None,
                        ["board_only"], [], set(), [pad], {"Description": "a hole"})  # fmt: skip


def _library() -> Path:
    symbols = kicadenv.discover().install.share / "symbols"
    return libindex.stock_symbol_library(symbols, "Mechanical")


def _run(sheet_text: str, hole: FootprintUse):
    sheet, board = sexpr.parse(sheet_text), sexpr.parse(BOARD)
    result = holesym.add_symbols(
        sheet.root, sheet_text, board.root, [hole], _library(), "b.kicad_sch", "Blinky"
    )
    return result, sheet.dumps(), board.dumps()


def test_symbol_goes_below_the_drawing_and_everything_is_linked():
    (done, skipped), sheet, board = _run(SHEET.format(bottom=120), _hole())
    assert [ref for ref, _ in done] == ["H1"] and not skipped
    root = sexpr.parse(sheet).root  # still well-formed
    symbol = next(s for s in root.find_all("symbol"))
    x, y = (float(v) for v in symbol.find("at").atoms()[:2])
    assert y > 120 + 15 and y + 5 < 210 - 15  # under the drawing, inside the frame
    assert symbol.prop("Footprint") == "MountingHole:MountingHole_2.7mm_M2.5_Pad"
    assert symbol.prop("Description") == "a hole"  # as on the board: KiCad compares them
    assert symbol.get("in_bom") == "no"
    flag = root.find("no_connect")
    assert [float(v) for v in flag.find("at").atoms()] == [x, round(y + 2.54, 4)]  # on the pin
    assert any(s.arg(0) == "Mechanical:MountingHole_Pad"
               for s in root.find("lib_symbols").find_all("symbol"))  # fmt: skip
    assert '(text "Mounting holes"' in sheet

    fp = sexpr.parse(board).root.find("footprint")
    assert fp.get("path") == "/" + symbol.get("uuid") and fp.get("sheetfile") == "b.kicad_sch"
    assert "board_only" not in fp.find("attr").atoms()
    assert fp.find("pad").get("net") == "unconnected-(H1-Pad1)"


def test_a_full_sheet_is_left_to_a_person():
    (done, skipped), sheet, board = _run(SHEET.format(bottom=195), _hole())
    # no room below (and none above): nothing is squeezed in, nothing is changed
    assert not done and "place the symbols by hand" in skipped[0][1]
    assert sheet == SHEET.format(bottom=195) and board == BOARD


HAND_PLACED = """(kicad_sch
\t(version 20250114)
\t(uuid "11111111-2222-3333-4444-555555555555")
\t(paper "A4")
\t(lib_symbols)
\t(symbol
\t\t(lib_id "Mechanical:MountingHole")
\t\t(at 150 100 0)
\t\t(unit 1)
\t\t(uuid "ssss")
\t\t(property "Reference" "H1"
\t\t\t(at 150 95 0)
\t\t)
\t\t(property "Value" "MountingHole"
\t\t\t(at 150 97 0)
\t\t)
\t\t(property "Footprint" "MountingHole:MountingHole_2.2mm_M2"
\t\t\t(at 150 100 0)
\t\t)
\t\t(property "Description" "Mounting Hole without connection"
\t\t\t(at 150 100 0)
\t\t)
\t\t(instances
\t\t\t(project "Blinky"
\t\t\t\t(path "/11111111-2222-3333-4444-555555555555"
\t\t\t\t\t(reference "H1")
\t\t\t\t\t(unit 1)
\t\t\t\t)
\t\t\t)
\t\t)
\t)
)
"""


def test_a_hand_placed_symbol_that_disagrees_with_the_board_is_put_right():
    """Seen for real: a pinless MountingHole symbol, with whatever footprint the dialog
    offered (2.2 mm), on a locked 2.7 mm plated hole still flagged 'not in schematic'."""
    hole = _hole()
    assert holesym.needs_repair(hole, "Mechanical:MountingHole",
                                "MountingHole:MountingHole_2.2mm_M2", [])  # fmt: skip
    sheet, board = sexpr.parse(HAND_PLACED), sexpr.parse(BOARD)
    done, skipped = holesym.repair_symbols(sheet.root, HAND_PLACED, board.root, [hole], _library())
    assert [ref for ref, _ in done] == ["H1"] and not skipped

    symbol = sexpr.parse(sheet.dumps()).root.find("symbol")
    assert symbol.get("lib_id") == "Mechanical:MountingHole_Pad"
    assert symbol.prop("Footprint") == hole.fpid  # the board is right: the hole is physical
    assert [p.arg(0) for p in symbol.find_all("pin")] == ["1"]
    assert symbol.find_all("pin")[0] is not symbol.items[-1]  # the pin sits before (instances)
    flag = sheet.root.find("no_connect")
    assert [float(v) for v in flag.find("at").atoms()] == [150.0, 102.54]
    assert symbol.find("at").atoms() == ["150", "100", "0"]  # it stays where it was put

    fp = sexpr.parse(board.dumps()).root.find("footprint")
    assert "board_only" not in fp.find("attr").atoms()
    assert fp.find("pad").get("net") == "unconnected-(H1-Pad1)"

    fixed = _hole()
    fixed.attrs = ["exclude_from_pos_files", "exclude_from_bom"]
    assert not holesym.needs_repair(fixed, "Mechanical:MountingHole_Pad", hole.fpid, ["1"])


def test_a_hole_is_no_placed_part_on_symbol_and_board_alike():
    """Seen for real after hand edits: board 'exclude_from_bom dnp', symbol 'in_pos_files yes'
    and 'dnp no' - KiCad reports the attributes as not matching, and once the footprint is no
    longer board-only it looked like a part with no SMD / through-hole type."""
    flags = "\t\t(unit 1)\n\t\t(in_bom yes)\n\t\t(in_pos_files yes)\n\t\t(dnp no)\n"
    pin = '\t\t(pin "1"\n\t\t\t(uuid "pppp")\n\t\t)\n\t\t(instances'
    sheet_text = (
        HAND_PLACED.replace('"Mechanical:MountingHole")', '"Mechanical:MountingHole_Pad")')
        .replace("\t\t(unit 1)\n", flags)
        .replace("\t\t(instances", pin)
    )
    board_text = BOARD.replace("(attr board_only exclude_from_pos_files exclude_from_bom)",
                               "(attr exclude_from_bom dnp)")  # fmt: skip
    hole = _hole()
    hole.attrs = ["exclude_from_bom", "dnp"]
    assert holesym.flags_differ(hole.attrs, in_bom=False, dnp=False)
    assert holesym.needs_repair(hole, "Mechanical:MountingHole_Pad", hole.fpid, ["1"])

    sheet, board = sexpr.parse(sheet_text), sexpr.parse(board_text)
    symbol = sheet.root.find("symbol")
    symbol.set_prop("Footprint", hole.fpid)
    done, _ = holesym.repair_symbols(sheet.root, sheet_text, board.root, [hole], _library())
    assert "position files" in done[0][1]
    assert [symbol.get(k) for k in ("in_bom", "in_pos_files", "dnp")] == ["no", "no", "no"]
    assert board.root.find("footprint").find("attr").atoms() == [
        "exclude_from_pos_files", "exclude_from_bom"
    ]  # fmt: skip
    assert not holesym.flags_differ(["exclude_from_pos_files", "exclude_from_bom"], False, False)
    # force H1/H2: the board right, the symbol still in the position files
    assert holesym.flags_differ(["exclude_from_pos_files", "exclude_from_bom"], False, False, True)


def test_holes_that_need_a_person():
    (done, skipped), *_ = _run(SHEET.format(bottom=120), _hole(net="GND"))
    assert not done and "connected to GND on the board" in skipped[0][1]
    (done, skipped), *_ = _run(SHEET.format(bottom=120), _hole(ref="Pad_gge2061"))
    assert not done and "not a designator" in skipped[0][1]
