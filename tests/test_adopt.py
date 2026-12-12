"""F-ADOPT: a board's own libraries emptied into shared ones (PLAN-SYNC §8)."""

from pathlib import Path

from kicadsanity import adopt, fixes, kicadenv, sexpr, sync
from kicadsanity.project import read_project


def test_names_a_part_may_be_known_by():
    assert ("", "C") in adopt._candidates("C-CTL-rescue")
    assert ("Shared", "SK6812Side") in adopt._candidates(
        "SK6812Side-Shared-CTL-rescue", {"Shared"})
    assert ("Device", "Ferrite_Bead") in adopt._candidates("Ferrite_Bead-Device", {"Device"})
    # a name with a dash is not a rescue: SK6805-EC15 is never looked for as SK6805
    assert adopt._candidates("SK6805-EC15", {"Shared"}) == [("", "SK6805-EC15")]
    # ... but an earlier adoption's move-in is found again, not moved in twice
    assert ("", "SK6805-EC15_thermocouple") in adopt._candidates(
        "SK6805-EC15", set(), "thermocouple")
    assert adopt._clean_name("SK6812Side-Shared-CTL-rescue") == "SK6812Side"
    assert adopt._clean_name("SK6805-EC15") == "SK6805-EC15"


def _symbol(name: str, x: float, mpn: str = "") -> str:
    field = f' (property "Manufacturer Part" "{mpn}" (at 0 0 0))' if mpn else ""
    return (f'(symbol "{name}" (property "Reference" "D" (at 0 0 0)) '
            f'(property "Value" "{name.split(":")[-1]}" (at 0 0 0)){field}\n'
            f'\t\t(symbol "{name.split(":")[-1]}_1_1"\n'
            f'\t\t\t(pin passive line (at {x} 0 0) (length 2.54) (name "A") (number "1"))\n'
            '\t\t\t(pin passive line (at 5.08 0 180) (length 2.54) (name "K") (number "2"))))')


def _lib_file(path: Path, *symbols: str) -> None:
    path.write_text('(kicad_symbol_lib (version 20251024) (generator "x")\n'
                    + "".join(f"\t{s}\n" for s in symbols) + ")\n", encoding="utf-8")  # fmt: skip


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    """A home library with an LED drawn like the board's and an SK6805 that is another part;
    a board whose own library holds an LED (matches), an SK6805-EC15 (no twin: moved in) and
    an unused footprint library."""
    home = tmp_path / "Home"
    (home / "Home.kicad_symdir").mkdir(parents=True)
    (home / "Home.pretty").mkdir()
    _lib_file(home / "Home.kicad_symdir" / "LED.kicad_sym", _symbol("LED", -5.08))
    _lib_file(home / "Home.kicad_symdir" / "SK6805.kicad_sym",
              _symbol("SK6805", -5.08, "SK6805"))  # fmt: skip
    board = tmp_path / "B"
    (board / "Own.pretty").mkdir(parents=True)
    (board / "Own.pretty" / "X.kicad_mod").write_text('(footprint "X")', encoding="utf-8")
    _lib_file(board / "Own.kicad_sym", _symbol("LED", -5.08), _symbol("SK6805-EC15", -5.08,
                                                                      "SK6805-EC15"))  # fmt: skip
    (board / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n'
        '  (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/Own.kicad_sym")(options "")(descr ""))\n'  # noqa: E501
        '  (lib (name "Home")(type "KiCad")(uri "' + (home / "Home.kicad_symdir").as_posix()
        + '")(options "")(descr ""))\n)\n', encoding="utf-8")  # fmt: skip
    (board / "fp-lib-table").write_text(
        '(fp_lib_table (version 7)\n'
        '  (lib (name "OwnFp")(type "KiCad")(uri "${KIPRJMOD}/Own.pretty")(options "")(descr ""))\n'  # noqa: E501
        ")\n", encoding="utf-8")  # fmt: skip
    (board / "B.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "B.kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "root")\n\t(lib_symbols\n\t\t'
        + _symbol("Own:LED", -5.08) + "\n\t\t" + _symbol("Own:SK6805-EC15", -5.08, "SK6805-EC15")
        + ")\n"
        '\t(symbol (lib_id "Own:LED") (at 10 10 0) (unit 1) (uuid "s1")\n'
        '\t\t(property "Reference" "D1" (at 0 0 0)) (property "Value" "LED" (at 0 0 0)))\n'
        '\t(symbol (lib_id "Own:SK6805-EC15") (at 20 10 0) (unit 1) (uuid "s2")\n'
        '\t\t(property "Reference" "U1" (at 0 0 0)) (property "Value" "SK" (at 0 0 0))))\n',
        encoding="utf-8")  # fmt: skip
    return board / "B.kicad_pro", home


def test_a_board_library_is_matched_moved_in_and_removed(tmp_path):
    pro, home = _setup(tmp_path)
    env = kicadenv.discover()
    found = adopt.plan(pro, env, home)
    moves = {m.old_id: m for m in found.moves}
    assert moves["Own:LED"].how == adopt.MATCHED and moves["Own:LED"].new_id == "Home:LED"
    sk = moves["Own:SK6805-EC15"]
    assert sk.how == adopt.MOVED and sk.new_id == "Home:SK6805-EC15"  # never Home:SK6805
    library = adopt.plan_library(found)
    assert home / "Home.kicad_symdir" / "SK6805-EC15.kicad_sym" in library.edits
    assert "board library" in library.edits[home / "parts-provenance.toml"][1]
    fixes.apply(library, undo_is_enough=True)
    board = adopt.plan_board(found, env)
    removed = {a.target for a in board.actions if "removed" in a.description}
    assert removed == {"symbol library 'Own' (Own.kicad_sym)",
                       "footprint library 'OwnFp' (Own.pretty)"}  # fmt: skip
    assert pro.parent / "fp-lib-table" in board.deletes  # nothing left in it
    fixes.apply(board, undo_is_enough=True)
    text = pro.with_suffix(".kicad_sch").read_text(encoding="utf-8")
    assert '(lib_id "Home:LED")' in text and '(lib_id "Home:SK6805-EC15")' in text
    assert "Own:" not in text
    table = (pro.parent / "sym-lib-table").read_text(encoding="utf-8")
    assert '"Own"' not in table and '"Home"' in table
    assert not (pro.parent / "Own.kicad_sym").exists() and not (pro.parent / "Own.pretty").exists()
    found = sync.detect(read_project(pro), env, home)
    assert not found.libraries and found.unsynced == 0
    moved = sexpr.load(home / "Home.kicad_symdir" / "SK6805-EC15.kicad_sym").root.find("symbol")
    assert moved.arg(0) == "SK6805-EC15" and moved.find("symbol").arg(0) == "SK6805-EC15_1_1"
    # a second adoption of the same part finds it in the library rather than moving it again
    assert adopt._candidates("SK6805-EC15", set(), "B")[0] == ("", "SK6805-EC15")


def test_only_the_home_library_and_kicads_own_are_searched(tmp_path):
    """liquid-sensor 2026-11-15: parts matched in the user's own library beside the home one."""
    lib = tmp_path / "shared-kicad-library"

    def row(nick, uri, path):
        return kicadenv.LibRow(nick, "KiCad", uri, path, tmp_path / "fp-lib-table", "global")

    rows = {
        "Shared": row("Shared", "${KICAD_LIB_1}/Shared.pretty", lib / "Shared.pretty"),
        "Shared_Graphics": row("Shared_Graphics", "x", lib / "Shared_Graphics.pretty"),
        "Resistor_SMD": row("Resistor_SMD", "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty",
                            tmp_path / "kicad" / "Resistor_SMD.pretty"),
        "My Footprints": row("My Footprints", "C:/MyKiCadLibrary/Library.pretty",
                              tmp_path / "MyKiCadLibrary" / "Library.pretty"),
    }  # fmt: skip
    found = [n for n, _ in adopt._shared_rows(rows, tmp_path / "board", "Shared")]
    assert found == ["Shared", "Resistor_SMD", "Shared_Graphics"]
    # a home library KiCad does not know yet: every library, as before
    assert len(adopt._shared_rows(rows, tmp_path / "board", "Elsewhere")) == 4


def test_library_symbols_follow_the_board_librarys_footprints(tmp_path):
    """liquid-sensor 2026-11-15: symbols F-PROMOTE had put in the home library still named
    the import's own footprint library after the adoption had moved its footprints."""
    from types import SimpleNamespace

    from kicadsanity.promote import Destination

    dest = Destination(tmp_path, "Lib")
    dest.symbol_file.mkdir()
    sym = (
        '(kicad_symbol_lib (version 20251024) (generator "x")\n'
        '\t(symbol "AZ431" (property "Reference" "U" (at 0 0 0))\n'
        '\t\t(property "Footprint" "Board-import-fps:SOT-23-3" (at 0 0 0))))\n'
    )
    (dest.symbol_file / "AZ431.kicad_sym").write_text(sym, encoding="utf-8")
    (dest.symbol_file / "Other.kicad_sym").write_text(
        sym.replace("AZ431", "Other").replace("Board-import-fps:SOT-23-3", "Lib:X"),
        encoding="utf-8",
    )
    moves = [
        adopt.Move(sync.FOOTPRINT, "Board-import-fps:SOT-23-3", ["U5"], adopt.MOVED,
                   "Lib:SOT-23-3_board"),  # fmt: skip
        adopt.Move(sync.FOOTPRINT, "Board-import-fps:Gone", ["U9"], adopt.NOT_DONE),
    ]
    adoption = SimpleNamespace(moves=moves, dest=dest)
    out = fixes.FixPlan(project="Lib")
    adopt._follow_footprints(adoption, out)
    assert list(out.edits) == [dest.symbol_file / "AZ431.kicad_sym"]
    after = out.edits[dest.symbol_file / "AZ431.kicad_sym"][1]
    assert '"Footprint" "Lib:SOT-23-3_board"' in after and "Board-import-fps" not in after
