"""The catalogue: signatures (logical vs style), entities, and who uses what."""
# ruff: noqa: E501  (KiCad file literals are long)

from pathlib import Path

from kicadsanity import catalogue, kicadenv, sexpr, signatures

PAD = '(pad "{n}" smd rect (at {x} 0) (size 0.8 0.9) (layers "F.Cu" "F.Mask" "F.Paste"))'
SILK = '(fp_line (start {a} -0.7) (end {b} -0.7) (stroke (width 0.12) (type default)) (layer "F.SilkS"))'
CRTYD = '(fp_rect (start -1.35 -0.7) (end 1.35 0.7) (stroke (width 0.05) (type default)) (fill no) (layer "F.CrtYd"))'


def footprint(
    name="C_0603", pads=((1, -0.7), (2, 0.7)), silk=(-1.4, 1.4), courtyard=CRTYD, extra=""
):
    body = (
        " ".join(PAD.format(n=n, x=x) for n, x in pads)
        + SILK.format(a=silk[0], b=silk[1])
        + courtyard
        + extra
    )
    return f'(footprint "{name}" (layer "F.Cu") (attr smd) {body})'


def symbol(
    name="X",
    pins=(("1", "A", "passive", 0), ("2", "B", "passive", 5.08)),
    footprint="L:F",
    text="x",
):
    body = " ".join(
        f'(pin {kind} line (at {y} 0 0) (length 2.54) (name "{n}") (number "{num}"))'
        for num, n, kind, y in pins
    )
    return (
        f'(symbol "{name}" (property "Reference" "U") (property "Footprint" "{footprint}") '
        f'(symbol "{name}_0_1" (text "{text}" (at 0 0 0))) (symbol "{name}_1_1" {body}))'
    )


def test_style_and_logical_differences_are_told_apart_for_footprints():
    a = sexpr.parse(footprint()).root
    same_but_silk = sexpr.parse(footprint(silk=(-1.6, 1.6))).root
    pad_moved = sexpr.parse(footprint(pads=((1, -0.75), (2, 0.75)))).root
    keepout = sexpr.parse(footprint(extra='(zone (layers "F.Cu") (keepout (tracks not_allowed)) '
                                          '(polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))')).root  # fmt: skip
    assert signatures.compare("footprint", a, same_but_silk) == (
        "style",
        ["graphics differ (same layers, different shapes)"],
    )
    kind, notes = signatures.compare("footprint", a, pad_moved)
    assert kind == "logical" and notes == ["pad 1: position differs", "pad 2: position differs"]
    assert signatures.compare("footprint", a, keepout)[0] == "logical"
    assert signatures.compare("footprint", a, sexpr.parse(footprint()).root) == ("identical", [])
    # the hashes agree with the comparison
    assert (
        signatures.signatures("footprint", a)[0]
        == signatures.signatures("footprint", same_but_silk)[0]
    )
    assert (
        signatures.signatures("footprint", a)[1]
        != signatures.signatures("footprint", same_but_silk)[1]
    )


def test_style_and_logical_differences_are_told_apart_for_symbols():
    a = sexpr.parse(symbol()).root
    redrawn = sexpr.parse(
        symbol(text="y", pins=(("1", "A", "passive", 0), ("2", "B", "passive", 7.62)))
    ).root
    retyped = sexpr.parse(symbol(pins=(("1", "A", "input", 0), ("2", "B", "passive", 5.08)))).root
    other_fp = sexpr.parse(symbol(footprint="L:G")).root
    assert signatures.compare("symbol", a, redrawn) == (
        "style",
        ["pins are drawn in different places or lengths", "the drawing or text differs"],
    )
    assert signatures.compare("symbol", a, retyped) == (
        "logical",
        ["pin 1: A passive here, A input there"],
    )
    assert signatures.compare("symbol", a, other_fp) == (
        "logical",
        ["footprint 'L:F' here, 'L:G' there"],
    )


def test_the_catalogue_knows_every_entity_and_who_uses_it(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "Lib"
    (lib / "Parts.pretty").mkdir(parents=True)
    (lib / "Parts.pretty" / "C_0603.kicad_mod").write_text(footprint(), encoding="utf-8")
    (lib / "Parts.pretty" / "C_0603_copy.kicad_mod").write_text(
        footprint(name="C_0603_copy", silk=(-1.6, 1.6)), encoding="utf-8"
    )
    (lib / "Parts.pretty" / "R_0603.kicad_mod").write_text(
        footprint(name="R_0603", pads=((1, -0.8), (2, 0.8))), encoding="utf-8"
    )
    (lib / "Parts.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") '
        + symbol("CAP", footprint="Parts:C_0603")
        + symbol("RES", footprint="Parts:R_0603")
        + ")",
        encoding="utf-8",
    )
    env = kicadenv.discover()
    # register the library under a nickname, as KiCad would, via a fake global table
    from kicadsanity.kicadenv import LibRow, LibTables

    real = env.global_tables()  # KiCad's own rows stay: stock uses must resolve as stock
    sym_row = LibRow("Parts", "KiCad", str(lib / "Parts.kicad_sym"), lib / "Parts.kicad_sym",
                     Path("t"), "global")  # fmt: skip
    fp_row = LibRow("Parts", "KiCad", str(lib / "Parts.pretty"), lib / "Parts.pretty",
                    Path("t"), "global")  # fmt: skip
    tables = LibTables(real.symbols | {"Parts": sym_row}, real.footprints | {"Parts": fp_row})
    monkeypatch.setattr(env, "global_tables", lambda: tables)
    monkeypatch.setattr(env, "for_project", lambda d: (None, tables))

    pro = tmp_path / "Blinky" / "Blinky.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    pro.with_suffix(".kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "s") (lib_symbols) '
        '(symbol (lib_id "Parts:CAP") (at 0 0 0) (unit 1) (uuid "a") (property "Reference" "C1") (property "Value" "1u"))'
        '(symbol (lib_id "Parts:CAP") (at 0 0 0) (unit 1) (uuid "b") (property "Reference" "C2") (property "Value" "1u"))'
        '(symbol (lib_id "Device:R") (at 0 0 0) (unit 1) (uuid "c") (property "Reference" "R9") (property "Value" "1k"))'
        '(symbol (lib_id "Gone:X") (at 0 0 0) (unit 1) (uuid "d") (property "Reference" "U7") (property "Value" "?"))'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        '(footprint "Parts:C_0603" (layer "F.Cu") (uuid "f1") (at 1 1) (property "Reference" "C1" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))'
        '(footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") (uuid "f2") (at 2 2) (property "Reference" "R9" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))',
        encoding="utf-8",
    )

    cat = catalogue.build(env, [lib], [pro])
    assert not cat.problems
    names = sorted((e.kind, e.name) for e in cat.entities)
    assert names == [("footprint", "C_0603"), ("footprint", "C_0603_copy"), ("footprint", "R_0603"),
                     ("symbol", "CAP"), ("symbol", "RES")]  # fmt: skip
    cap = next(e for e in cat.entities if e.name == "CAP")
    assert cap.lib_ids() == ["Parts:CAP"] and cat.used_by_text(cap) == "Blinky (C1, C2)"
    # the footprint C_0603 is used by the board directly AND named by a used symbol
    unused = {(e.kind, e.name) for e in cat.unused(str(lib))}
    assert unused == {("footprint", "C_0603_copy"), ("symbol", "RES"), ("footprint", "R_0603")}
    # R_0603 is unused only because RES is: it would count as used the moment RES is placed
    stock = [u for u in cat.uses if u.stock]
    assert {(u.ref, u.lib_id) for u in stock} == {
        ("R9", "Device:R"),
        ("R9", "Resistor_SMD:R_0603_1608Metric"),
    }
    assert [(u.ref, u.lib_id) for u in cat.unresolved()] == [("U7", "Gone:X")]
    # same thing, different name - a style-only copy
    groups = cat.same_thing("footprint")
    assert [[e.name for e in g] for g in groups] == [["C_0603", "C_0603_copy"]]
    block = catalogue.usage_block(cat, lib)
    assert block["boards_known"] == 1 and block["used"] == 2 and block["unused"] == 3

    # the cache is used the second time (files unchanged) and gives the same answer
    again = catalogue.build(env, [lib], [pro])
    assert [e.logical for e in again.entities] == [e.logical for e in cat.entities]


def test_a_logo_footprint_is_its_drawing():
    """Seen for real: 16 logo footprints (no pads) were reported as 'identical' to each other."""
    logo_a = sexpr.parse('(footprint "LogoA" (layer "F.Cu") (attr board_only exclude_from_bom) '
                         '(fp_poly (pts (xy 0 0) (xy 1 0) (xy 1 1)) (layer "F.SilkS")))').root  # fmt: skip
    logo_b = sexpr.parse('(footprint "LogoB" (layer "F.Cu") (attr board_only exclude_from_bom) '
                         '(fp_poly (pts (xy 0 0) (xy 2 0) (xy 2 2)) (layer "F.SilkS")))').root  # fmt: skip
    assert (
        signatures.signatures("footprint", logo_a)[0]
        != signatures.signatures("footprint", logo_b)[0]
    )
    assert (
        signatures.signatures("footprint", logo_a)[0]
        == signatures.signatures("footprint", logo_a)[0]
    )


def test_used_by_for_a_symdir_and_a_nickname_kicad_does_not_know(tmp_path, monkeypatch):
    """2026-10-02: 'The used by column is empty for all library rows in Kicad_Libs'."""
    from kicadsanity.kicadenv import LibRow, LibTables
    from kicadsanity.scan import attach_used_by

    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "Lib"
    (lib / "Robo.kicad_symdir").mkdir(parents=True)
    (lib / "Robo.kicad_symdir" / "CAP.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") ' + symbol("CAP") + ")",
        encoding="utf-8",
    )
    (lib / "Robo_Graphics.pretty").mkdir()
    (lib / "Robo_Graphics.pretty" / "LOGO.kicad_mod").write_text(footprint(name="LOGO"),
                                                                  encoding="utf-8")  # fmt: skip
    env = kicadenv.discover()
    real = env.global_tables()
    sym = LibRow("Robo", "KiCad", "x", lib / "Robo.kicad_symdir", Path("t"), "global")
    # the folder is known to KiCad only as 'Graphics'; the board asks for 'Robo_Graphics'
    fp = LibRow("Graphics", "KiCad", "y", lib / "Robo_Graphics.pretty", Path("t"), "global")
    tables = LibTables(real.symbols | {"Robo": sym}, real.footprints | {"Graphics": fp})
    monkeypatch.setattr(env, "global_tables", lambda: tables)
    monkeypatch.setattr(env, "for_project", lambda d: (None, tables))
    pro = tmp_path / "Blinky" / "Blinky.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    pro.with_suffix(".kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "s") (lib_symbols) '
        '(symbol (lib_id "Robo:CAP") (at 0 0 0) (unit 1) (uuid "a") (property "Reference" "C1") (property "Value" "1u"))'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        '(footprint "Robo_Graphics:LOGO" (layer "F.Cu") (uuid "f1") (at 1 1) (property "Reference" "G1" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [lib], [pro])
    block = {
        "usage": catalogue.usage_block(cat, lib),
        "symbols": [{"name": "CAP", "file": str(lib / "Robo.kicad_symdir")}],
        "footprints": [{"name": "LOGO", "file": str(lib / "Robo_Graphics.pretty" / "LOGO.kicad_mod")}],
    }
    attach_used_by(block)
    assert block["symbols"][0]["used_by"] == "Blinky (C1)"  # the row names the symdir folder
    assert block["footprints"][0]["used_by"] == "Blinky (G1)"  # by its folder's name


def test_a_use_under_a_nickname_whose_folder_has_gone_resolves_by_the_part_name(tmp_path, monkeypatch):
    """Stage 1 (2026-10-17) folded Shared_Opto.pretty into Shared.pretty; boards still say
    'Shared_Opto:SK6812Side'. Those uses resolved to nothing, 42 footprints read as unused
    and were deleted. A name only one known library part has is that part."""
    from kicadsanity.kicadenv import LibRow, LibTables

    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "Lib"
    (lib / "Robo.pretty").mkdir(parents=True)
    (lib / "Robo.pretty" / "LED.kicad_mod").write_text(footprint(name="LED"), encoding="utf-8")
    (lib / "Robo.pretty" / "TWIN.kicad_mod").write_text(footprint(name="TWIN"), encoding="utf-8")
    (lib / "Other.pretty").mkdir()
    (lib / "Other.pretty" / "TWIN.kicad_mod").write_text(footprint(name="TWIN"), encoding="utf-8")
    env = kicadenv.discover()
    real = env.global_tables()
    fp = LibRow("Robo", "KiCad", "y", lib / "Robo.pretty", Path("t"), "global")
    tables = LibTables(real.symbols, real.footprints | {"Robo": fp})
    monkeypatch.setattr(env, "global_tables", lambda: tables)
    monkeypatch.setattr(env, "for_project", lambda d: (None, tables))
    pro = tmp_path / "Blinky" / "Blinky.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        '(footprint "Robo_Opto:LED" (layer "F.Cu") (uuid "f1") (at 1 1) (property "Reference" "D1" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))'
        '(footprint "Robo_Opto:TWIN" (layer "F.Cu") (uuid "f2") (at 5 5) (property "Reference" "D2" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [lib], [pro])
    led = next(e for e in cat.entities if e.name == "LED")
    assert cat.used_by_text(led) == "Blinky (D1)"
    assert led not in cat.unused(str(lib))
    # two library parts share the name TWIN: nothing is guessed, both still read as unused
    twins = [e for e in cat.entities if e.name == "TWIN"]
    assert all(cat.used_by_text(e) == "" for e in twins)
    assert all(e in cat.unused(str(lib)) for e in twins)
