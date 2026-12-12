"""Findings drawn from the catalogue: duplicates by name and content, stock matches, tables."""
# ruff: noqa: E501  (KiCad file literals are long)

import shutil
from pathlib import Path

from kicadsanity import catalogue, catchecks, kicadenv
from kicadsanity.kicadenv import LibRow, LibTables
from test_catalogue import footprint, symbol


def _lib(root: Path, nick: str, symbols: str, footprints: dict[str, str]) -> tuple[LibRow, LibRow]:
    (root / f"{nick}.pretty").mkdir(parents=True)
    for name, text in footprints.items():
        (root / f"{nick}.pretty" / f"{name}.kicad_mod").write_text(text, encoding="utf-8")
    (root / f"{nick}.kicad_sym").write_text(
        f'(kicad_symbol_lib (version 20251024) (generator "x") {symbols})', encoding="utf-8"
    )
    return (
        LibRow(
            nick,
            "KiCad",
            str(root / f"{nick}.kicad_sym"),
            root / f"{nick}.kicad_sym",
            Path("sym-lib-table"),
            "global",
        ),
        LibRow(
            nick,
            "KiCad",
            str(root / f"{nick}.pretty"),
            root / f"{nick}.pretty",
            Path("fp-lib-table"),
            "global",
        ),
    )


def test_duplicates_are_told_apart_by_kind_and_stock_matches_are_found(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    env = kicadenv.discover()
    stock_file = next(
        (env.global_tables().footprints["Resistor_SMD"].path).glob("R_0603_1608Metric.kicad_mod")
    )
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
        symbol("CAP", footprint="A:C_0603", text="other")  # same thing, restyled
        + symbol(
            "RES", pins=(("1", "A", "input", 0), ("2", "B", "passive", 5.08)), footprint="A:R_0603"
        ),  # different
        {
            "C_0603": footprint(silk=(-1.6, 1.6)),  # same name, same thing (style differs)
            "CAP_0603": footprint(),  # same thing as C_0603, another name
            "R_0603": footprint(name="R_0603", pads=((1, -0.9), (2, 0.9))),
        },
    )  # same name, pads differ
    shutil.copy(stock_file, b / "B.pretty" / "MyResistor.kicad_mod")  # a stock footprint, renamed
    broken = LibRow(
        "Gone",
        "KiCad",
        "${NOWHERE}/x.kicad_sym",
        None,
        Path("sym-lib-table"),
        "global",
        missing_vars=("NOWHERE",),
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
        '(kicad_sch (version 20260306) (generator "x") (uuid "s") (lib_symbols) '
        '(symbol (lib_id "B:CAP") (at 0 0 0) (unit 1) (uuid "a") (property "Reference" "C1") (property "Value" "1u"))'
        '(symbol (lib_id "Gone:X") (at 0 0 0) (unit 1) (uuid "d") (property "Reference" "U7") (property "Value" "?"))'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [a, b], [pro])
    stock = catalogue.stock_footprints(env)
    across, per_root = catchecks.check_catalogue(cat, env, [a, b], stock)
    by = {}
    for i in across:
        by.setdefault(i.check, []).append(i)

    # same name, same thing (a restyled copy): one finding, says style only
    same = [i for i in by["L-DUP-01"] if i.target == "symbol CAP"][0]
    assert "kept in 2 places (they differ only in style)" in same.message
    assert "LibB/B.kicad_sym (B): used by P (C1)" in same.message
    assert "LibA/A.kicad_sym (A): used by no known board" in same.message
    # same name, DIFFERENT thing: the pin-level difference is spelled out
    diff = {i.target: i for i in by["L-DUP-03"]}
    assert "pin 1: A passive here, A input there" in diff["symbol RES"].message
    assert "pad 1: position differs" in diff["footprint R_0603"].message
    # the same footprint under two names
    twins = [i for i in by["L-DUP-04"] if i.evidence["kind"] == "footprint"]
    assert [i.target for i in twins] == ["footprint CAP_0603 = C_0603"]
    # a footprint that is one of KiCad's own, renamed
    stock_hit = [i for i in by["L-DUP-05"] if i.target == "footprint MyResistor"][0]
    assert (
        "identical (pads, courtyard, type) to KiCad's own Resistor_SMD:R_0603_1608Metric"
        in stock_hit.message
    )
    # KiCad's table: an entry with an undefined variable, used by a known board -> error
    reg = by["L-REG-03"][0]
    assert (
        reg.severity == "error"
        and "undefined variable(s) NOWHERE" in reg.message
        and "used by P" in reg.message
    )

    # per library: usage report, never a removal
    mine = {i.check: i for i in per_root[str(a)]}
    assert "used by no board the app knows about (1 known)" in mine["L-ORPH-03"].message
    assert not any(i.fixers for i in across + per_root[str(a)] + per_root[str(b)])
