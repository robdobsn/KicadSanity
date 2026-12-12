"""Nicknames: a board's own library table against KiCad's, and sub-libraries asked for by
another name than KiCad has (PLAN-COMPONENTS §6)."""

from pathlib import Path

from kicadsanity import nicknames
from kicadsanity.catalogue import Catalogue, Entity, Use
from kicadsanity.kicadenv import LibRow, LibTables
from kicadsanity.project import read_project
from test_components import _project


def test_a_boards_own_table_redefining_a_nickname_or_leading_nowhere(tmp_path, monkeypatch):
    pro, env = _project(tmp_path, monkeypatch)
    g = env.global_tables()
    elsewhere = tmp_path / "Other.pretty"
    elsewhere.mkdir()
    own = LibRow("Parts", "KiCad", "${KIPRJMOD}/Other.pretty", elsewhere, Path("p"), "project")
    gone = LibRow("Gone", "KiCad", "/home/someone/Gone.pretty", Path("/home/someone/Gone.pretty"),
                  Path("p"), "project")  # fmt: skip
    tables = LibTables(g.symbols, g.footprints | {"Parts": own, "Gone": gone})
    monkeypatch.setattr(env, "for_project", lambda d: (env.variables, tables))
    found = {i.check: i for i in nicknames.project_issues(read_project(pro), env)}
    redefined = found["P-TBL-02"]
    assert redefined.severity == "warning"
    assert "3 footprint(s) on this board use it" in redefined.message
    assert str(elsewhere) in redefined.message
    dead = found["P-TBL-01"]  # an entry for another machine's folder, nothing uses it
    assert dead.severity == "warning"
    assert "/home/someone/Gone.pretty - which is not there" in dead.message


def _entity(root, sub, name, nicks):
    return Entity("footprint", name, str(root), sub, f"{root}/{sub}/{name}.kicad_mod",
                  nicknames=nicks)  # fmt: skip


def test_a_folder_asked_for_by_its_own_name_and_one_known_twice(tmp_path, monkeypatch):
    _, env = _project(tmp_path, monkeypatch)  # KiCad knows 'Parts' only
    root = tmp_path / "Lib"
    cat = Catalogue(
        entities=[_entity(root, "Robo_Graphics.pretty", "LOGO", ["Graphics"]),
                  _entity(root, "Library.pretty", "R_0603", ["My Footprints"]),
                  _entity(root, "Twice.pretty", "X", ["A", "B"])],
        uses=[Use("footprint", "p1", "Board1", "b", "G1", "Robo_Graphics:LOGO"),
              Use("footprint", "p2", "Board2", "b", "G1", "Robo_Graphics:LOGO"),
              # EasyEDA calls every board's own library 'Library': a name alone is no proof
              Use("footprint", "p3", "Board3", "b", "U1", "Library:SOMETHING_ELSE")],
    )  # fmt: skip
    found = nicknames.library_issues(cat, env, [root])[str(root)]
    by_target = {i.target: i for i in found}
    asked = by_target["Robo_Graphics.pretty"]
    assert asked.check == "L-NICK-01" and "(Board1, Board2)" in asked.message
    assert "KiCad knows it only as 'Graphics'" in asked.message
    assert "Library.pretty" not in by_target
    assert by_target["Twice.pretty"].check == "L-NICK-02"


def test_the_nicknames_column():
    lib = {"sub_libraries": [
        {"kind": "symbols", "name": "Shared.kicad_symdir", "nicknames": ["Shared"]},
        {"kind": "footprints", "name": "Shared.pretty", "nicknames": ["Shared"]},
        {"kind": "footprints", "name": "Shared_Graphics.pretty", "nicknames": ["Graphics"]},
        {"kind": "footprints", "name": "Old.pretty", "nicknames": []},
    ]}  # fmt: skip
    assert nicknames.library_nicknames(lib) == [
        ("Shared", "footprints, symbols"), ("Graphics", "Shared_Graphics.pretty"),
    ]  # fmt: skip
