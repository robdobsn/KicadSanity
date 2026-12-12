"""Another part in a part's place (F-REPLACE), and the proof on a throwaway copy."""
# ruff: noqa: E501

from pathlib import Path

import pytest

from conftest import commit_all
from kicadsanity import fixes, kicadenv, proof, replace, sexpr

SYMBOL = """(symbol (lib_id "Device:R") (at 1 1 0)
\t(property "Reference" "R1" (at 0 0 0))
\t(property "Value" "10k" (at 0 0 0))
\t(property "Datasheet" "https://old/sheet.pdf" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t(property "LCSC #" "C25804" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
\t(property "Mouser Part Number" "603-OLDPART" (at 0 0 0) (effects (hide yes)))
\t(property "MFP" "0603WAF1002T5E" (at 0 0 0) (effects (hide yes)))
)"""
NEW = replace.NewPart("C98220", "RC0603FR-0710KL", "YAGEO", "https://new/sheet.pdf")


def test_the_numbers_change_the_part_does_not():
    node = sexpr.parse(SYMBOL).root
    done = replace.apply(node, NEW)
    assert done == [
        "LCSC # C25804 -> C98220",  # in the field the number was in, whatever its name
        "'Mouser Part Number' 603-OLDPART removed (it was the old part's number)",
        "maker's number 0603WAF1002T5E -> RC0603FR-0710KL",
        "maker YAGEO (new field 'Manufacturer')",
        "datasheet set to the new part's",
    ]
    text = node.dumps()
    assert '(property "Reference" "R1"' in text and '(property "Value" "10k"' in text
    assert '(property "LCSC #" "C98220"' in text and "603-OLDPART" not in text
    assert '(property "MFP" "RC0603FR-0710KL"' in text
    assert (
        '(property "Manufacturer" "YAGEO" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))'
        in text
    )
    assert replace.apply(node, NEW) == []  # done once is done


def test_a_part_without_any_number_gets_the_standard_fields_hidden():
    node = sexpr.parse(
        '(footprint "R_0603" (layer "F.Cu")\n\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS") (uuid "aaaa"))\n'
        '\t(property "Value" "10k" (at 0 0 0) (layer "F.Fab") (uuid "bbbb") (effects (font (size 1 1))))\n)'
    ).root
    done = replace.apply(node, replace.NewPart("C98220", "RC0603FR-0710KL"))
    assert done == ["LCSC Part # C98220 (new field)", "maker's number RC0603FR-0710KL (new field 'MPN')"]
    added = node.prop_node("LCSC Part #")
    assert any(c.head == "hide" for c in added.walk())  # a copy of the visible Value: hidden
    assert added.get("uuid") not in ("aaaa", "bbbb", None)  # and it has a uuid of its own


def test_a_new_value_is_written_only_when_asked_for():
    text = (
        '(footprint "R_0603" (layer "F.Cu")\n\t(property "Reference" "R5" (at 0 0 0) (layer "F.SilkS") (uuid "aaaa"))\n'
        '\t(property "Value" "47R" (at 0 0 0) (layer "F.Fab") (uuid "bbbb"))\n)'
    )
    node = sexpr.parse(text).root
    replace.apply(node, replace.NewPart("C108661", "RC0603FR-0733RL"))
    assert node.prop("Value") == "47R"
    done = replace.apply(node, replace.NewPart("C108661", "RC0603FR-0733RL", value="33Ω"))
    assert done == ["value 47R -> 33Ω"] and node.prop("Value") == "33Ω"


@pytest.fixture(scope="module")
def env() -> kicadenv.KiCadEnv:
    return kicadenv.discover()


def test_a_replacement_is_proved_on_a_copy_then_made(imported_boards, env):
    """The real Main board: R1 and R2 (10k, C25804) get another maker's 10k. The proof must
    find the manufactured board untouched, and must not touch the project."""
    pro = next(imported_boards["main"].glob("*.kicad_pro"))
    commit_all(pro.parent)
    before = {f.name: f.read_bytes() for f in pro.parent.iterdir() if f.is_file()}
    plan = replace.plan_replacement(pro, ["R1", "R2", "R99"], NEW)
    assert [a.target for a in plan.actions] == ["R1, R2"]
    assert "C25804 -> C98220" in plan.actions[0].description
    assert plan.actions[0].description.endswith("in the schematic and board")
    assert [(a.target, a.description) for a in plan.skipped] == [
        ("R99", "no such part in the schematic")
    ]
    assert sorted(p.suffix for p in plan.edits) == [".kicad_pcb", ".kicad_sch"]

    found = proof.prove(pro, env, plan)
    assert found.ok, found.problems
    text = "\\n".join(found.lines)
    assert "ERC:" in text and "DRC:" in text and "the same after" in text
    assert "What is manufactured: all" in text and "are the same" in text
    assert "netlist.kicad_net" in found.changed and not any("gerbers/" in c for c in found.changed)
    assert "R1:" in text and "C98220" in text  # the netlist says what changed, part by part
    assert {f.name: f.read_bytes() for f in pro.parent.iterdir() if f.is_file()} == before
    assert not pro.with_suffix(".kicad_prl").exists()

    fixes.apply(plan, label="R1, R2: another 10k")
    sch = pro.with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert sch.count('"C98220"') >= 2 and "RC0603FR-0710KL" in sch
    assert replace.plan_replacement(pro, ["R1", "R2"], NEW).empty


def test_a_change_that_moves_copper_is_stopped_by_the_proof(imported_boards, env):
    """The proof is not a formality: a plan that alters the board is caught."""
    pro = next(imported_boards["main"].glob("*.kicad_pro"))
    board = pro.with_suffix(".kicad_pcb")
    with open(board, encoding="utf-8", newline="") as f:
        was = f.read()
    doc = sexpr.parse(was)
    at = doc.root.find_all("footprint")[0].find("at")
    at.set_arg(0, f"{float(at.arg(0)) + 0.5:.4f}")
    plan = fixes.FixPlan(project="x", edits={board: (was, doc.dumps())})
    found = proof.prove(pro, env, plan, rules=False)
    assert not found.ok
    assert found.problems[0].startswith("what is manufactured would change:")
    assert any("moved 0.5 mm" in p for p in found.problems)
    allowed = proof.prove(pro, env, plan, fabrication_must_not_change=False, rules=False)
    assert allowed.ok and any("what is manufactured would change" in line for line in allowed.lines)
    assert Path(board).read_text(encoding="utf-8", newline="") == was
