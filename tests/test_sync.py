"""Every part from a shared library, no library of the board's own (PLAN-SYNC)."""

from pathlib import Path

from kicadsanity import fixes, kicadenv, sync
from kicadsanity.project import read_project

SCH = """(kicad_sch
\t(version 20260306)
\t(generator "x")
\t(uuid "root")
\t(lib_symbols)
\t(symbol (lib_id "Own:LED") (at 10 10 0) (unit 1) (uuid "s1")
\t\t(property "Reference" "U1" (at 0 0 0)) (property "Value" "LED" (at 0 0 0)))
\t(symbol (lib_id "Device:R") (at 20 10 0) (unit 1) (uuid "s2")
\t\t(property "Reference" "R1" (at 0 0 0)) (property "Value" "10k" (at 0 0 0)))
\t(symbol (lib_id "LOGO") (at 30 10 0) (unit 1) (uuid "s3")
\t\t(property "Reference" "G1" (at 0 0 0)) (property "Value" "LOGO" (at 0 0 0)))
)
"""

PCB = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(footprint "OwnFp:LED_4492" (layer "F.Cu") (at 0 0) (uuid "f1")
\t\t(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))
\t\t(model "${KIPRJMOD}/models/led.step"))
\t(footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 5 0) (uuid "f2")
\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS")))
\t(footprint "TP_BARE" (layer "F.Cu") (at 9 0) (uuid "f3")
\t\t(property "Reference" "TP1" (at 0 0 0) (layer "F.SilkS")))
)
"""


def _board(tmp_path: Path) -> Path:
    """A board with a symbol library and a footprint library of its own (one of them in the
    KiCad 5 spelling $(KIPRJMOD)), an embedded-only symbol, a footprint with no
    library, a 3D model read from the project folder, and one unused board library."""
    board = tmp_path / "B"
    (board / "Own.pretty").mkdir(parents=True)
    (board / "models").mkdir()
    (board / "models" / "led.step").write_text("ISO-10303-21;", encoding="utf-8")
    (board / "Own.kicad_sym").write_text("(kicad_symbol_lib (version 20251024))", encoding="utf-8")
    (board / "Unused.kicad_sym").write_text("(kicad_symbol_lib (version 20251024))",
                                            encoding="utf-8")  # fmt: skip
    (board / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n'
        '  (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/Own.kicad_sym")(options "")(descr ""))\n'  # noqa: E501
        '  (lib (name "Unused")(type "KiCad")(uri "$(KIPRJMOD)/Unused.kicad_sym")(options "")(descr ""))\n'  # noqa: E501
        ")\n", encoding="utf-8")  # fmt: skip
    (board / "fp-lib-table").write_text(
        '(fp_lib_table (version 7)\n'
        '  (lib (name "OwnFp")(type "KiCad")(uri "${KIPRJMOD}/Own.pretty")(options "")(descr ""))\n'
        ")\n", encoding="utf-8")  # fmt: skip
    (board / "B.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "B.kicad_sch").write_text(SCH, encoding="utf-8")
    (board / "B.kicad_pcb").write_text(PCB, encoding="utf-8")
    return board / "B.kicad_pro"


def test_a_boards_own_libraries_and_unlinked_parts_are_found(tmp_path):
    pro = _board(tmp_path)
    project = read_project(pro)
    found = sync.detect(project, kicadenv.discover(), home=tmp_path / "Home")
    libs = {(lib.kind, lib.nickname): lib.refs for lib in found.libraries}
    assert libs == {("symbol", "Own"): ["U1"], ("symbol", "Unused"): [],
                    ("footprint", "OwnFp"): ["U1"]}  # fmt: skip
    assert found.embedded_only == ["G1"] and found.no_library == ["TP1"]
    assert found.project_models == [("U1", "${KIPRJMOD}/models/led.step")]
    assert found.unsynced == 4  # U1 twice (symbol, footprint), G1, TP1 - R1 is a stock part
    by = {}
    for issue in sync.issues(found):
        by.setdefault(issue.check, []).append(issue)
    assert len(by["P-SYNC-06"]) == 3  # every board library, the unused one too
    assert "nothing placed comes from it" in next(
        i.message for i in by["P-SYNC-06"] if "Unused" in i.target
    )
    targets = sorted(i.target for i in by["P-SYNC-01"])
    assert targets == ["G1", "TP1", "U1", "U1", "U1"]  # symbol, footprint, model; G1; TP1
    assert "P-SYNC-10" not in by  # there is a home library to move them to
    block = sync.block(found)
    assert block["state"] == "board library" and block["symbols_from_board"] == 1
    assert block["footprints_from_board"] == 1 and block["embedded_only"] == 1
    # with no home library, the parts have nowhere to go
    assert any(i.check == "P-SYNC-10" for i in sync.issues(
        sync.detect(project, kicadenv.discover(), home=None)))  # fmt: skip


def test_an_archived_board_is_left_alone(tmp_path):
    """2026-10-18: archived boards - never built again - are the one exemption."""
    pro = _board(tmp_path)
    plan = sync.plan_archive(pro.parent, True, "the 2022 robot, not built again")
    assert plan.actions[0].description.startswith("sync.archived = true: the 2022 robot")
    fixes.apply(plan, undo_is_enough=True)
    assert sync.archived(pro.parent) == "the 2022 robot, not built again"
    found = sync.detect(read_project(pro), kicadenv.discover())
    assert sync.issues(found) == [] and sync.block(found)["state"] == "archived"
    assert sync.plan_archive(pro.parent, True, "the 2022 robot, not built again").empty
    fixes.apply(sync.plan_archive(pro.parent, False), undo_is_enough=True)
    assert sync.archived(pro.parent) is None


def test_a_board_with_only_shared_parts_has_nothing_to_say(tmp_path):
    board = tmp_path / "C"
    board.mkdir()
    (board / "C.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "C.kicad_pcb").write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
        '\t(footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (at 5 0) (uuid "f2")\n'
        '\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))))\n', encoding="utf-8")  # fmt: skip  # noqa: E501
    found = sync.detect(read_project(board / "C.kicad_pro"), kicadenv.discover())
    assert sync.issues(found) == [] and sync.block(found)["state"] == "no board library"


# -- Y2: the record and the three-way comparison ----------------------------------------------

LIB_R = """(footprint "R_X"
\t(layer "F.Cu")
\t(attr smd)
\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "2" smd rect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(fp_line (start -1.5 -0.7) (end 1.5 -0.7) (layer "F.CrtYd"))
)
"""


def _placed(footprint: str, angle: int = 90) -> str:
    """The library footprint as a board holds it: turned, with a reference; pad angles carry
    the turn, as KiCad writes them."""
    body = footprint.replace('(footprint "R_X"', '(footprint "Shared:R_X"', 1)
    body = body.replace("(at -0.8 0)", f"(at -0.8 0 {angle})").replace("(at 0.8 0)",
                                                                       f"(at 0.8 0 {angle})")  # fmt: skip  # noqa: E501
    return body.replace("\t(attr smd)", f'\t(at 10 10 {angle})\n\t(property "Reference" "R1" '
                        '(at 0 0 0) (layer "F.SilkS"))\n\t(attr smd)', 1)  # fmt: skip


def _shared_board(tmp_path: Path, monkeypatch) -> Path:
    """A board using one footprint from a shared library (outside the project, registered in
    the project's table), turned 90 degrees on the board."""
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "SharedLib" / "Shared.pretty"
    lib.mkdir(parents=True)
    (lib / "R_X.kicad_mod").write_text(LIB_R, encoding="utf-8")
    board = tmp_path / "S"
    board.mkdir()
    (board / "fp-lib-table").write_text(
        '(fp_lib_table (version 7)\n  (lib (name "Shared")(type "KiCad")(uri "'
        + lib.as_posix() + '")(options "")(descr ""))\n)\n', encoding="utf-8")  # fmt: skip
    (board / "S.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "S.kicad_pcb").write_text(
        '(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n' + _placed(LIB_R) + ")\n",
        encoding="utf-8")  # fmt: skip
    return board / "S.kicad_pro"


def _state(pro: Path) -> str:
    states = sync.assess(read_project(pro), kicadenv.discover())
    assert [s.lib_id for s in states] == ["Shared:R_X"]
    return states[0].state


def test_the_record_tells_which_side_changed(tmp_path, monkeypatch):
    pro = _shared_board(tmp_path, monkeypatch)
    lib_file = tmp_path / "SharedLib" / "Shared.pretty" / "R_X.kicad_mod"
    pcb = pro.with_suffix(".kicad_pcb")
    original = pcb.read_text(encoding="utf-8")
    env = kicadenv.discover()
    assert _state(pro) == sync.UNRECORDED  # turned 90 degrees on the board: still the same part
    plan, left = sync.record_plan(read_project(pro), env, "2026-10-19")
    assert not left and [a.target for a in plan.actions] == ["Shared:R_X"]
    fixes.apply(plan, undo_is_enough=True)
    entry = sync.read_lock(read_project(pro))["footprint Shared:R_X"]
    assert entry["refs"] == ["R1"] and entry["taken"] == "2026-10-19"
    assert _state(pro) == sync.IN_SYNC
    assert sync.record_plan(read_project(pro), env, "2026-10-20")[0].empty  # nothing new
    # the board's copy edited: a pad made longer on the board
    pcb.write_text(original.replace("(size 0.8 0.9)", "(size 0.8 1.4)", 1), encoding="utf-8")
    assert _state(pro) == sync.EDITED
    issue = sync.record_issues(sync.assess(read_project(pro), env))[0]
    assert issue.check == "P-SYNC-03" and "pad" in issue.message
    # the library moved on, the board as it was taken: the recorded copy is read from the cache
    pcb.write_text(original, encoding="utf-8")
    lib_file.write_text(LIB_R.replace("(size 0.8 0.9)", "(size 0.9 0.9)"), encoding="utf-8")
    assert _state(pro) == sync.BEHIND
    issue = sync.record_issues(sync.assess(read_project(pro), env))[0]
    assert issue.check == "P-SYNC-02" and "2026-10-19" in issue.message
    # both changed
    pcb.write_text(original.replace("(size 0.8 0.9)", "(size 0.8 1.4)", 1), encoding="utf-8")
    assert _state(pro) == sync.BOTH
    # the board took the library's new version (KiCad's Update Footprints from Library): in
    # sync, the record behind - and recording it again brings the record up to date
    pcb.write_text(_wrap(_placed(LIB_R.replace("(size 0.8 0.9)", "(size 0.9 0.9)"))),
                   encoding="utf-8")  # fmt: skip
    assert _state(pro) == sync.STALE
    plan, _ = sync.record_plan(read_project(pro), env, "2026-10-21")
    fixes.apply(plan, undo_is_enough=True)
    assert _state(pro) == sync.IN_SYNC
    assert sync.read_lock(read_project(pro))["footprint Shared:R_X"]["taken"] == "2026-10-21"


def _wrap(footprint: str) -> str:
    return '(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n' + footprint + ")\n"


def test_a_part_whose_copy_differs_is_not_recorded(tmp_path, monkeypatch):
    """The record never claims a sync that did not happen."""
    pro = _shared_board(tmp_path, monkeypatch)
    pcb = pro.with_suffix(".kicad_pcb")
    pcb.write_text(pcb.read_text(encoding="utf-8").replace("(size 0.8 0.9)", "(size 0.8 1.4)", 1),
                   encoding="utf-8")  # fmt: skip
    plan, left = sync.record_plan(read_project(pro), kicadenv.discover(), "2026-10-19")
    assert plan.empty and [s.lib_id for s in left] == ["Shared:R_X"]
    issue = sync.record_issues(left)[0]
    assert issue.check == "P-SYNC-05" and "differs from the library's" in issue.message


SYM = """(symbol "{name}" (property "Reference" "D" (at 0 0 0)) (property "Value" "LED" (at 0 0 0))
\t\t(symbol "{unit}_1_1"
\t\t\t(pin passive line (at {x} 0 0) (length 2.54) (name "A") (number "1"))
\t\t\t(pin passive line (at 5.08 0 180) (length 2.54) (name "K") (number "2"))))"""


def test_a_pin_moved_in_the_schematics_copy_is_an_edit(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "SharedLib" / "Shared.kicad_sym"
    lib.parent.mkdir()
    lib.write_text("(kicad_symbol_lib (version 20251024) (generator \"x\")\n\t"
                   + SYM.format(name="LED", unit="LED", x=-5.08) + "\n)\n", encoding="utf-8")  # fmt: skip  # noqa: E501
    board = tmp_path / "Y"
    board.mkdir()
    (board / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "SharedSym")(type "KiCad")(uri "'
        + lib.as_posix() + '")(options "")(descr ""))\n)\n', encoding="utf-8")  # fmt: skip
    (board / "Y.kicad_pro").write_text("{}", encoding="utf-8")

    def sheet(x: float) -> str:
        return ('(kicad_sch (version 20260306) (generator "x") (uuid "root")\n\t(lib_symbols\n\t\t'
                + SYM.format(name="SharedSym:LED", unit="LED", x=x) + ")\n"
                '\t(symbol (lib_id "SharedSym:LED") (at 10 10 0) (unit 1) (uuid "s1")\n'
                '\t\t(property "Reference" "D1" (at 0 0 0)) (property "Value" "LED" (at 0 0 0))))\n')  # fmt: skip  # noqa: E501

    sch = board / "Y.kicad_sch"
    sch.write_text(sheet(-5.08), encoding="utf-8")
    env = kicadenv.discover()
    plan, left = sync.record_plan(read_project(board / "Y.kicad_pro"), env, "2026-10-19")
    assert not left
    fixes.apply(plan, undo_is_enough=True)
    assert [s.state for s in sync.assess(read_project(board / "Y.kicad_pro"), env)] == [sync.IN_SYNC]  # noqa: E501
    sch.write_text(sheet(-7.62), encoding="utf-8")  # pin 1 drawn elsewhere on this board
    states = sync.assess(read_project(board / "Y.kicad_pro"), env)
    assert [s.state for s in states] == [sync.EDITED]


def test_parts_never_recorded_are_one_finding_not_one_each():
    """A board with no sync record listed every part it used, each saying the same thing."""
    states = [sync.PartState(kind, lib_id, refs, sync.UNRECORDED) for kind, lib_id, refs in (
        (sync.SYMBOL, "Lib:R", ["R1", "R2"]), (sync.SYMBOL, "Lib:C", ["C1"]),
        (sync.FOOTPRINT, "Lib:R_0603", ["R1", "R2"]))]  # fmt: skip
    found = sync.record_issues(states)
    assert len(found) == 1 and found[0].check == "P-SYNC-05"
    assert found[0].target == "2 symbols and 1 footprint"
    assert found[0].evidence["refs"] == ["C1", "R1", "R2"]
