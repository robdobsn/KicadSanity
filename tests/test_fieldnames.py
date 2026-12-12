"""One name for each distributor's part number (fieldnames): what is renamed, what is left."""
# ruff: noqa: E501

from kicadsanity import fieldnames, fixes, sexpr


def test_every_spelling_becomes_the_standard_name():
    assert fieldnames.plan({"LCSC Part No": "C25804"}).rename == [("LCSC Part No", "LCSC Part #")]
    assert fieldnames.plan({"JLCPCB Part #": "C25804"}).rename == [("JLCPCB Part #", "LCSC Part #")]
    assert fieldnames.plan({"LCSC": "C25804"}).rename == [("LCSC", "LCSC Part #")]
    assert fieldnames.plan({"Mouser Part Number": "713-102010550"}).rename == [
        ("Mouser Part Number", "Mouser #")
    ]
    assert fieldnames.plan({"element14": "1234567"}).rename == [("element14", "Farnell #")]
    done = fieldnames.plan({"LCSC Part #": "C25804", "Mouser #": "1", "Farnell #": "2", "MPN": "X"})
    assert done.empty and not done.conflicts  # already standard; the maker's number is not touched


def test_easyedas_supplier_pair_is_read_by_who_the_supplier_is():
    """Seen on the XIAO: 'Supplier Part' 713-102010550 with 'Supplier' Mouser."""
    ops = fieldnames.plan({"Supplier Part": "713-102010550", "Supplier": "Mouser"})
    assert ops.rename == [("Supplier Part", "Mouser #")] and ops.drop == ["Supplier"]
    assert (
        ops.describe()
        == "'Supplier Part' -> 'Mouser #'; 'Supplier' removed (the field name says it now)"
    )
    ops = fieldnames.plan({"Supplier Part": "C25804", "Supplier": "LCSC"})
    assert ops.rename == [("Supplier Part", "LCSC Part #")] and ops.drop == ["Supplier"]
    assert fieldnames.plan({"Supplier Part": "C25804"}).rename == [("Supplier Part", "LCSC Part #")]
    unknown = fieldnames.plan({"Supplier Part": "ABC-1", "Supplier": "Corner shop"})
    assert unknown.empty  # not one of the three: left exactly as it is


def test_an_empty_field_of_the_standard_name_gives_way():
    """force S1: 'LCSC Part #' "" beside 'JLCPCB Part #' C139797 became two fields named
    'LCSC Part #'; KiCad's Update PCB then blanked the number on the board."""
    node = sexpr.parse(
        '(symbol (property "LCSC Part #" "") (property "MPN" "SKRPACE010")'
        ' (property "JLCPCB Part #" "C139797"))'
    ).root
    fieldnames.apply(node)
    assert [(p.arg(0), p.arg(1)) for p in node.find_all("property")] == [
        ("MPN", "SKRPACE010"), ("LCSC Part #", "C139797"),
    ]  # fmt: skip


def test_what_is_left_alone():
    assert fieldnames.plan({"LCSC": "see BOM"}).empty  # not a number
    assert (
        fieldnames.plan({"LCSC #": ""}).empty and fieldnames.plan({"LCSC #": "~"}).empty
    )
    same = fieldnames.plan({"LCSC Part #": "C25804", "LCSC #": "c25804"})
    assert same.drop == ["LCSC #"] and not same.rename  # the same number twice: one goes
    clash = fieldnames.plan({"LCSC Part #": "C25804", "LCSC #": "C11111"})
    assert clash.empty and clash.conflicts == [
        "'LCSC #' says C11111 but 'LCSC Part #' says C25804: which is right?"
    ]


SCH = """(kicad_sch (version 20260306) (generator "eeschema")
\t(lib_symbols
\t\t(symbol "Device:R"
\t\t\t(property "Reference" "R" (at 0 0 0))
\t\t\t(property "LCSC #" "C25804" (at 0 0 0))
\t\t)
\t)
\t(symbol (lib_id "Device:R") (at 1 1 0)
\t\t(property "Reference" "R1" (at 0 0 0))
\t\t(property "Value" "10k" (at 0 0 0))
\t\t(property "LCSC #" "C25804" (at 0 0 0) (effects (hide yes)))
\t)
\t(symbol (lib_id "Device:R") (at 2 2 0)
\t\t(property "Reference" "R2" (at 0 0 0))
\t\t(property "LCSC #" "C25804" (at 0 0 0))
\t)
\t(symbol (lib_id "Module:XIAO") (at 3 3 0)
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Supplier Part" "713-102010550" (at 0 0 0))
\t\t(property "Supplier" "Mouser" (at 0 0 0))
\t)
)
"""
PCB = """(kicad_pcb (version 20260206)
\t(footprint "R_0603" (layer "F.Cu")
\t\t(property "Reference" "R1" (at 0 0 0))
\t\t(property "LCSC #" "C25804" (at 0 0 0))
\t)
)
"""


def test_the_names_change_in_the_schematic_its_symbols_and_the_board_never_the_numbers():
    sch, pcb = sexpr.parse(SCH), sexpr.parse(PCB)
    done, left = fieldnames.plan_documents([sch.root, pcb.root])
    assert left == []
    assert done == [
        ("R1, R2", "'LCSC #' -> 'LCSC Part #'"),
        ("U1", "'Supplier Part' -> 'Mouser #'; 'Supplier' removed (the field name says it now)"),
    ]
    text = sch.dumps()
    assert text.count('(property "LCSC Part #" "C25804"') == 3 and "LCSC #" not in text
    assert '(property "Mouser #" "713-102010550" (at 0 0 0))' in text and '"Supplier"' not in text
    assert (
        '(property "LCSC Part #" "C25804" (at 0 0 0) (effects (hide yes)))' in text
    )  # the rest of the field is kept
    assert pcb.dumps().count('(property "LCSC Part #" "C25804"') == 1
    assert fieldnames.plan_documents([sch.root, pcb.root]) == ([], [])  # done once is done


def test_a_library_gets_the_same_in_a_file_or_a_folder_of_files(tmp_path):
    folder = tmp_path / "Parts.kicad_symdir"
    folder.mkdir()
    (folder / "R.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024)\n\t(symbol "R"\n\t\t(property "Reference" "R")\n\t\t(property "JLCPCB Part #" "C25804")\n\t)\n)\n',
        encoding="utf-8",
    )
    (folder / "C.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024)\n\t(symbol "C"\n\t\t(property "Reference" "C")\n\t\t(property "LCSC Part #" "C1")\n\t)\n)\n',
        encoding="utf-8",
    )
    plan = fixes.plan_library_field_names([folder])
    assert [(a.target, a.description) for a in plan.actions] == [
        ("R", "'JLCPCB Part #' -> 'LCSC Part #'")
    ]
    assert list(plan.edits) == [folder / "R.kicad_sym"]
    assert '(property "LCSC Part #" "C25804")' in plan.edits[folder / "R.kicad_sym"][1]
