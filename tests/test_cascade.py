"""Changes tried on a copy first, and what they bring fixed along with them (2026-10-19:
the wire pads of sound-mic, since removed, left out of the BOM by F-ATTR, their symbols
still in it - and the scan afterwards said only 'P-LINK-14: 0 before, 4 now')."""

from pathlib import Path

import pytest

from kicadsanity import cascade, fixes, kicadenv
from kicadsanity.checks import check_project
from kicadsanity.classify import ProjectSources
from kicadsanity.fixes import Action, FixPlan
from kicadsanity.project import read_project

PCB = (
    '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
    '\t(footprint "Connector_Wire:SolderWirePad_1x01_SMD_1.5x3mm" (layer "F.Cu") (uuid "f1")'
    ' (at 0 0) (path "/s1") (property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))'
    " (attr smd)))\n"
)


@pytest.fixture
def env():
    return kicadenv.discover()


def _project(tmp_path: Path) -> Path:
    folder = tmp_path / "BOARD"
    folder.mkdir()
    (folder / "BOARD.kicad_pro").write_text("{}", encoding="utf-8")
    (folder / "BOARD.kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "root") (lib_symbols)\n'
        '\t(symbol (lib_id "Connector:Conn_01x01_Pin") (at 10 10 0) (unit 1) (in_bom yes)'
        ' (on_board yes) (in_pos_files yes) (dnp no) (uuid "s1")\n'
        '\t\t(property "Reference" "J1" (at 0 0 0)) (property "Value" "PAD" (at 0 0 0))'
        ' (property "Footprint" "Connector_Wire:SolderWirePad_1x01_SMD_1.5x3mm" (at 0 0 0))))\n',
        encoding="utf-8")  # fmt: skip
    (folder / "BOARD.kicad_pcb").write_text(PCB, encoding="utf-8")
    return folder / "BOARD.kicad_pro"


def _disagreements(folder: Path) -> list[str]:
    return [i.target for i in check_project(read_project(folder), ProjectSources())
            if i.check == "P-LINK-14"]  # fmt: skip


def _leave_out_of_bom(monkeypatch):
    """The change itself: J1 left out of the BOM and placement file on the board (what F-ATTR
    does for a footprint whose library copy says so)."""
    real = fixes.plan_project

    def planner(pro, env, fixers=None, **kw):
        if fixers == ["F-ATTR"]:
            board = Path(pro).with_suffix(".kicad_pcb")
            plan = FixPlan(project="BOARD")
            plan.edits[board] = (PCB, PCB.replace("(attr smd)",
                                                  "(attr smd exclude_from_pos_files exclude_from_bom)"))  # fmt: skip  # noqa: E501
            plan.actions.append(Action("F-ATTR", "J1", "left out of the BOM and placement file"))
            return plan
        return real(pro, env, fixers, **kw)

    monkeypatch.setattr(fixes, "plan_project", planner)


def test_symbol_flags_follow_the_board_when_asked(tmp_path, env):
    pro = _project(tmp_path)
    board = pro.with_suffix(".kicad_pcb")
    board.write_text(PCB.replace("(attr smd)", "(attr smd exclude_from_bom)"), encoding="utf-8")
    assert _disagreements(pro.parent) == ["J1"]
    plan = fixes.plan_project(pro, env, ["F-SYMFLAGS"])
    assert [(a.target, a.description) for a in plan.actions] == [
        ("J1", "symbol now says out of the BOM, as its footprint on the board does")]
    fixes.apply(plan, force=True)
    assert _disagreements(pro.parent) == []
    assert "(in_pos_files yes)" in pro.with_suffix(".kicad_sch").read_text(encoding="utf-8")


def test_symbol_flags_is_never_made_unless_asked_for(tmp_path, env):
    pro = _project(tmp_path)
    pro.with_suffix(".kicad_pcb").write_text(PCB.replace("(attr smd)", "(attr smd dnp)"),
                                             encoding="utf-8")  # fmt: skip
    assert not [a for a in fixes.plan_project(pro, env).actions if a.fixer == "F-SYMFLAGS"]


def test_a_change_and_the_fix_for_what_it_brings_come_together(tmp_path, env, monkeypatch):
    pro = _project(tmp_path)
    _leave_out_of_bom(monkeypatch)
    sch_before = pro.with_suffix(".kicad_sch").read_bytes().decode("utf-8")
    plan = cascade.plan(pro, env, ["F-ATTR"])
    assert [a.fixer for a in plan.actions] == ["F-ATTR", "F-SYMFLAGS"]
    assert plan.consequences == [] and plan.cascade["followups"] == 1
    # the follow-up was planned on the copy: here it goes from the real file as it is now
    sch = pro.with_suffix(".kicad_sch")
    assert set(plan.edits) == {pro.with_suffix(".kicad_pcb"), sch}
    assert plan.edits[sch][0] == sch_before and "(in_bom no)" in plan.edits[sch][1]
    follow, left = cascade.lines(plan)
    assert follow[0].startswith("J1: symbol now says out of the BOM, out of the position files")
    assert "P-LINK-14" in follow[0] and left == []
    assert "1 follow-up change(s) needed" in cascade.tried_line(plan)
    fixes.apply(plan, force=True)
    assert _disagreements(pro.parent) == []


def test_what_the_change_brings_and_nothing_settles_is_named_first(tmp_path, env, monkeypatch):
    pro = _project(tmp_path)
    _leave_out_of_bom(monkeypatch)
    plan = cascade.plan(pro, env, ["F-ATTR"], follow_ups={"F-ATTR"})  # F-SYMFLAGS unticked
    assert [a.fixer for a in plan.actions] == ["F-ATTR"]
    assert [(i["check"], i["target"]) for i in plan.consequences] == [("P-LINK-14", "J1")]
    _, left = cascade.lines(plan)
    assert left[0].startswith("1 new P-LINK-14 finding(s) - J1: the symbol and the board disagree")
    assert not any(p.name.endswith(".kicad_sch") for p in plan.edits)


def test_more_than_before_names_the_parts_and_says_what_they_are():
    def scan(*issues):
        return {"summary": {"by_check": {"P-LINK-14": len(issues)}},
                "issues": [{"check": "P-LINK-14", "target": r, "message": "the symbol and the "
                            f"board disagree: the symbol says in the BOM (on the board: {r})"}
                           for r in issues]}  # fmt: skip

    plan = FixPlan(project="BOARD", actions=[Action("F-ATTR", "J1", "")])
    result = fixes.verify(scan(), scan("J1", "J2"), plan)
    worse, _ = fixes.verify_lines(result)
    assert worse == [
        "2 new P-LINK-14 finding(s) (0 before, 2 now), so the change may have caused them - "
        "J1, J2: the symbol and the board disagree: the symbol says in the BOM. Look at them on "
        "the Issues tab; if they are not wanted, undo the change."
    ]


def test_a_finding_naming_many_parts_is_new_only_for_its_new_parts():
    """mini-board, 2026-10-21: one part more in a field-name finding read as a hundred new
    findings, and the follow-up renamed fields on every part of the board."""
    before = {"issues": [{"check": "P-FIELD-01", "target": "C1, C2, C3", "message": "x"}]}
    after = {"issues": [{"check": "P-FIELD-01", "target": "C1, C2, C3, D7", "message": "x"},
                        {"check": "P-LINK-14", "target": "J1", "message": "y"}]}  # fmt: skip
    found = fixes.new_findings(before, after)
    assert [(i["check"], i["target"]) for i in found] == [("P-FIELD-01", "D7"), ("P-LINK-14", "J1")]
    assert fixes.new_findings(after, after) == []
