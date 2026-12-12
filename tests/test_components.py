"""One record per component, and the counts as its totals (PLAN-COMPONENTS)."""
# ruff: noqa: E501  (KiCad file literals are long)

from pathlib import Path

from kicadsanity import components, kicadenv
from kicadsanity.kicadenv import LibRow, LibTables
from test_catalogue import footprint, symbol

ROOT = "11111111-0000-4000-8000-000000000000"


def _project(tmp_path: Path, monkeypatch):
    """A library 'Parts' (CAP, RES; C_0603, LOGO) and a board using it:
    C1 and C2 - one CAP symbol in a sheet used twice (two instances); its copy identical;
    R1 - RES whose schematic copy has pin 1 as 'input' (the library: passive);
    U7 - a link to a library KiCad does not know;
    on the board: C1 (linked to the schematic), G1 a board-only logo, R9 a footprint with no
    symbol; C2 and R1 are not on the board."""
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "Lib"
    (lib / "Parts.pretty").mkdir(parents=True)
    (lib / "Parts.pretty" / "C_0603.kicad_mod").write_text(footprint(), encoding="utf-8")
    logo = footprint(name="LOGO", pads=((1, 0),)).replace("(attr smd)", "(attr board_only)")
    (lib / "Parts.pretty" / "LOGO.kicad_mod").write_text(logo, encoding="utf-8")
    (lib / "Parts.kicad_sym").write_text(  # one symbol per line, tab-indented, as KiCad writes
        '(kicad_symbol_lib (version 20251024) (generator "x")\n\t'
        + symbol("CAP", footprint="Parts:C_0603") + "\n\t"
        + symbol("RES", footprint="Parts:C_0603") + "\n)\n",
        encoding="utf-8",
    )
    env = kicadenv.discover()
    real = env.global_tables()
    sym = LibRow("Parts", "KiCad", "s", lib / "Parts.kicad_sym", Path("t"), "global")
    fp = LibRow("Parts", "KiCad", "f", lib / "Parts.pretty", Path("t"), "global")
    tables = LibTables(real.symbols | {"Parts": sym}, real.footprints | {"Parts": fp})
    monkeypatch.setattr(env, "global_tables", lambda: tables)
    monkeypatch.setattr(env, "for_project", lambda d: (env.variables, tables))

    pro = tmp_path / "Board" / "Board.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    res_typed = symbol("Parts:RES", pins=(("1", "A", "input", 0), ("2", "B", "passive", 5.08)),
                       footprint="Parts:C_0603")
    inst = '(instances (project "Board" {paths}))'
    two = inst.format(paths=f'(path "/{ROOT}/aa" (reference "C1") (unit 1)) (path "/{ROOT}/bb" (reference "C2") (unit 1))')
    one = lambda ref: inst.format(paths=f'(path "/{ROOT}" (reference "{ref}") (unit 1))')  # noqa: E731
    pro.with_suffix(".kicad_sch").write_text(
        f'(kicad_sch (version 20260306) (generator "x") (uuid "{ROOT}") (lib_symbols '
        + symbol("Parts:CAP", footprint="Parts:C_0603") + res_typed + ") "
        f'(symbol (lib_id "Parts:CAP") (at 0 0 0) (unit 1) (uuid "c") (property "Reference" "C1") (property "Value" "1u") (property "Footprint" "Parts:C_0603") {two})'
        f'(symbol (lib_id "Parts:RES") (at 0 0 0) (unit 1) (uuid "r") (property "Reference" "R1") (property "Value" "1k") (property "Footprint" "Parts:C_0603") {one("R1")})'
        f'(symbol (lib_id "Gone:X") (at 0 0 0) (unit 1) (uuid "u") (property "Reference" "U7") (property "Value" "?") {one("U7")})'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    placed = lambda text, ref, extra="": text.replace(  # noqa: E731
        '(layer "F.Cu")', f'(layer "F.Cu") (uuid "{ref}") (at 10 10) {extra}'
        f'(property "Reference" "{ref}" (at 0 0 0))', 1)
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        + placed(footprint().replace('"C_0603"', '"Parts:C_0603"'), "C1", '(path "/aa/c")')
        + placed(logo.replace('"LOGO"', '"Parts:LOGO"'), "G1")
        + placed(footprint().replace('"C_0603"', '"Parts:C_0603"'), "R9")
        + ")",
        encoding="utf-8",
    )
    return pro, env


def test_every_component_once_and_each_part_compared(tmp_path, monkeypatch):
    pro, env = _project(tmp_path, monkeypatch)
    records = {c.ref: c for c in components.components(pro, env)}
    # a symbol in a sheet used twice is two components; a board-only logo is one too
    assert sorted(records) == ["C1", "C2", "G1", "R1", "R9", "U7"]

    c1 = records["C1"]
    assert (c1.symbol.link.state, c1.symbol.vs_library.state) == ("resolves", "identical")
    assert (c1.footprint.vs_library.state, c1.footprint.side) == ("identical", "front")
    assert c1.anomalies == []
    assert records["C2"].anomalies == ["in the schematic, but not on the board"]

    r1 = records["R1"].symbol.vs_library
    assert r1.state == "pin-types-differ" and "input on the board" in r1.differences[0]

    u7 = records["U7"].symbol
    assert u7.link.state == "nickname-unknown" and u7.vs_library.state == "not-compared"
    assert components.library_label(u7.link) == "not linked"

    assert records["G1"].symbol is None and records["G1"].anomalies == []  # board-only: meant
    assert records["R9"].anomalies == ["on the board, but no symbol in the schematic"]


def test_the_counts_are_totals_of_the_records(tmp_path, monkeypatch):
    pro, env = _project(tmp_path, monkeypatch)
    records = components.components(pro, env)
    totals = components.counts(records)
    assert sum(totals["symbols"].values()) == sum(1 for c in records if c.symbol)
    assert sum(totals["footprints"].values()) == sum(1 for c in records if c.footprint)
    assert totals["symbols"][("Parts", "identical")] == 2  # C1 and C2
    assert totals["symbols"][("Parts", "pin-types-differ")] == 1
    assert totals["symbols"][("not linked", "not-compared")] == 1


def test_a_nickname_this_board_redefines_is_named_as_its_own(tmp_path, monkeypatch):
    pro, env = _project(tmp_path, monkeypatch)
    other = tmp_path / "Elsewhere.pretty"
    other.mkdir()
    (other / "C_0603.kicad_mod").write_text(footprint(), encoding="utf-8")
    g = env.global_tables()
    own = LibRow("Parts", "KiCad", "o", other, Path("p"), "project")
    tables = LibTables(g.symbols, g.footprints | {"Parts": own})
    monkeypatch.setattr(env, "for_project", lambda d: (env.variables, tables))
    c1 = next(c for c in components.components(pro, env) if c.ref == "C1")
    assert c1.footprint.link.board_table and c1.footprint.link.shadows_global
    assert components.library_label(c1.footprint.link) == "Parts (this board's own)"


def test_how_a_model_is_referred_to_is_no_footprint_difference():
    from kicadsanity import sexpr

    lib = sexpr.parse(footprint()[:-1] + ' (model "${KICAD10_3DMODEL_DIR}/C.3dshapes/C_0603.step"))').root
    board = sexpr.parse(footprint()[:-1].replace('(layer "F.Cu")', '(layer "F.Cu") (at 1 1)', 1)
                        + ' (model "${KIPRJMOD}/3D/C_0603.step"))').root
    assert components.compare_footprint(board, lib).state == "identical"
