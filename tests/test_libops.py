"""Library operations: merge, rename, move, mend a table entry - all relinking known boards."""
# ruff: noqa: E501  (KiCad file literals are long)

from kicadsanity import catalogue, fixes, kicadenv, libops, sexpr
from kicadsanity.kicadenv import LibRow, LibTables
from test_catalogue import footprint, symbol
from test_catchecks import _lib


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(tmp_path / "kicad"))  # kicad_running() -> []
    env = kicadenv.discover()
    a, b = tmp_path / "LibA", tmp_path / "LibB"
    sa, fa = _lib(
        a,
        "A",
        symbol("CAP", footprint="A:C_0603") + symbol("RES", footprint="A:R_0603"),
        {"C_0603": footprint(), "R_0603": footprint(name="R_0603", pads=((1, -0.8), (2, 0.8)))},
    )
    sb, fb = _lib(
        b,
        "B",
        symbol("CAP", footprint="A:C_0603", text="other"),
        {"C_0603": footprint(silk=(-1.6, 1.6))},
    )
    table = tmp_path / "kicad" / "sym-lib-table"
    table.parent.mkdir()
    table.write_text(
        '(sym_lib_table (version 7)\n\t(lib (name "Gone") (type "KiCad") (uri "${NOWHERE}/x.kicad_sym") (options "") (descr ""))\n)\n',
        encoding="utf-8",
    )
    broken = LibRow(
        "Gone", "KiCad", "${NOWHERE}/x.kicad_sym", None, table, "global", missing_vars=("NOWHERE",)
    )
    real = env.global_tables()
    tables = LibTables(
        real.symbols | {"A": sa, "B": sb, "Gone": broken}, real.footprints | {"A": fa, "B": fb}
    )
    monkeypatch.setattr(env, "global_tables", lambda: tables)
    monkeypatch.setattr(env, "for_project", lambda d: (None, tables))
    pro = tmp_path / "P" / "P.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    pro.with_suffix(".kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "s") (lib_symbols '
        + symbol("B:CAP", footprint="A:C_0603", text="other")
        + ") "
        '(symbol (lib_id "B:CAP") (at 0 0 0) (unit 1) (uuid "a") (property "Reference" "C1") (property "Value" "1u") (property "Footprint" "A:C_0603"))'
        '(symbol (lib_id "Gone:X") (at 0 0 0) (unit 1) (uuid "d") (property "Reference" "U7") (property "Value" "?"))'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        '(footprint "A:C_0603" (layer "F.Cu") (uuid "f1") (at 1 1) (property "Reference" "C1" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [a, b], [pro])
    return env, cat, a, b, pro


def _entity(cat, kind, name, sub):
    return next(
        e for e in cat.entities if e.kind == kind and e.name == name and e.sub_library == sub
    )


def test_merge_points_the_board_at_the_kept_copy_and_removes_the_other(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    keep, other = (
        _entity(cat, "symbol", "CAP", "A.kicad_sym"),
        _entity(cat, "symbol", "CAP", "B.kicad_sym"),
    )
    plan = libops.plan_merge(cat, env, keep, [other])
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "P: C1: B:CAP -> A:CAP" in texts and "CAP: removed from B.kicad_sym" in texts
    assert any("board it does not know" in s.description for s in plan.skipped)
    assert not plan.deletes  # a symbol leaves by editing its file; nothing is deleted
    fixes.apply(plan, label="merge CAP")
    sch = sexpr.load(pro.with_suffix(".kicad_sch")).root
    inst = next(s for s in sch.find_all("symbol") if s.prop("Reference") == "C1")
    assert inst.get("lib_id") == "A:CAP"
    embedded = [s.arg(0) for s in sch.find("lib_symbols").find_all("symbol")]
    assert embedded == ["A:CAP"]  # the embedded copy IS the kept one now
    assert "other" not in sexpr.load(pro.with_suffix(".kicad_sch")).root.find("lib_symbols").dumps()
    assert not [
        s for s in sexpr.load(b / "B.kicad_sym").root.find_all("symbol") if s.arg(0) == "CAP"
    ]

    # a copy that is NOT the same thing is never merged
    res = _entity(cat, "symbol", "RES", "A.kicad_sym")
    plan = libops.plan_merge(cat, env, keep, [res])
    assert plan.empty and "NOT the same thing" in plan.skipped[0].description


def test_rename_changes_the_library_and_every_known_use(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    fp = _entity(cat, "footprint", "C_0603", "A.pretty")
    plan = libops.plan_rename(cat, env, fp, "C_0603_1608")
    assert plan.deletes == [a / "A.pretty" / "C_0603.kicad_mod"]
    assert (a / "A.pretty" / "C_0603_1608.kicad_mod") in plan.edits
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "CAP: Footprint field now A:C_0603_1608" in texts  # library symbols naming it
    assert "P: C1: A:C_0603 -> A:C_0603_1608" in texts  # board footprint AND the instance's field
    sch_after = plan.edits[pro.with_suffix(".kicad_sch")][1]
    assert '"A:C_0603_1608"' in sch_after and '"A:C_0603"' not in sch_after
    assert libops.plan_rename(cat, env, fp, "bad name").skipped


def test_move_copies_into_the_destination_and_relinks(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    res = _entity(cat, "symbol", "RES", "A.kicad_sym")
    plan = libops.plan_move(cat, env, res, b / "B.kicad_sym")
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "RES: copied into B.kicad_sym" in texts and "RES: removed from A.kicad_sym" in texts
    fixes.apply(plan, label="move RES")
    assert [
        s.arg(0) for s in sexpr.load(b / "B.kicad_sym").root.find_all("symbol") if s.arg(0) == "RES"
    ]
    unregistered = libops.plan_move(cat, env, res, tmp_path / "Nowhere.kicad_sym")
    assert "not registered in KiCad" in unregistered.skipped[0].description


def test_a_table_entry_is_removed_only_when_no_known_board_uses_it(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    plan = libops.plan_table(cat, env, "symbol", "Gone", "remove")
    assert "used by P" in plan.problems[0]
    plan = libops.plan_table(cat, env, "symbol", "Gone", "repoint", str(a / "A.kicad_sym"))
    assert plan.ok and "Gone': ${NOWHERE}/x.kicad_sym ->" in plan.notes[0]
    backups = libops.apply_table(plan)
    table = tmp_path / "kicad" / "sym-lib-table"
    assert (a / "A.kicad_sym").as_posix() in table.read_text(encoding="utf-8") and backups
    assert libops.plan_table(cat, env, "symbol", "Nope", "remove").problems


def test_relink_follows_a_rename_made_outside_the_app(tmp_path, monkeypatch):
    """Seen for real: a footprint renamed in KiCad's Footprint Editor (which renames the file
    and tells nobody) left the library symbol's Footprint field and a board pointing at the
    old name."""
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    (a / "A.pretty" / "C_0603.kicad_mod").rename(a / "A.pretty" / "C_0603_NEW.kicad_mod")
    plan = libops.plan_relink(cat, env, "footprint", "A:C_0603", "A:C_0603_NEW")
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "CAP: Footprint field now A:C_0603_NEW" in texts
    assert "P: C1: A:C_0603 -> A:C_0603_NEW" in texts
    assert not plan.deletes
    assert libops.plan_relink(cat, env, "footprint", "A:C_0603", "A:NOPE").skipped


def test_relink_can_be_held_to_one_board(tmp_path, monkeypatch):
    """Stage 3 works one board at a time (2026-10-17): relinking photogate's side LED
    must not touch CTL-Foot-LEDs, which uses the same old id and has not had its turn."""
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    (a / "A.pretty" / "C_0603.kicad_mod").rename(a / "A.pretty" / "C_0603_NEW.kicad_mod")
    other = tmp_path / "Other" / "Other.kicad_pro"
    plan = libops.plan_relink(cat, env, "footprint", "A:C_0603", "A:C_0603_NEW", only_project=other)
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "CAP: Footprint field now A:C_0603_NEW" in texts  # the library is always put right
    assert not any(x.startswith("P:") for x in texts)  # board P was not asked for
    plan = libops.plan_relink(cat, env, "footprint", "A:C_0603", "A:C_0603_NEW", only_project=pro)
    assert "P: C1: A:C_0603 -> A:C_0603_NEW" in [f"{x.target}: {x.description}" for x in plan.actions]


def test_relink_puts_the_boards_own_library_right_too(tmp_path, monkeypatch):
    """thermocouple, 2026-10-18: Library:LED_4492 relinked to Shared:LED_4492 on the
    board, but the board's own library (its sym-lib-table) still gave SK6805-EC15 the old
    footprint - KiCad's Update Symbols from Library would have put it back."""
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    (a / "A.pretty" / "C_0603.kicad_mod").rename(a / "A.pretty" / "C_0603_NEW.kicad_mod")
    own = pro.parent / "Own.kicad_sym"
    own.write_text('(kicad_symbol_lib (version 20251024) (generator "x")\n\t'
                   + symbol("LED", footprint="A:C_0603") + "\n)\n", encoding="utf-8")  # fmt: skip
    tables = env.global_tables()
    row = LibRow("Own", "KiCad", "${KIPRJMOD}/Own.kicad_sym", own, pro.parent / "sym-lib-table",
                 "project")  # fmt: skip
    monkeypatch.setattr(env, "for_project",
                        lambda d: (None, LibTables(tables.symbols | {"Own": row}, tables.footprints)))  # fmt: skip
    plan = libops.plan_relink(cat, env, "footprint", "A:C_0603", "A:C_0603_NEW", only_project=pro)
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "Own:LED: Footprint field now A:C_0603_NEW (the board's own library)" in texts
    assert '"A:C_0603_NEW"' in plan.edits[own][1]


def test_a_symbol_drawn_differently_is_not_relinked(tmp_path, monkeypatch):
    """thermocouple, 2026-10-18: Library:SK6805-EC15 -> Shared:SK6805-EC15 would have
    replaced the board's drawing (pins 15.24 mm out) by the library's (10.16 / 11.43), taking
    U4's and U5's pins off their wires - the 39-pin lesson of 2026-10-11, in another tool."""
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    lib = a / "A.kicad_sym"  # laid out as KiCad writes it: one top-level symbol per line
    lib.write_text(lib.read_text(encoding="utf-8").replace(' (symbol "CAP"', '\n\t(symbol "CAP"')
                   .replace('(symbol "RES"', '\n\t(symbol "RES"'), encoding="utf-8")  # fmt: skip
    cat = catalogue.build(env, [a, b], [pro])
    plan = libops.plan_relink(cat, env, "symbol", "B:CAP", "A:CAP", only_project=pro)
    assert "P: C1: B:CAP -> A:CAP" in [f"{x.target}: {x.description}" for x in plan.actions]
    sch = pro.with_suffix(".kicad_sch")
    sch.write_text(sch.read_text(encoding="utf-8").replace("(at 5.08 0 0)", "(at 7.62 0 0)", 1),
                   encoding="utf-8")  # fmt: skip  (the board's own copy: pin 2 elsewhere)
    cat = catalogue.build(env, [a, b], [pro])
    plan = libops.plan_relink(cat, env, "symbol", "B:CAP", "A:CAP", only_project=pro)
    assert not [x for x in plan.actions if x.target == "P"] and not plan.edits
    assert "drawn differently" in plan.skipped[0].description


def test_removing_the_symbol_of_a_symbol_folder_file_removes_the_file(tmp_path):
    """SK6182Side merged into SK6812Side (2026-10-17): the merge would have left an empty
    SK6182Side.kicad_sym in Shared.kicad_symdir."""
    from kicadsanity.catalogue import SYMBOL, Entity
    from kicadsanity.fixes import FixPlan, _Docs

    symdir = tmp_path / "Lib.kicad_symdir"
    symdir.mkdir()
    one = symdir / "X.kicad_sym"
    one.write_text('(kicad_symbol_lib (version 20251024) (generator "x") (symbol "X"))',
                   encoding="utf-8")  # fmt: skip
    flat = tmp_path / "Flat.kicad_sym"
    flat.write_text('(kicad_symbol_lib (version 20251024) (generator "x") (symbol "X") (symbol "Y"))',
                    encoding="utf-8")  # fmt: skip
    docs, plan = _Docs(), FixPlan(project="libraries")
    for file in (one, flat):
        e = Entity(kind=SYMBOL, name="X", root=str(tmp_path), sub_library=file.name, file=str(file))
        libops._remove(docs, plan, "F-MERGE", e)
    assert plan.deletes == [one]
    edits = docs.edits()
    assert one not in edits and '(symbol "X")' not in edits[flat][1]
