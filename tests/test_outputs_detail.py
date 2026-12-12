"""The readers behind 'what changed' in a fabrication output (PLAN-OUTPUTS G2): pure
functions on small hand-written files in KiCad's own dialects. No KiCad needed."""
# ruff: noqa: E501

from kicadsanity import outputs_detail as d

GERBER_HEAD = """%TF.FileFunction,Copper,L1,Top*%
%FSLAX46Y46*%
%MOMM*%
%LPD*%
G01*
%TA.AperFunction,SMDPad,CuDef*%
%ADD10R,0.730000X0.530000*%
%TA.AperFunction,ViaPad*%
%ADD11C,0.600000*%
%TA.AperFunction,Conductor*%
%ADD12C,0.254000*%
"""


def _gerber(pad_x: int = 146000000, via_x: int = 147000000, track_end: int = 147000000,
            region_pts: str = "X1Y1", extra: str = "") -> str:  # fmt: skip
    return (
        GERBER_HEAD
        + f"""D10*
%TO.P,U1,3,GND_3*%
%TO.N,GND*%
X{pad_x}Y-100000000D03*
%TD*%
D11*
%TO.N,GND*%
X{via_x}Y-101000000D03*
%TD*%
%TO.N,GND*%
D12*
X146000000Y-100000000D02*
X{track_end}Y-101000000D01*
%TD*%
%TO.N,GND*%
G36*
X145000000Y-100000000D02*
G01*
X145000000Y-102000000D01*
{region_pts}D01*
X145000000Y-100000000D01*
G37*
%TD*%
{extra}M02*
"""
    )


def test_gerber_reader_sees_pads_vias_tracks_and_regions():
    layer = d.read_gerber(_gerber())
    assert layer.function == "Copper,L1,Top"
    assert layer.pads == {("U1", "3"): [("R,0.730000X0.530000", 146.0, -100.0)]}
    assert sum(layer.flashes.values()) == 1 and sum(layer.draws.values()) == 1
    assert sum(layer.regions.values()) == 1 and layer.nets == {"GND"}
    assert layer.objects == 4


def test_gerber_differences_are_told_in_pad_via_track_and_area_terms():
    same = d.describe_gerber(_gerber(), _gerber())
    assert same == [d.EQUIVALENT]
    # the same objects written in another order (a board KiCad re-saved lists its footprints
    # anew): not a change - VL53L5CX-module, 2026-10-17, every layer read as "changed"
    reordered = _gerber().replace(
        "D10*\n%TO.P,U1,3,GND_3*%\n%TO.N,GND*%\nX146000000Y-100000000D03*\n%TD*%\n", ""
    ).replace("M02*", "D10*\n%TO.P,U1,3,GND_3*%\n%TO.N,GND*%\nX146000000Y-100000000D03*\n%TD*%\nM02*")
    assert reordered != _gerber() and d.describe_gerber(_gerber(), reordered) == [d.EQUIVALENT]
    moved_pad = d.describe_gerber(_gerber(), _gerber(pad_x=146100000))
    assert moved_pad == ["U1 pin 3: moved 0.1 mm"]
    moved_via = d.describe_gerber(_gerber(), _gerber(via_x=147250000))
    assert moved_via == ["1 via/pad moved (up to 0.25 mm)"]
    track = d.describe_gerber(_gerber(), _gerber(track_end=148000000))
    assert track == ["1 track segment added", "1 track segment removed"]
    area = d.describe_gerber(_gerber(), _gerber(region_pts="X146000000Y-102000000"))
    assert area == ["filled area changed: GND"]
    new_net = d.describe_gerber(_gerber(), _gerber(extra="D11*\n%TO.N,VCC*%\nX1Y1D03*\n%TD*%\n"))
    assert new_net == ["1 via/pad added", "net VCC: now on this layer"]
    # below the tolerance is not a move: the same drawing
    assert d.describe_gerber(_gerber(), _gerber(pad_x=146000400)) == [d.EQUIVALENT]
    # a pin with two pads (a connector's mounting pads are both "1"), written in the other
    # order after a re-save: not a move (CTL-Foot-Dist, 2026-10-17: "J1 pin 1 moved 4.088 mm")
    second = "D10*\n%TO.P,U1,3,GND_3*%\n%TO.N,GND*%\nX150000000Y-100000000D03*\n%TD*%\n"
    first = "D10*\n%TO.P,U1,3,GND_3*%\n%TO.N,GND*%\nX146000000Y-100000000D03*\n%TD*%\n"
    one_way = _gerber(extra=second)
    other_way = one_way.replace(first, "").replace("M02*", first + "M02*")
    assert d.describe_gerber(one_way, other_way) == [d.EQUIVALENT]


DRILL = """M48
; DRILL file KiCad 10.0.1 date 2026-09-28T11:11:18
FMAT,2
METRIC
; #@! TA.AperFunction,Plated,PTH,ViaDrill
T1C0.300
; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill
T2C0.500
%
G90
G05
T1
X146.71Y-102.362
X147.142Y-106.909
T2
X145.0Y-105.0
M30
"""


def test_excellon_holes_added_removed_and_moved():
    holes = d.read_excellon(DRILL)
    assert holes == {(0.3, True, 146.71, -102.362): 1, (0.3, True, 147.142, -106.909): 1,
                     (0.5, False, 145.0, -105.0): 1}  # fmt: skip
    added = d.describe_excellon(
        DRILL, DRILL.replace("X145.0Y-105.0\n", "X145.0Y-105.0\nX140.0Y-105.0\n")
    )
    assert added == ["holes: 3 -> 4", "hole added: 0.5 mm non-plated at (140, -105)"]
    moved = d.describe_excellon(DRILL, DRILL.replace("X145.0Y-105.0", "X145.2Y-105.0"))
    assert moved == ["0.5 mm hole moved 0.2 mm from (145, -105)"]
    resized = d.describe_excellon(DRILL, DRILL.replace("T2C0.500", "T2C0.600"))
    assert resized == ["hole added: 0.6 mm non-plated at (145, -105)",
                       "hole removed: 0.5 mm non-plated at (145, -105)"]  # fmt: skip


POS = """Ref,Val,Package,PosX,PosY,Rot,Side
"C2","100nF","C_0603_1608Metric",145.000000,-101.549200,180.000000,bottom
"U1","MIC","LGA-5",146.000000,-104.000000,90.000000,bottom
"""


def test_position_changes_per_reference():
    moved = d.describe_position(
        POS, POS.replace("145.000000,-101.549200", "145.100000,-101.549200")
    )
    assert moved == ["C2: moved 0.1 mm"]
    turned = d.describe_position(POS, POS.replace("90.000000,bottom", "0.000000,top"))
    assert turned == ["U1: rotated 90 -> 0, side bottom -> top"]
    gone = d.describe_position(
        POS, POS.splitlines(keepends=True)[0] + POS.splitlines(keepends=True)[1]
    )
    assert gone == ["U1: removed"]
    new = d.describe_position(POS, POS + '"H1","","MountingHole",1,2,0,top\n')
    assert new == ["H1: added (MountingHole on the top)"]


BOM = """"Reference","Value","Footprint","MPN","LCSC","DNP"
"C2","100nF","Capacitor_SMD:C_0603_1608Metric","","",""
"R5","10k","Resistor_SMD:R_0603_1608Metric","","C25804",""
"""


def test_bom_changes_per_reference():
    assert d.describe_bom(BOM, BOM.replace('"R5","10k"', '"R5","4k7"')) == ["R5: Value 10k -> 4k7"]
    assert d.describe_bom(BOM, BOM.replace('"C25804",""', '"C25804","DNP"')) == [
        "R5: DNP (empty) -> DNP"
    ]
    assert d.describe_bom(
        BOM, BOM.splitlines(keepends=True)[0] + BOM.splitlines(keepends=True)[1]
    ) == ["R5: removed (10k)"]


NETLIST = """(export (version "E")
  (design (source "x") (date "y") (tool "Eeschema 10.0.1"))
  (components
    (comp (ref "R1") (value "10k") (footprint "Resistor_SMD:R_0603_1608Metric"))
    (comp (ref "U1") (value "MIC") (footprint "Shared:LGA-5")))
  (nets
    (net (code "1") (name "GND") (class "Default")
      (node (ref "R1") (pin "1") (pintype "passive"))
      (node (ref "U1") (pin "3") (pintype "power_in")))
    (net (code "2") (name "Net-(R1-Pad2)") (class "Default")
      (node (ref "R1") (pin "2") (pintype "passive"))
      (node (ref "U1") (pin "1") (pintype "output")))))
"""


def test_kicad_netlist_changes_are_nets_and_parts():
    a = d.read_kicad_netlist(NETLIST)
    assert a.nets == {
        "GND": frozenset({"R1.1", "U1.3"}),
        "Net-(R1-Pad2)": frozenset({"R1.2", "U1.1"}),
    }
    assert a.parts["U1"] == ("MIC", "Shared:LGA-5")
    renamed = NETLIST.replace('(name "Net-(R1-Pad2)")', '(name "DATA")')
    assert d.describe_nets(a, d.read_kicad_netlist(renamed)) == [
        "net Net-(R1-Pad2) renamed DATA (same pins)"
    ]
    rewired = NETLIST.replace(
        '(node (ref "U1") (pin "1") (pintype "output"))',
        '(node (ref "U1") (pin "2") (pintype "output"))',
    )
    assert d.describe_nets(a, d.read_kicad_netlist(rewired)) == [
        "net Net-(R1-Pad2): gained U1.2; lost U1.1"
    ]
    revalued = NETLIST.replace('(value "10k")', '(value "4k7")')
    assert d.describe_nets(a, d.read_kicad_netlist(revalued)) == ["R1: value 10k -> 4k7"]


D356 = """P  CODE 00
P  UNITS CUST 0
317GND              VIA        MD0118PA00X+002642Y+003007X0236Y0000R000S
327GND              J4    -1          A02X+003071Y+002297X0591Y1181R180S1
327PDM_D            U1    -1          A02X+002298Y+002785X0287Y0209R180S1
327GND              U1    -3          A02X+002157Y+002135X0000Y0000R270S1
327GND              U1    -3          A02X+002135Y+001780X0000Y0000R000S1
999
"""


def test_ipcd356_reads_board_nets_by_pad():
    nets = d.read_ipcd356(D356).nets
    assert nets == {"GND": frozenset({"J4.1", "U1.3"}), "PDM_D": frozenset({"U1.1"})}
    swapped = D356.replace("327PDM_D            U1    -1", "327GND              U1    -1")
    assert d.describe_nets(d.read_ipcd356(D356), d.read_ipcd356(swapped)) == [
        "net GND: gained U1.1",
        "net PDM_D: removed (1 pins)",
    ]


def test_stats_area_noise_is_not_a_change():
    """KiCad's area figures differ between two exports of the same file (10.0.1), so the
    normalisation leaves them out; counts still count."""
    from kicadsanity import outputs

    def stats(area: str, copper: str, density: str, vias: int) -> bytes:
        lines = [
            "{",
            '  "board": {',
            f'    "area": "{area} mm2",',
            f'    "front_copper_area": "{copper} mm2",',
            f'    "back_component_density": "{density}"',
            "  },",
            '  "vias": {',
            f'    "through": {vias}',
            "  }",
            "}",
        ]
        return "\n".join(lines).encode()

    a = stats("2754.986", "1.0", "2.2", 2)
    b = stats("2755.028", "1.1", "2.3", 2)
    assert outputs.normalised(a, "stats") == outputs.normalised(b, "stats")
    c = stats("2755.028", "1.0", "2.2", 3)
    assert outputs.normalised(a, "stats") != outputs.normalised(c, "stats")


def test_json_stats_report_each_changed_number():
    a = '{"metadata": {"date": "1"}, "vias": {"through": 2}, "pads": {"smd": 14}}'
    b = '{"metadata": {"date": "2"}, "vias": {"through": 3}, "pads": {"smd": 14}}'
    assert d.describe_json(a, b) == ["vias.through: 2 -> 3"]
    assert d.describe("stats", a.encode(), b.encode()) == ["vias.through: 2 -> 3"]
    assert d.describe("svg", b"", b"") == []
    assert d.describe("gerber", b"garbage", b"%FSLAX46Y46*%\n")[0].startswith("drawing differs")


def test_fields_are_read_in_both_forms_the_netlist_writes_them():
    text = NETLIST.replace(
        '(comp (ref "U1") (value "MIC")',
        '(comp (ref "U1") (value "MIC") (fields (field (name "Maker") "Seeed") (field (name "Datasheet")))',
    )
    assert d.read_kicad_netlist(text).fields["U1"] == {"Maker": "Seeed", "Datasheet": ""}


def test_a_changed_field_of_a_part_is_named():
    """Seen for real: U1's maker's number corrected - the netlist was the one file that
    changed, and the comparison could not say how."""
    a = NETLIST.replace(
        '(comp (ref "U1") (value "MIC")',
        '(comp (ref "U1") (value "MIC") (property (name "Manufacturer Part") (value "XIAO NRF52840")) (property (name "Supplier") (value "Mouser")) (property (name "Sheetfile") (value "a.kicad_sch"))',
    )
    b = (
        a.replace('(value "XIAO NRF52840")', '(value "102010550")')
        .replace(
            '(property (name "Supplier") (value "Mouser"))',
            '(property (name "Mouser #") (value "713-1"))',
        )
        .replace('(value "a.kicad_sch")', '(value "b.kicad_sch")')
    )
    assert d.describe_nets(d.read_kicad_netlist(a), d.read_kicad_netlist(b)) == [
        "U1: Manufacturer Part: XIAO NRF52840 -> 102010550; field 'Mouser #' added (713-1); "
        "field 'Supplier' removed (was Mouser)"
    ]


def test_copper_under_a_renamed_net_is_a_rename_not_tracks_added_and_removed():
    """photogate (2026-10-17): after KiCad's Update PCB from Schematic adopted its own net
    names, the comparison said '44 track segments added, 44 removed' and listed nets coming
    and going - for not one moved track."""
    track = "%TO.N,{net}*%\nD12*\nX150000000Y-100000000D02*\nX151000000Y-100000000D01*\n%TD*%\n"
    before = _gerber(extra=track.format(net="/Net-(U2-NRST)"))
    after = _gerber(extra=track.format(net="Net-(U1-NRST)"))
    assert d.describe_gerber(before, after) == ["net /Net-(U2-NRST) renamed Net-(U1-NRST) (same copper)"]
    # a track that really moved is still a move, even with a rename beside it
    moved = after.replace("X151000000Y-100000000D01*", "X152000000Y-100000000D01*")
    told = d.describe_gerber(before, moved)
    assert "1 track segment added" in told and not any("renamed" in line for line in told)


def test_an_outline_that_starts_at_another_corner_is_the_same_outline():
    a = _gerber(region_pts="X146000000Y-102000000D01*\nX146000000Y-100000000")
    # the same square, written from its second corner
    b = a.replace(
        "X145000000Y-100000000D02*\nG01*\nX145000000Y-102000000D01*\nX146000000Y-102000000D01*\n"
        "X146000000Y-100000000D01*\nX145000000Y-100000000D01*",
        "X145000000Y-102000000D02*\nG01*\nX146000000Y-102000000D01*\nX146000000Y-100000000D01*\n"
        "X145000000Y-100000000D01*\nX145000000Y-102000000D01*",
    )
    assert a != b
    assert d.describe_gerber(a, b) == [d.EQUIVALENT]
