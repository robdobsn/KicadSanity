import pytest

from kicadsanity import cli
from kicadsanity.project import read_project


def test_missing_path_is_an_error_not_an_empty_project(tmp_path):
    with pytest.raises(FileNotFoundError, match="no such file or folder"):
        read_project(tmp_path / "Board V1.1")  # a dotted name must not be mangled to "Board V1"
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError, match="no .kicad_pro"):
        read_project(tmp_path / "empty")
    (tmp_path / "notes.txt").write_text("x")
    with pytest.raises(FileNotFoundError, match="not a KiCad project"):
        read_project(tmp_path / "notes.txt")


def test_project_found_from_folder_or_any_of_its_files(tmp_path):
    folder = tmp_path / "Board V1.1"
    folder.mkdir()
    (folder / "Board V1.1.kicad_pro").write_text("{}")
    (folder / "Board V1.1.kicad_pcb").write_text("(kicad_pcb\n\t(version 20260206)\n)\n")
    for given in (folder, folder / "Board V1.1.kicad_pro", folder / "Board V1.1.kicad_pcb"):
        project = read_project(given)
        assert project.name == "Board V1.1" and project.board is not None


SHEET = """(kicad_sch
\t(version 20250114)
\t(generator "eeschema")
\t(uuid "00000000-0000-0000-0000-00000000root")
\t(lib_symbols)
\t(symbol
\t\t(lib_id "Device:R")
\t\t(at 0 0 0)
\t\t(unit 1)
\t\t(uuid "11111111-1111-1111-1111-111111111111")
\t\t(property "Reference" "R4" (at 0 0 0))
\t\t(property "Value" "47k" (at 0 0 0))
\t\t(pin "1" (uuid "p1"))
\t\t(instances
\t\t\t(project "Board"
\t\t\t\t(path "/00000000-0000-0000-0000-00000000root" (reference "R1") (unit 1))
\t\t\t)
\t\t)
\t)
)
"""


def test_a_symbols_reference_is_the_instances_not_the_stale_property(tmp_path):
    """VL53L5CX-module, 2026-10-17: four resistors all carried Reference "R4" in the property;
    KiCad shows (and the netlist carries) the instances' R1..R4."""
    from kicadsanity import sexpr
    from kicadsanity.project import instance_reference

    folder = tmp_path / "Board"
    folder.mkdir()
    (folder / "Board.kicad_pro").write_text("{}")
    (folder / "Board.kicad_sch").write_text(SHEET, encoding="utf-8")
    project = read_project(folder)
    assert [s.ref for s in project.schematic.symbols] == ["R1"]
    node = sexpr.load(folder / "Board.kicad_sch").root.find("symbol")
    assert instance_reference(node, "Board") == "R1"
    assert instance_reference(node, "Other") == "R1"  # another project's name: the first instance
    node.remove(node.find("instances"))
    assert instance_reference(node, "Board") == "R4"  # no instances: the property


@pytest.mark.parametrize("command", ["fix", "scan"])
def test_cli_reports_a_bad_path(command, tmp_path, capsys):
    assert cli.main([command, str(tmp_path / "…" / "Board V1.1")]) == 1
    assert "no such file or folder" in capsys.readouterr().err


def test_a_board_only_footprint_with_a_symbol_is_flagged_only_when_kicad_would_be():
    """photogate B1/B2 (2026-10-17): KiCad's MouseBite symbol on its own board-only
    Panelization footprint - schematic parity clean, and P-LINK-10 said it was not."""
    from types import SimpleNamespace

    from kicadsanity.checks import flags_disagree

    bite = SimpleNamespace(in_bom=False, in_pos=True, dnp=False)
    assert not flags_disagree(["board_only", "exclude_from_bom"], bite)
    assert flags_disagree(["board_only", "exclude_from_bom", "exclude_from_pos_files"], bite)
    assert flags_disagree(["board_only"], bite)  # in the BOM on the board, not in the schematic
    assert flags_disagree(["board_only", "exclude_from_bom", "dnp"], bite)


def test_empty_fieldn_fields_are_found_and_removed_everywhere():
    """photogate (2026-10-17): 358 empty Field1..Field358 on every part, schematic and
    board; KiCad's parity reported 'Missing symbol field Field10' for the one footprint that
    lacked them."""
    from kicadsanity import fieldnames, sexpr

    assert fieldnames.blank_fields({"Field1": "", "Field22": " ", "Field3": "x", "Value": "",
                                    "MyField1": ""}) == ["Field1", "Field22"]  # fmt: skip
    sch = sexpr.parse(
        '(kicad_sch (lib_symbols (symbol "L:R" (property "Reference" "R") (property "Field2" "")))'
        ' (symbol (lib_id "L:R") (property "Reference" "R1") (property "Field1" "")'
        ' (property "Field7" "keep me") (property "Value" "10k")))'
    ).root
    pcb = sexpr.parse('(kicad_pcb (footprint "R" (property "Reference" "R1") (property "Field1" "")))').root  # noqa: E501
    count, refs = fieldnames.drop_blank_fields([sch, pcb])
    assert count == 3 and sorted(refs) == ["R", "R1", "R1"]
    text = sch.dumps() + pcb.dumps()
    assert '"Field1"' not in text and '"Field2"' not in text
    assert '"Field7" "keep me"' in text and '"Value" "10k"' in text


def test_flags_the_symbol_and_board_disagree_on_are_found(tmp_path):
    """thermocouple, 2026-10-19: TP1-TP6 out of the placement file on the board, in it by
    their symbols. KiCad's parity said nothing; Update PCB from Schematic would have put six
    bare test pads in the assembler's placement file."""
    from kicadsanity.checks import check_project
    from kicadsanity.classify import ProjectSources

    folder = tmp_path / "TP"
    folder.mkdir()
    (folder / "TP.kicad_pro").write_text("{}", encoding="utf-8")
    (folder / "TP.kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "root") (lib_symbols)\n'
        '\t(symbol (lib_id "Connector:TestPoint") (at 10 10 0) (unit 1) (in_bom no)'
        ' (on_board yes) (in_pos_files yes) (dnp no) (uuid "s1")\n'
        '\t\t(property "Reference" "TP1" (at 0 0 0)) (property "Value" "TP" (at 0 0 0))'
        ' (property "Footprint" "TestPoint:TestPoint_Pad_D1.5mm" (at 0 0 0))))\n',
        encoding="utf-8")  # fmt: skip
    (folder / "TP.kicad_pcb").write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
        '\t(footprint "TestPoint:TestPoint_Pad_D1.5mm" (layer "F.Cu") (uuid "f1") (at 0 0)'
        ' (path "/s1") (property "Reference" "TP1" (at 0 0 0) (layer "F.SilkS"))'
        ' (attr exclude_from_pos_files exclude_from_bom)))\n', encoding="utf-8")  # fmt: skip
    found = [i for i in check_project(read_project(folder), ProjectSources())
             if i.check == "P-LINK-14"]  # fmt: skip
    assert len(found) == 1 and found[0].target == "TP1"
    assert "the symbol says in the position files" in found[0].message
    sch = folder / "TP.kicad_sch"
    sch.write_text(sch.read_text(encoding="utf-8").replace("(in_pos_files yes)",
                                                           "(in_pos_files no)"), encoding="utf-8")  # fmt: skip  # noqa: E501
    assert not [i for i in check_project(read_project(folder), ProjectSources())
                if i.check == "P-LINK-14"]  # fmt: skip
