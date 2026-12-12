"""Fabrication files from two tools compared as boards (liquid-sensor, 2026-11-15: the
KiCad import of an EasyEDA board proven against the files EasyEDA itself made)."""
# ruff: noqa: E501

from kicadsanity import gerbercmp

# EasyEDA: 3.3 digits without a decimal point, leading zeros kept, coordinates from its own origin
EASYEDA_DRILL = """M48
METRIC,LZ,000.000
;FILE_FORMAT=3:3
T01C0.306
T02C1.000
%
G05
G90
T01
X006600Y036100
Y037100
T02
X100000Y001500
M30
"""
# KiCad: decimals, the board's own coordinates
KICAD_DRILL = """M48
METRIC
T1C0.305
T2C1.000
%
G90
T1
X96.6Y-93.9
X96.6Y-92.9
T2
X190.0Y-128.5
M30
"""


def test_easyeda_drill_files_are_read_without_decimal_points():
    holes = gerbercmp.read_drills(EASYEDA_DRILL)
    assert holes == [(0.306, 6.6, 36.1), (0.306, 6.6, 37.1), (1.0, 100.0, 1.5)]  # Y carried over
    assert gerbercmp.read_drills(KICAD_DRILL)[0] == (0.305, 96.6, -93.9)


HEAD = "%FSLAX45Y45*%\n%MOMM*%\n%ADD10R,1.000X0.600*%\n%ADD11C,0.25*%\n%ADD12C,0.000001*%\n%LPD*%\n"


def _gerber(body: str) -> str:
    return HEAD + body + "M02*\n"


def _square(cx: int, cy: int, h: int = 45000) -> str:
    """A pad drawn as a filled area (EasyEDA), 0.9 mm square, centre in 1e-5 mm units."""
    pts = [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h), (cx - h, cy - h)]
    out = "G36*\n" + f"X{pts[0][0]}Y{pts[0][1]}D02*\nG01*\n"
    out += "".join(f"X{x}Y{y}D01*\n" for x, y in pts[1:])
    return out + "G37*\n"


def _sets(tmp_path, paste_in_kicad: bool = True):
    """An EasyEDA-like set (own origin, pads as flashes and areas, vias listed twice) and the
    KiCad-like set of the same board, 90 mm right and 130 mm down."""
    e, k = tmp_path / "easyeda", tmp_path / "kicad"
    e.mkdir()
    k.mkdir()
    # copper: a pad, a track; EasyEDA draws the second pad as an area
    (e / "Gerber_TopLayer.GTL").write_text(_gerber(
        "D10*\nX1000000Y1000000D03*\nD11*\nX1000000Y1000000D02*\nX2000000Y1000000D01*\n"
        + _square(3000000, 1000000)))  # fmt: skip
    (k / "b-TopLayer.gtl").write_text(_gerber(
        "D10*\nX10000000Y-12000000D03*\nD11*\nX10000000Y-12000000D02*\nX11000000Y-12000000D01*\n"
        "%ADD13R,0.900X0.900*%\nD13*\nX12000000Y-12000000D03*\n"
        "D12*\nX12000000Y-12000000D03*\n"))  # KiCad's 1 nm anchor flash: not copper  # fmt: skip
    # paste: EasyEDA as areas, KiCad as pads (or missing, as the raw import had it)
    (e / "Gerber_TopPasteMaskLayer.GTP").write_text(_gerber(_square(1000000, 1000000)))
    (k / "b-TopPasteMaskLayer.gtp").write_text(_gerber(
        "D10*\nX10000000Y-12000000D03*\n" if paste_in_kicad else ""))  # fmt: skip
    # outline
    outline = "D11*\nX{0}Y{1}D02*\nX{2}Y{1}D01*\n"
    (e / "Gerber_BoardOutlineLayer.GKO").write_text(_gerber(outline.format(0, 0, 5000000)))
    (k / "b-BoardOutLine.gm1").write_text(_gerber(outline.format(9000000, -13000000, 14000000)))
    # drill: EasyEDA lists the vias in its plated file and again in a vias file
    (e / "Drill_PTH_Through.DRL").write_text(EASYEDA_DRILL)
    (e / "Drill_PTH_Through_Via.DRL").write_text(EASYEDA_DRILL.replace("T02\nX100000Y001500\n", ""))
    (k / "b.drl").write_text(KICAD_DRILL)
    return e, k


def test_the_same_board_from_two_tools_is_the_same_board(tmp_path):
    e, k = _sets(tmp_path)
    c = gerbercmp.compare(e, k)
    assert c.shift == (90.0, -130.0) and c.drill_shift == (90.0, -130.0)
    by = {r.layer: r for r in c.layers}
    assert by["top copper"].ok and by["outline"].ok and by["top paste"].ok
    assert any("drawn as an outline" in line for line in by["top copper"].lines)
    assert by["drill"].ok and "3 matched" in by["drill"].lines[0]  # each via once
    assert c.same_board
    assert "SAME BOARD" in gerbercmp.report(c, "e", "k")


def test_a_paste_opening_lost_by_the_import_is_a_difference(tmp_path):
    # the raw KiCad import of the liquid sensor had a -100 mm paste margin on 86 pads
    e, k = _sets(tmp_path, paste_in_kicad=False)
    c = gerbercmp.compare(e, k)
    paste = next(r for r in c.layers if r.layer == "top paste")
    assert not paste.ok and any("only in the first: opening" in line for line in paste.lines)
    assert not c.same_board


def test_four_layer_boards_inner_layers_are_compared(tmp_path):
    """robot-proto-a (2026-11-15): EasyEDA names its inner layers .G1/.G2 and writes no X2
    attributes; KiCad says Copper,L2,Inr / L3,Inr / L4,Bot. A layer is placed by its X2
    function when it has one, and by its name only when it has none."""
    track = "D11*\nX0Y0D02*\nX500000Y0D01*\n"
    kicad = lambda fn: f"%TF.FileFunction,{fn}*%\n" + _gerber(track)  # noqa: E731
    files = {"x.G1": _gerber(track), "x.G2": _gerber(track), "x.GBL": _gerber(track)}
    layers = gerbercmp.layers_of(files)
    assert set(layers) == {"inner copper 1", "inner copper 2", "bottom copper"}
    # KiCad's names need not be EasyEDA's: the function decides
    files = {"b-In1_Cu.g2": kicad("Copper,L2,Inr"), "b-In2_Cu.g3": kicad("Copper,L3,Inr"),
             "b-B_Cu.gbl": kicad("Copper,L4,Bot")}
    layers = gerbercmp.layers_of(files)
    assert layers["inner copper 1"] == files["b-In1_Cu.g2"]
    assert layers["inner copper 2"] == files["b-In2_Cu.g3"]
    assert layers["bottom copper"] == files["b-B_Cu.gbl"]
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "x.G1").write_text(_gerber(track))
    # the track is 1 mm shorter in the second set
    (b / "b-In1_Cu.g2").write_text(kicad("Copper,L2,Inr").replace("X500000", "X400000"))
    r = {x.layer: x for x in gerbercmp.compare(a, b).layers}
    assert r["inner copper 1"].judged and not r["inner copper 1"].ok


def test_a_pour_is_judged_with_its_cut_outs():
    """robot-proto-a (2026-11-15): EasyEDA draws a pour as filled areas with clear-polarity
    cut-outs; KiCad's importer kept the filled areas only, so the made board would have had
    the pour over other nets' pads. Every pad and track still matched: only the pour shows it."""
    def square(x0, y0, size):  # in 1e-5 mm units (4.5 format)
        pts = [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size), (x0, y0)]
        return ("G36*\n" + f"X{pts[0][0]}Y{pts[0][1]}D02*\nG01*\n"
                + "".join(f"X{x}Y{y}D01*\n" for x, y in pts[1:]) + "G37*\n")
    pour = square(0, 0, 1000000)  # 10 x 10 mm
    cut = "%LPC*%\n" + square(400000, 400000, 200000) + "%LPD*%\n"  # 2 x 2 mm taken out
    easyeda, imported = _gerber(pour + cut), _gerber(pour)
    p = gerbercmp.compare_pours(easyeda, imported, (0.0, 0.0))
    assert abs(p.first_mm2 - 96) < 0.5 and abs(p.second_mm2 - 100) < 0.5
    assert abs(p.only_second_mm2 - 4) < 0.3 and p.only_first_mm2 < 0.1
    assert p.only_second_mm2 < gerbercmp.POUR_EXTRA_MM2  # 4 mm2: below the call-out ...
    big = "%LPC*%\n" + square(200000, 200000, 400000) + "%LPD*%\n"  # ... 16 mm2 is not
    p = gerbercmp.compare_pours(_gerber(pour + big), imported, (0.0, 0.0))
    assert p.only_second_mm2 > gerbercmp.POUR_EXTRA_MM2
    assert p.worst_second and 2 <= p.worst_second[0][1] <= 8
