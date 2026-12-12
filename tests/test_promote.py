"""Promotion into a home library and registration in KiCad - all in a sandbox.

The library is a throw-away git repository, and KiCad's configuration is a scratch folder
reached through KICAD_CONFIG_HOME (which kicad-cli honours too), so neither the user's
libraries nor their KiCad settings are touched.
"""

import json
import shutil
from pathlib import Path

import pytest

from conftest import commit_all as _commit_all
from kicadsanity import fixes, kicadcli, kicadenv, promote, register, sexpr
from kicadsanity.scan import scan_project

BASIC = [f for f in fixes.DEFAULT_FIXERS if f not in ("F-SWAP", "F-MODEL-ALIGN")]
FAKE_STEP = b"ISO-10303-21;\n" + bytes(range(256)) * 50


def _fixed_project(imported_boards, key: str, env) -> Path:
    project = imported_boards[key]
    _commit_all(project, "as imported")
    fixes.apply(fixes.plan_project(project, env, BASIC, fetch=lambda _id: FAKE_STEP + _id.encode()))
    _commit_all(project, "kicadsanity fixes")
    return project


def test_promotion_end_to_end(imported_boards, sandbox):
    env, library = sandbox
    main = imported_boards["main"]
    boards = {"second": shutil.copytree(main, main.parent / "second")}  # as imported, too
    project = _fixed_project(imported_boards, "main", env)
    dest = promote.default_destination(library)
    assert (dest.nickname, dest.symbol_file.name, dest.footprint_dir.name) == (
        "PartsLib", "PartsLib.kicad_symdir", "PartsLib.pretty",
    )  # fmt: skip

    plan = promote.plan_promotion(project, env, dest)
    assert not (library / "PartsLib.pretty").exists()  # planning writes nothing
    promoted = {a.target for a in plan.actions if a.fixer == "F-PROMOTE"}
    assert {"C0603", "LGA-8_L4.0-W3.0_SPK0641HT4H-1", "CONN-SMD_4P-P1.00_SM04B-SRSS-TB-LF-SN"
            } <= promoted  # footprints  # fmt: skip
    assert {"SPK0641HT4H-1", "GND", "VCC", "ESD5341N-ES"} <= promoted  # symbols
    merged = next(a for a in plan.actions if a.target == "ESD5341N-ES")
    assert "merges ESD5341N-ES_1, ESD5341N-ES_2" in merged.description  # 3 copies -> 1 symbol
    # the mounting holes have no symbol: they stay on the board, not in the library
    holes = "Pad_gge2061, Pad_gge2088, Pad_gge2564, Pad_gge2570"
    assert [a.target for a in plan.skipped] == [holes]

    registration = register.plan_registration(env, dest)
    assert registration.variable == "KICAD_LIB_1" and registration.variable_is_new
    assert [(t, n) for t, n, _ in registration.rows] == [
        ("sym-lib-table", "PartsLib"), ("fp-lib-table", "PartsLib"),
    ]  # fmt: skip
    backups = register.apply_registration(registration)
    assert len(backups) == 3 and all(b.is_file() for b in backups)
    fixes.apply(plan)

    # the library: the existing (CRLF) file untouched, one new file per symbol, each with a
    # footprint
    symdir = library / "PartsLib.kicad_symdir"
    text = (symdir / "EXISTING.kicad_sym").read_bytes().decode()
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    symbols = {
        s.arg(0): s
        for f in symdir.glob("*.kicad_sym")
        for s in sexpr.load(f).root.find_all("symbol")
    }
    assert "EXISTING" in symbols and "Test Point 1mm No Silk_1" not in symbols
    assert (symdir / "CL10B104KO8NNNC.kicad_sym").is_file()
    assert symbols["CL10B104KO8NNNC"].prop("Footprint") == "PartsLib:C0603"
    assert symbols["CL10B104KO8NNNC"].prop("Reference") == "C"  # not the instance's "C2"
    assert (library / "PartsLib.pretty" / "C0603.kicad_mod").is_file()

    # the project now resolves everything from the library...
    after = scan_project(project, kicadenv.discover())
    assert after["sources"]["symbols"] == {"library": 19}
    assert after["sources"]["footprints"] == {"library": 19, "local": 4}  # + mounting holes
    assert not {"P-SYM-01", "P-SYM-05", "P-FP-01"} & set(after["summary"]["by_check"])
    # ...and KiCad itself agrees: no library complaints left in ERC or DRC
    erc = kicadcli.run_erc(env, next(project.glob("*.kicad_sch")))
    assert not {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"} & set(
        erc.by_type
    )
    drc = kicadcli.run_drc(env, next(project.glob("*.kicad_pcb")))
    assert "footprint_symbol_mismatch" not in drc.parity_by_type

    # a second project finds the shared parts already there and only links to them
    second = promote.plan_promotion(_fixed_project(boards, "second", env), env, dest)
    relinked = {a.target for a in second.actions if a.fixer.startswith("F-RELINK")}
    assert {"SPK0641HT4H-1", "CL10B104KO8NNNC", "GND", "VCC", "C0603"} <= relinked
    assert not register.plan_registration(kicadenv.discover(), dest).edits  # already registered


def test_promotion_into_a_symdir_named_by_the_manifest(imported_boards, sandbox):
    env, library = sandbox
    project = _fixed_project(imported_boards, "main", env)
    folder = library / "Robo.kicad_symdir"
    folder.mkdir()
    (folder / "EXISTING.kicad_sym").write_text(
        (library / "PartsLib.kicad_symdir" / "EXISTING.kicad_sym").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (library / "kicad-library.toml").write_text(
        '[layout]\nsymbols = "Robo.kicad_symdir"\nfootprints = "Robo.pretty"\n', encoding="utf-8"
    )
    dest = promote.default_destination(library)  # the manifest wins over the other symdir
    assert dest.nickname == "Robo"
    assert dest.symbol_file.name == "Robo.kicad_symdir"
    assert "EXISTING" in dest.library_symbols()
    assert register.plan_registration(env, dest).rows[0][2].endswith("/Robo.kicad_symdir")

    plan = promote.plan_promotion(project, env, dest)
    new = {p.name: after for p, (_, after) in plan.edits.items() if p.parent == folder}
    assert {"SPK0641HT4H-1.kicad_sym", "GND.kicad_sym"} <= set(new)  # one file per symbol
    assert folder / "EXISTING.kicad_sym" not in plan.edits
    assert not any(p.parent == library / "PartsLib.kicad_symdir" for p in plan.edits)
    one = sexpr.parse(new["SPK0641HT4H-1.kicad_sym"]).root.find_all("symbol")
    assert [s.arg(0) for s in one] == ["SPK0641HT4H-1"]
    sheet = next(after for p, (_, after) in plan.edits.items() if p.suffix == ".kicad_sch")
    assert '"Robo:SPK0641HT4H-1"' in sheet


def test_registration_only_adds_and_reports_broken_rows(sandbox):
    env, library = sandbox
    table = env.config_dir / "sym-lib-table"
    before = table.read_text(encoding="utf-8")
    broken = (
        '(lib (name "Gone") (type "KiCad") (uri "C:/nowhere/gone.kicad_sym") '
        '(options "") (descr ""))'
    )
    table.write_text(before.rstrip().rstrip(")") + f"\t{broken}\n)\n", encoding="utf-8")

    env = kicadenv.discover()
    plan = register.plan_registration(env, promote.default_destination(library))
    assert any("'Gone'" in row for row in plan.broken_rows)  # reported...
    register.apply_registration(plan)
    rows = [r.get("name") for r in sexpr.load(table).root.find_all("lib")]
    assert "Gone" in rows and "PartsLib" in rows  # ...never removed
    data = json.loads((env.config_dir / "kicad_common.json").read_text(encoding="utf-8"))
    assert data["environment"]["vars"] == {"KICAD_LIB_1": str(library)}


def test_nickname_clash_is_refused(sandbox, tmp_path):
    env, library = sandbox
    other = tmp_path / "elsewhere" / "PartsLib.kicad_sym"
    table = env.config_dir / "sym-lib-table"
    clash = (
        f'(lib (name "PartsLib") (type "KiCad") (uri "{other.as_posix()}") (options "") (descr ""))'
    )
    text = table.read_text(encoding="utf-8")
    table.write_text(text.rstrip().rstrip(")") + f"\t{clash}\n)\n", encoding="utf-8")
    plan = register.plan_registration(kicadenv.discover(), promote.default_destination(library))
    assert any("already used" in p for p in plan.problems)
    with pytest.raises(RuntimeError, match="already used"):
        register.apply_registration(plan)


def test_refuses_while_kicad_is_running(sandbox, monkeypatch):
    env, library = sandbox
    plan = register.plan_registration(env, promote.default_destination(library))
    monkeypatch.setattr(register, "kicad_running", lambda: ["pcbnew"])
    with pytest.raises(RuntimeError, match="KiCad is running"):
        register.apply_registration(plan)
    assert "PartsLib" not in (env.config_dir / "sym-lib-table").read_text(encoding="utf-8")


def _add_row(env, file_name: str, nickname: str, target: Path) -> None:
    table = env.config_dir / file_name
    row = (
        f'(lib (name "{nickname}") (type "KiCad") (uri "{target.as_posix()}") '
        f'(options "") (descr ""))'
    )
    text = table.read_text(encoding="utf-8")
    table.write_text(text.rstrip().rstrip(")") + f"\t{row}\n)\n", encoding="utf-8")


def test_destination_keeps_the_nicknames_kicad_already_has(sandbox):
    """A library registered as 'Lib Symbols' + 'Lib Footprints', its footprints in a folder
    the manifest names: written to under those, never registered again under another."""
    env, library = sandbox
    (library / "Library.pretty").mkdir()
    (library / "kicad-library.toml").write_text(
        '[layout]\nsymbols = "PartsLib.kicad_symdir"\nfootprints = "Library.pretty"\n',
        encoding="utf-8",
    )
    _add_row(env, "sym-lib-table", "Lib Symbols", library / "PartsLib.kicad_symdir")
    _add_row(env, "fp-lib-table", "Lib Footprints", library / "Library.pretty")
    env = kicadenv.discover()

    dest = promote.default_destination(library, env)
    assert (dest.nickname, dest.footprint_nickname) == ("Lib Symbols", "Lib Footprints")
    assert dest.symbol_file == library / "PartsLib.kicad_symdir"
    assert dest.footprint_dir == library / "Library.pretty"
    reg = register.plan_registration(env, dest)
    assert not reg.edits and not reg.problems

    plain = promote.default_destination(library)  # without KiCad's list: the layout's folders
    assert (plain.nickname, plain.footprint_nickname) == ("PartsLib", "PartsLib")
    assert plain.footprint_dir == library / "Library.pretty"


def test_a_name_with_a_slash_gets_a_library_name():
    assert promote.library_name("PTSM 0,5/ 2-HH-2,5-SMD") == "PTSM 0,5_ 2-HH-2,5-SMD"
    assert promote.library_name("R_0603") == "R_0603"
    symbol = sexpr.parse(
        '(symbol "A/B" (property "Value" "A/B") (symbol "A/B_0_1") (symbol "A/B_1_1"))'
    ).root
    renamed = promote._renamed(symbol, "A_B")
    assert [s.arg(0) for s in [renamed, *renamed.find_all("symbol")]] == [
        "A_B", "A_B_0_1", "A_B_1_1"
    ]
    assert renamed.prop("Value") == "A/B" and symbol.arg(0) == "A/B"  # a copy; the value stays
