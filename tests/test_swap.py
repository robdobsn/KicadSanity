"""Footprint swaps to stock KiCad parts: rules, pin renumbering, and KiCad-judged safety."""

import subprocess
from pathlib import Path

import pytest

from kicadsanity import fixes, kicadenv, sexpr, swap
from kicadsanity.project import FootprintUse, Pad
from kicadsanity.scan import scan_project


def _fp(ref: str, name: str, pads: int) -> FootprintUse:
    pad = Pad("1", "smd", ["F.Cu"], None, None)
    return FootprintUse(ref, "", name, "F.Cu", "u-" + ref, None, [], [], set(), [pad] * pads, {})


def test_rules_match_on_name_reference_and_pad_count():
    rules = swap.default_rules()

    def pick(fp):
        return next((r.stock for r in rules if r.matches(fp)), None)

    assert pick(_fp("R1", "R0603", 2)) == "Resistor_SMD:R_0603_1608Metric"
    assert pick(_fp("C1", "C0603", 2)) == "Capacitor_SMD:C_0603_1608Metric"
    assert pick(_fp("L1", "R0603", 2)) is None  # reference says it is not a resistor
    assert pick(_fp("Q1", "SOT-23_L2.9-W1.3-P1.90-LS2.4-BR", 3)) == "Package_TO_SOT_SMD:SOT-23"
    assert pick(_fp("U9", "SOT-23-5_L3.0-W1.7", 5)) is None
    assert "BM04B" in pick(_fp("CN5", "CONN-SMD_BM04B-SRSS-TB", 6))
    assert pick(_fp("CN5", "CONN-SMD_BM04B-SRSS-TB", 4)) is None  # wrong pad count
    # deliberately no rule: the stock test point adds silkscreen and a courtyard
    assert pick(_fp("TP1", "ROUND_1MM_PAD_NO_SILK", 1)) is None


SHEET = """(kicad_sch
\t(lib_symbols
\t\t(symbol "CONN"
\t\t\t(symbol "CONN_0_0"
\t\t\t\t(pin passive line (at 0 0 0) (length 2.54) (name "0") (number "0"))
\t\t\t\t(pin passive line (at 0 2.54 0) (length 2.54) (name "1") (number "1"))
\t\t\t)
\t\t)
\t\t(symbol "SHARED"
\t\t\t(symbol "SHARED_0_0"
\t\t\t\t(pin passive line (at 0 0 0) (length 2.54) (name "A") (number "P$1"))
\t\t\t)
\t\t)
\t)
\t(symbol
\t\t(lib_id "CONN")
\t\t(property "Reference" "CN1")
\t\t(pin "0" (uuid "a"))
\t\t(pin "1" (uuid "b"))
\t)
\t(symbol
\t\t(lib_id "SHARED")
\t\t(property "Reference" "TP1")
\t\t(pin "P$1" (uuid "c"))
\t)
\t(symbol
\t\t(lib_id "SHARED")
\t\t(property "Reference" "TP2")
\t\t(pin "P$1" (uuid "d"))
\t)
)
"""


def test_pins_follow_renumbered_pads_without_moving():
    doc = sexpr.parse(SHEET)
    refused = swap.renumber_pins(doc.root, {"CN1": {"0": "MP", "1": "1"}})
    assert refused == []
    text = doc.dumps()
    assert '(pin "MP" (uuid "a"))' in text and '(pin "1" (uuid "b"))' in text
    assert '(name "0") (number "MP")' in text  # number changed; name and position untouched
    assert text.count("(at 0 0 0)") == 2


def test_shared_embedded_symbol_is_not_renumbered_for_only_one_user():
    doc = sexpr.parse(SHEET)
    assert swap.renumber_pins(doc.root, {"TP1": {"P$1": "1"}}) == ["TP1"]  # TP2 shares it
    assert doc.dumps() == SHEET
    assert swap.renumber_pins(doc.root, {"TP1": {"P$1": "1"}, "TP2": {"P$1": "1"}}) == []
    assert doc.dumps().count('"P$1"') == 0


LIBRARY_FP = """(footprint "X"
\t(layer "F.Cu")
\t(fp_line (start 0 0) (end 1 0) (layer "F.SilkS"))
\t(pad "1" smd rect (at 0.4249 -0.6751 180) (size 0.45 0.95) (layers "F.Cu" "F.Mask"))
\t(pad "2" smd rect (at -0.4249 0.6751 180) (size 0.45 0.95) (layers "F.Cu" "F.Mask"))
)"""


def _on_board(text: str, turned: int = 90, layer: str = "F.Cu") -> sexpr.SList:
    """The same footprint as a board file holds it: placed, and pad angles include the turn."""
    text = text.replace('(layer "F.Cu")', f'(layer "{layer}")\n\t(at 100 50 {turned})', 1)
    return sexpr.parse(text.replace(" 180)", f" {(180 + turned) % 360})")).root


def test_rounding_is_not_a_difference_but_a_changed_pad_is():
    library = sexpr.parse(LIBRARY_FP).root
    assert swap.library_difference(_on_board(LIBRARY_FP), library) == []
    # a rotated placement costs a digit: KiCad calls that a mismatch, a person would not
    nudged = LIBRARY_FP.replace("0.4249 -0.6751", "0.4248 -0.6752")
    assert swap.library_difference(_on_board(nudged), library) == []

    wider = swap.library_difference(_on_board(LIBRARY_FP.replace("0.45 0.95", "0.75 0.95", 1)),
                                    library)  # fmt: skip
    assert wider == ["pad 1 width: board 0.75, library 0.45"]
    no_silk = LIBRARY_FP.replace('\t(fp_line (start 0 0) (end 1 0) (layer "F.SilkS"))\n', "")
    assert "drawing on F.SilkS differs" in swap.library_difference(_on_board(no_silk), library)[0]


def test_the_same_outline_drawn_another_way_is_the_same_drawing():
    """The user's current-voltage-power (2026-10-03): KiCad now draws the fab outline as a
    rectangle; boards made earlier have it as a four-point polygon - or four lines."""
    rect = ('\t(fp_rect (start -0.8 -0.4) (end 0.8 0.4) (stroke (width 0.1) (type solid)) '
            '(fill no) (layer "F.Fab"))\n)')
    poly = ('\t(fp_poly (pts (xy 0.8 -0.4) (xy 0.8 0.4) (xy -0.8 0.4) (xy -0.8 -0.4)) '
            '(stroke (width 0.1) (type solid)) (fill no) (layer "F.Fab"))\n)')
    lines = "".join(f'\t(fp_line (start {a}) (end {b}) (layer "F.Fab"))\n' for a, b in (
        ("-0.8 -0.4", "0.8 -0.4"), ("0.8 -0.4", "0.8 0.4"), ("0.8 0.4", "-0.8 0.4"),
        ("-0.8 0.4", "-0.8 -0.4"))) + ")"  # fmt: skip
    library = sexpr.parse(LIBRARY_FP[:-1] + rect).root
    assert swap.library_difference(_on_board(LIBRARY_FP[:-1] + poly), library) == []
    assert swap.library_difference(_on_board(LIBRARY_FP[:-1] + lines), library) == []
    assert swap.library_difference(_on_back(LIBRARY_FP[:-1] + poly), library) == []
    bigger = poly.replace("0.8", "0.9")
    said = swap.library_difference(_on_board(LIBRARY_FP[:-1] + bigger), library)
    assert "F.Fab differs" in said[0]


def _on_back(text: str, turned: int = 180) -> sexpr.SList:
    """The footprint on the back, as KiCad's board file holds it: mirrored - pad y negated,
    pad angles turned the other way (plus the placement's turn), F. and B. layers swapped."""
    placed = text.replace('(layer "F.Cu")', f'(layer "B.Cu")\n\t(at 100 50 {turned})', 1)
    board = sexpr.parse(placed).root
    for pad in board.find_all("pad"):
        x, y, angle = (float(v) for v in pad.find("at").atoms())
        pad.find("at").set_arg(1, f"{-y:g}")
        pad.find("at").set_arg(2, f"{(-angle + turned) % 360:g}")
    return sexpr.parse(board.dumps().replace('"F.', '"B.')).root


def test_a_part_on_the_back_is_compared_as_well():
    """2026-10-02: 'What is the thing about the back of the board? Is this not checked the
    same way as the front?' - it was not: every back-side part was left as 'your call'."""
    library = sexpr.parse(LIBRARY_FP).root
    assert swap.library_difference(_on_back(LIBRARY_FP), library) == []
    assert swap.library_difference(_on_back(LIBRARY_FP, turned=90), library) == []
    wider = _on_back(LIBRARY_FP.replace("0.45 0.95", "0.75 0.95", 1))
    assert swap.library_difference(wider, library) == ["pad 1 width: board 0.75, library 0.45"]
    # an arc mirrored onto the back runs the other way round (plant-growth's U3/U4,
    # 2026-10-26: their courtyard ends were called a difference): the same arc
    arc = '\t(fp_arc (start %s) (mid %s) (end %s) (layer "F.CrtYd"))\n)'
    library_arc = sexpr.parse(LIBRARY_FP[:-1] + arc % ("3 7", "0 10", "-3 7")).root
    as_kicad_keeps_it = _on_back(LIBRARY_FP[:-1] + arc % ("-3 -7", "0 -10", "3 -7"))
    assert swap.library_difference(as_kicad_keeps_it, library_arc) == []
    other_arc = _on_back(LIBRARY_FP[:-1] + arc % ("-3 -7", "0 -11", "3 -7"))
    assert "F.CrtYd differs" in swap.library_difference(other_arc, library_arc)[0]
    # not mirrored (pads where a front-side part has them) is a real difference on the back
    front = _on_board(LIBRARY_FP, turned=180).dumps()
    flat = sexpr.parse(front.replace('"F.Cu"', '"B.Cu"', 1)).root
    assert any("y" in d for d in swap.library_difference(flat, library))


def test_attributes_are_said_and_the_model_folder_version_is_no_difference():
    # KiCad's SolderWirePad: now out of the BOM and the placement file, earlier an SMD part
    board = _on_back(LIBRARY_FP.replace('(layer "F.Cu")', '(layer "F.Cu")\n\t(attr smd)', 1))
    attrs = '(layer "F.Cu")\n\t(attr exclude_from_pos_files exclude_from_bom)'
    library = sexpr.parse(LIBRARY_FP.replace('(layer "F.Cu")', attrs, 1)).root
    assert swap.library_difference(board, library) == []  # the same pads and drawing ...
    assert swap.attribute_change(board, library) == (  # ... and what a fresh copy changes
        "its attributes change with it: no longer an SMD part, now left out of the BOM, "
        "now left out of the placement (pick-and-place) file"
    )
    assert swap.attribute_change(library, library) == ""
    model = '\t(model "${KICAD%s_3DMODEL_DIR}/R.3dshapes/R_0603.step")\n)'
    old = _on_board(LIBRARY_FP[:-1] + model % "8")
    assert swap.library_difference(old, sexpr.parse(LIBRARY_FP[:-1] + model % "10").root) == []
    # ... and KiCad's libraries moved from .wrl to .step: the same model (VL53L5CX-module's
    # six 0603 parts were held back from a refresh by nothing else, 2026-10-17)
    wrl = _on_board(LIBRARY_FP[:-1] + (model % "8").replace(".step", ".wrl"))
    assert swap.library_difference(wrl, sexpr.parse(LIBRARY_FP[:-1] + model % "10").root) == []
    # ... and a library that embedded the file a board still names by path: the same model
    embedded = sexpr.parse(LIBRARY_FP[:-1] + '\t(model "kicad-embed://X_1.stp")\n)').root
    by_path = _on_board(LIBRARY_FP[:-1] + '\t(model "../lib/Misc.3dshapes/X_1.stp")\n)')
    assert swap.library_difference(by_path, embedded) == []
    # ... and an embedded copy's name has underscores for the file name's spaces (J5 on
    # photogate, 2026-10-17)
    spaced = _on_board(LIBRARY_FP[:-1] + '\t(model "../lib/Misc.3dshapes/Mag Conn v6.step")\n)')
    under = sexpr.parse(LIBRARY_FP[:-1] + '\t(model "kicad-embed://Mag_Conn_v6.step")\n)').root
    assert swap.library_difference(spaced, under) == []
    other = sexpr.parse(LIBRARY_FP[:-1] + (model % "10").replace("R_0603", "R_0805")).root
    assert swap.library_difference(wrl, other) == ["3D model: board ['r_0603'], library ['r_0805']"]


# -- on the real boards, with real KiCad ------------------------------------------------


def _commit_all(path: Path) -> None:
    steps = (
        ["init", "-b", "main"],
        ["config", "user.email", "t@example.com"],
        ["config", "user.name", "T"],
        ["add", "."],
        ["commit", "-m", "as imported"],
    )
    for args in steps:
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


@pytest.fixture
def env():
    return kicadenv.discover()


def test_worker_never_blocks_on_a_kicad_dialog(imported_boards, env, tmp_path):
    """The Main board uses a font that is not installed. KiCad's Python reports that with a
    modal 'Message' dialog, which would hang the job until someone clicks OK."""
    board = next(imported_boards["main"].glob("*.kicad_pcb"))
    job, result = tmp_path / "job.json", tmp_path / "result.json"
    job.write_text('{"swaps": []}')
    cmd = [env.install.python, swap.WORKER, board, tmp_path / "out.kicad_pcb", job, result]
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True, timeout=60)
    assert result.is_file()  # finished on its own: nothing was waiting for a click


def test_main_board_swaps_are_judged_by_kicad(imported_boards, env):
    project = imported_boards["main"]
    _commit_all(project)
    plan = fixes.plan_project(project, env, ["F-SWAP"])
    done = {a.target for a in plan.actions}
    refused = {a.target: a.description for a in plan.skipped}

    holes = {ref for ref in done if ref.startswith("Pad_gge")}
    assert {"R1", "R2", "R3", "R4", "R6", "C1", "C2", "Q2", "CN1", "CN2", "CN3"} == done - holes

    # the four loose drilled pads (no symbol) become stock mounting holes of the same drill
    # AND land, with references a person can read, numbered by position
    assert len(holes) == 4
    described = sorted(a.description for a in plan.actions if a.target in holes)
    assert all("MountingHole:MountingHole_2.7mm_M2.5_ISO7380_Pad" in d for d in described)
    assert {d.rsplit("reference -> ", 1)[1].rstrip(")") for d in described} == {
        "H1", "H2", "H3", "H4"
    }  # fmt: skip
    # a stock SOT-23 pad is bigger than the one this board was routed against: it would
    # touch a neighbouring track. Pads lining up is not enough - KiCad's DRC has the last word.
    # (KiCad words the Q1 clash as "shorting two nets" or as a 0.05 mm "clearance" violation,
    # varying from run to run - either way it is against the neighbouring +3V3 track)
    assert "design-rule check would report" in refused["Q1"] and "[+3V3]" in refused["Q1"]
    assert "shorting two nets" in refused["Q1"] or "Clearance violation" in refused["Q1"]
    assert "Clearance violation" in refused["R5"]
    assert all("do not line up" in refused[ref] for ref in ("U3", "U4", "U5"))
    assert not {"shorting_items", "clearance", "solder_mask_bridge"} & set(plan.drc_new or {})

    fixes.apply(plan)
    after = scan_project(project, env)
    assert after["sources"]["footprints"] == {"stock": 15, "local": 8}
    board_text = next(project.glob("*.kicad_pcb")).read_text(encoding="utf-8")
    assert "Pad_gge" not in board_text and '(property "Reference" "H4"' in board_text
    assert "P-FP-11" not in after["summary"]["by_check"]  # no loose drilled pads left
    assert "P-LINK-08" not in after["summary"]["by_check"]  # every symbol pin still has its pad
    sch = next(project.glob("*.kicad_sch")).read_text(encoding="utf-8")
    assert '(property "Footprint" "Resistor_SMD:R_0603_1608Metric"' in sch
    assert '(pin "MP"' in sch  # connector mounting pins renumbered with the pads ("0" -> "MP")

    # R5 and R6 are the same part, and now sit on different footprints: that is flagged, with
    # what the UI needs to offer a choice; what `allow_drc` would need is known as well
    assert "clearance" in plan.refusal_types["R5"]
    flagged = {i["target"]: i for i in after["issues"] if i["check"] == "P-FP-09"}
    assert {"R5, R6", "Q1, Q2"} <= set(flagged)
    evidence = flagged["R5, R6"]["evidence"]
    assert evidence["footprints"]["Resistor_SMD:R_0603_1608Metric"] == ["R6"]
    assert flagged["R5, R6"]["severity"] == "warning"

    # "leave it as it is" is remembered, and asked again only if the situation changes
    from kicadsanity import state

    pro = next(project.glob("*.kicad_pro"))

    # what the plan learned is kept, and turns into "cannot use the standard footprint yet":
    # which part, KiCad's reason, both pad sizes; pads that cannot line up are information only
    state.remember_refused_swaps(pro, plan.new_refusals)
    blocked = {i["target"]: i for i in scan_project(project, env)["issues"]
               if i["check"] == "P-FP-10"}  # fmt: skip
    r5 = blocked["R5"]["evidence"]
    assert blocked["R5"]["severity"] == "warning" and r5["blocked"] == "drc"
    assert r5["wanted"] == "Resistor_SMD:R_0603_1608Metric" and "PDM_D" in r5["reason"]
    assert r5["wanted_pads"] == "0.95 x 0.8 mm" and r5["current_pads"]
    assert (
        blocked["U3"]["severity"] == "info" and blocked["U3"]["evidence"]["blocked"] == "geometry"
    )
    assert "R6" not in blocked  # its swap went through: nothing is blocked
    state.accept_decision(pro, evidence["decision"])
    again = {
        i["target"]: i for i in scan_project(project, env)["issues"] if i["check"] == "P-FP-09"
    }
    assert again["R5, R6"]["severity"] == "info" and again["R5, R6"]["evidence"]["accepted"]
    assert again["Q1, Q2"]["severity"] == "warning"


def test_a_person_can_choose_the_footprint_for_single_parts(imported_boards, env):
    project = imported_boards["main"]
    _commit_all(project)
    stock = "Resistor_SMD:R_0603_1608Metric"
    plan = fixes.plan_project(project, env, ["F-SWAP"], swap_targets={"R5": stock, "R6": stock})
    assert {a.target for a in plan.actions} == {"R6"}  # only what was asked for, no rules
    assert "clearance" in plan.refusal_types["R5"]  # and KiCad's DRC still has the last word

    forced = fixes.plan_project(
        project, env, ["F-SWAP"], swap_targets={"R5": stock}, allow_drc=frozenset({"clearance"})
    )
    assert {a.target for a in forced.actions} == {"R5"}


def test_a_design_rule_refusal_needs_an_explicit_opt_in(imported_boards, env):
    project = imported_boards["main"]
    _commit_all(project)
    cautious = fixes.plan_project(project, env, ["F-SWAP"])
    refused = {a.target for a in cautious.skipped if "design-rule check" in a.description}
    assert refused == {"Q1", "R5"} and not refused & {a.target for a in cautious.actions}
    connector = next(a.description for a in cautious.actions if a.target == "CN1")
    assert "{'6': 'MP', '5': 'MP'}" in connector  # EasyEDA's shell pads -> KiCad's MP

    allowed = fixes.plan_project(project, env, ["F-SWAP"], allow_drc=frozenset({"clearance"}))
    swapped = {a.target for a in allowed.actions}
    assert "R5" in swapped and "Q1" not in swapped  # a short is not a clearance problem


def test_a_design_rule_refusal_is_only_believed_while_the_board_is_laid_out_the_same(tmp_path):
    """Seen for real: CN5's swap was refused for 'courtyards overlap C2'; C2 was then moved in
    KiCad, and every preview still said 'refused earlier, not retried'."""
    from kicadsanity import state

    pro = tmp_path / "b.kicad_pro"
    state.remember_refused_swaps(
        pro, {"CN5|OLD|Lib:NEW": "Courtyards overlap - Footprint C2",
              "U9|OLD|Lib:NEW": "the pads do not line up"}, "layout-1"
    )  # fmt: skip
    assert set(state.refused_swaps(pro, "layout-1")) == {"CN5|OLD|Lib:NEW", "U9|OLD|Lib:NEW"}
    # C2 has been moved: the design-rule refusal is tried again, the geometry one still holds
    assert set(state.refused_swaps(pro, "layout-2")) == {"U9|OLD|Lib:NEW"}
    assert state.out_of_date_refusals(pro, "layout-2") == {"CN5|OLD|Lib:NEW"}
    assert len(state.refused_swaps(pro)) == 2  # nothing is forgotten: the scan still shows it
    state.remember_refused_swaps(pro, {"CN5|OLD|Lib:NEW": "Courtyards overlap - TP1"}, "layout-2")
    assert state.refused_swaps(pro, "layout-2")["CN5|OLD|Lib:NEW"].endswith("TP1")


def test_do_not_populate_and_left_out_of_the_bom_are_the_boards_own_choice():
    """Both come from the schematic: a board part marked DNP is no different from its library
    copy, and a fresh copy keeps them (workers/swap_footprints.py)."""
    layer = '(layer "F.Cu")'
    library = sexpr.parse(LIBRARY_FP.replace(layer, layer + "\n\t(attr smd)", 1)).root
    chosen = LIBRARY_FP.replace(layer, layer + "\n\t(attr smd dnp exclude_from_bom)", 1)
    assert swap.attribute_change(_on_board(chosen), library) == ""


FOOTPRINT_NO_TYPE = """(footprint "USB-C"
\t(version 20260206)
\t(generator "pcbnew")
\t(layer "F.Cu")
\t(property "Reference" "REF**" (at 0 0 0) (layer "F.SilkS"))
\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t(pad "13" thru_hole oval (at 4 0) (size 1 2) (drill oval 0.6 1.5) (layers "*.Cu" "*.Mask"))
)
"""


def test_a_hybrid_part_is_smd_and_the_library_copy_is_given_the_type_too(tmp_path):
    """2026-10-08: J1 (a USB-C receptacle, SMD pins + through-hole shell tabs) was given
    'through_hole' on the board while its library copy had no type, and KiCad's DRC then
    reported the board's copy as not matching the library."""
    smd, hole = Pad("1", "smd", ["F.Cu"], None, None), Pad("13", "thru_hole", ["*.Cu"], None, None)
    hybrid = FootprintUse("J1", "", "L:USB-C", "F.Cu", "u", None, [], [], set(), [smd, hole], {})
    assert fixes._pad_kind(hybrid) == "smd"  # placed by the machine, like KiCad's own USB-C
    only_holes = FootprintUse("J2", "", "L:HDR", "F.Cu", "u", None, [], [], set(), [hole], {})
    assert fixes._pad_kind(only_holes) == "through_hole"

    file = tmp_path / "USB-C.kicad_mod"
    file.write_text(FOOTPRINT_NO_TYPE, encoding="utf-8", newline="")
    plan = fixes.plan_library_types([file])
    assert [a.description for a in plan.actions] == ["footprint type set to smd"]
    assert "(attr smd)" in plan.edits[file][1]
    assert fixes.plan_library_types([file]).actions  # (nothing written yet)
    fixes.apply(plan, label="types")
    assert "(attr smd)" in file.read_text(encoding="utf-8")
    assert fixes.plan_library_types([file]).empty  # now it has one


EP_PART = """(footprint "EP"
\t(layer "F.Cu")
\t(attr smd)
\t(pad "1" smd rect (at -1 0) (size 0.3 0.6) (layers "F.Cu" "F.Mask" "F.Paste"))
\t(pad "2" smd rect (at 1 0) (size 0.3 0.6) (layers "F.Cu" "F.Mask" "F.Paste"))
\t(pad "3" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask"))
\t(pad "" smd rect (at 0 0) (size 0.4 0.4) (layers "F.Paste"))
)
"""


def test_pads_drawn_on_the_same_spot_still_line_up(env, tmp_path):
    """U1 on sound-main (2026-11-13): an exposed pad and the paste-only pad at its centre
    both claimed the same old pad, so a fresh copy of the part's OWN footprint 'did not line
    up', and that was remembered as a permanent refusal."""
    import json

    library = tmp_path / "L.pretty"
    library.mkdir()
    (library / "EP.kicad_mod").write_text(EP_PART, encoding="utf-8")
    placed = EP_PART.replace('(footprint "EP"', '(footprint "L:EP"\n\t(at 100 100 90)').replace(
        "(attr smd)", '(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))\n\t(attr smd)'
    )
    board = tmp_path / "b.kicad_pcb"
    board.write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew") (generator_version "10.0")\n'
        + placed + ")\n", encoding="utf-8",
    )  # fmt: skip
    job, result = tmp_path / "job.json", tmp_path / "result.json"
    swaps = [{"ref": "U1", "library": str(library), "nickname": "L", "name": "EP"}]
    job.write_text(json.dumps({"swaps": swaps}))
    cmd = [env.install.python, swap.WORKER, board, tmp_path / "out.kicad_pcb", job, result]
    subprocess.run([str(c) for c in cmd], check=True, capture_output=True, timeout=60)
    out = json.loads(result.read_text())
    assert out["failed"] == []
    [done] = out["done"]
    assert done["rotation"] == 0 and done["max_error_mm"] == 0
    assert done["pad_map"] == {"1": "1", "2": "2", "3": "3", "": ""}


def test_a_geometry_refusal_is_forgotten_once_the_pads_do_line_up(tmp_path):
    """The refusal above was kept after `--retry-swaps` had fitted U1, so every scan still said
    it did not fit. A design-rule refusal is the board's state and stays until relearned."""
    from kicadsanity import state

    pro = tmp_path / "b.kicad_pro"
    state.remember_refused_swaps(
        pro, {"U1|A|L:A": "pads do not line up with A", "CN5|B|L:B": "Courtyards overlap"}
    )
    state.remember_refused_swaps(pro, {}, fitted={"U1|A|L:A", "CN5|B|L:B"})
    assert set(state.refused_swaps(pro)) == {"CN5|B|L:B"}
