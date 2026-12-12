"""Intake of downloaded parts: vendor zips in the two layouts seen for real (synthetic copies -
the suite never touches anybody's downloads), conversion by KiCad, checks, plan, provenance."""

import tomllib
import zipfile

import pytest

from conftest import commit_all
from kicadsanity import embed, fixes, kicadenv, manifest, sexpr
from kicadsanity.parts import intake
from test_parts_model import _module, _step

# as Component Search Engine / SamacSys ships them: an OLD symbol format, a LEGACY footprint
# that names its model and carries the vendor's transform, part_info.txt, license.txt
CSE_SYMBOL = """(kicad_symbol_lib (version 20211014) (generator SamacSys_ECAD_Model)
  (symbol "SW-123" (in_bom yes) (on_board yes)
    (property "Reference" "S" (at 0 5 0) (effects (font (size 1.27 1.27))))
    (property "Value" "SW-123" (at 0 3 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "SW123" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "https://example.com/sw.pdf" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Manufacturer_Name" "Acme" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Manufacturer_Part_Number" "SW-123" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Mouser Price/Stock" "https://shop.example/x" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (symbol "SW-123_0_0"
      (pin passive line (at 0 0 0) (length 2.54) (name "A" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      (pin passive line (at 0 -2.54 0) (length 2.54) (name "B" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
    )
  )
)
"""  # noqa: E501
CSE_FOOTPRINT = """(module "SW123" (layer F.Cu)
  (descr "SW123")
  (fp_text reference S** (at 0 -7) (layer F.SilkS) (effects (font (size 1.27 1.27) (thickness 0.254))))
  (fp_text value SW123 (at 0 7) (layer F.SilkS) hide (effects (font (size 1.27 1.27) (thickness 0.254))))
  (fp_line (start -10 -5) (end 10 -5) (layer F.CrtYd) (width 0.1))
  (fp_line (start 10 -5) (end 10 5) (layer F.CrtYd) (width 0.1))
  (fp_line (start 10 5) (end -10 5) (layer F.CrtYd) (width 0.1))
  (fp_line (start -10 5) (end -10 -5) (layer F.CrtYd) (width 0.1))
  (pad 1 thru_hole circle (at -5 0) (size 2 2) (drill 1) (layers *.Cu *.Mask))
  (pad 2 thru_hole circle (at 5 0) (size 2 2) (drill 1) (layers *.Cu *.Mask))
  (model SW123.stp
    (at (xyz 0 0 0))
    (scale (xyz 1 1 1))
    (rotate (xyz -90 0 0))
  )
)
"""  # noqa: E501
LICENCE = "3. You will not distribute our models in any form useable as a PCB Library " \
          "Component - except within your own company."  # fmt: skip


@pytest.fixture
def cse_zip(tmp_path):
    path = tmp_path / "LIB_SW-123.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("SW-123/part_info.txt", "Manufacturer=Acme\nPartNumber=SW-123\nPinCount=2\n")
        z.writestr("license.txt", LICENCE)
        z.writestr("SW-123/KiCad/SW-123.kicad_sym", CSE_SYMBOL)
        z.writestr("SW-123/KiCad/SW123.kicad_mod", CSE_FOOTPRINT)
        z.writestr("SW-123/KiCad/SW-123.lib", "EESchema-LIBRARY Version 2.3\n#End Library\n")
        z.writestr("SW-123/Altium/Readme.html", "<html></html>")
        z.writestr("SW-123/3D/SW123.stp", _step(_module()))
        z.writestr("../outside.txt", "zip-slip attempt")
    return path


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "PartsLib"
    lib.mkdir()
    (lib / "README.md").write_text("parts", encoding="utf-8")
    # the path variable footprints link their 3D models through (GUIDELINES section 2)
    m = manifest.Manifest(symbol_target="PartsLib.kicad_symdir", footprint_target="PartsLib.pretty",
                          variable="PARTS_LIB")  # fmt: skip
    (lib / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    commit_all(lib)
    return lib


@pytest.fixture(scope="module")
def env():
    return kicadenv.discover()


def test_a_vendor_zip_becomes_a_checked_part_in_the_library(cse_zip, library, env, tmp_path):
    found = intake.look(cse_zip, library, env)
    assert not (tmp_path / "outside.txt").exists()  # nothing is unpacked outside the cache
    assert found.bundle.vendor == "Component Search Engine (SamacSys)"
    assert not found.record.blocked, [str(c) for c in found.record.checks]
    by_id = {c.id: c for c in found.record.checks}
    assert by_id["X-PINPAD"].status == "pass" and by_id["F-COURTYARD"].status == "pass"
    assert by_id["P-LICENCE"].status == "warn" and "own company" in by_id["P-LICENCE"].text
    # the vendor placed the model on purpose: that comes first, computed ones as alternatives
    assert found.placements[0].label.startswith("as placed by Component Search Engine")
    assert found.placements[0].rotate == (-90.0, 0.0, 0.0) and len(found.placements) > 1

    plan = intake.plan(found)
    assert fixes.gate_problems(list(plan.edits)) == []
    fixes.apply(plan)

    symbol = sexpr.load(library / "PartsLib.kicad_symdir" / "SW-123.kicad_sym").root.find("symbol")
    assert symbol.arg(0) == "SW-123"  # one file per symbol, in the canonical symdir
    assert symbol.prop("Footprint") == "PartsLib:SW123"  # points into THIS library
    assert symbol.prop("MPN") == "SW-123" and symbol.prop("Manufacturer") == "Acme"
    assert symbol.prop("Mouser Price/Stock") is None  # shop links go stale
    footprint = sexpr.load(library / "PartsLib.pretty" / "SW123.kicad_mod").root
    assert footprint.head == "footprint"  # KiCad converted the legacy (module ...)
    # the model is a file in the library's .3dshapes, linked - not embedded
    assert footprint.find("model").arg(0) == "${PARTS_LIB}/PartsLib.3dshapes/SW123.stp"
    assert (library / "PartsLib.3dshapes" / "SW123.stp").read_bytes() == _step(_module())
    assert embed.read_embedded(footprint) == []

    ledger = tomllib.loads((library / "parts-provenance.toml").read_text(encoding="utf-8"))
    assert set(ledger) == {"symbol:PartsLib/SW-123", "footprint:PartsLib/SW123",
                           "footprint:PartsLib/SW123/model"}  # fmt: skip
    entry = ledger["footprint:PartsLib/SW123"]
    assert entry["source"].startswith("Component Search Engine")
    assert (
        entry["origin"] == "LIB_SW-123.zip : SW123.kicad_mod" and "own company" in entry["licence"]
    )

    # KiCad reads what was written, and a second go adds nothing twice
    commit_all(library, "part")
    again = intake.look(cse_zip, library, env)
    assert sorted(again.already) == ["footprint SW123", "symbol SW-123"]
    assert not intake.plan(again).edits


def test_a_library_kicad_knows_by_other_nicknames_is_written_under_them(
    cse_zip, library, monkeypatch
):
    """MyKiCadLibrary: folders Symbols.kicad_symdir / Library.pretty, registered in KiCad as
    'My Symbols' / 'My Footprints'. The symbol must name the footprint the way KiCad finds
    it; the provenance keys stay by folder, as every other writer of the ledger has them."""
    from pathlib import Path

    from kicadsanity.kicadenv import LibRow, LibTables

    env = kicadenv.discover()
    real = env.global_tables()
    symdir, pretty = library / "PartsLib.kicad_symdir", library / "PartsLib.pretty"
    sym_row = LibRow("My Symbols", "KiCad", str(symdir), symdir, Path("t"), "global")
    fp_row = LibRow("My Footprints", "KiCad", str(pretty), pretty, Path("t"), "global")
    tables = LibTables(real.symbols | {"My Symbols": sym_row},
                       real.footprints | {"My Footprints": fp_row})  # fmt: skip
    monkeypatch.setattr(env, "global_tables", lambda: tables)

    fixes.apply(intake.plan(intake.look(cse_zip, library, env)))

    symbol = sexpr.load(symdir / "SW-123.kicad_sym").root.find("symbol")
    assert symbol.prop("Footprint") == "My Footprints:SW123"
    assert symbol.prop("Value") == "SW-123"  # a vendor's own name is kept, value and all
    ledger = tomllib.loads((library / "parts-provenance.toml").read_text(encoding="utf-8"))
    assert set(ledger) == {"symbol:PartsLib/SW-123", "footprint:PartsLib/SW123",
                           "footprint:PartsLib/SW123/model"}  # fmt: skip


def test_an_lcsc_part_is_named_by_its_part_number_in_a_name_windows_can_store(tmp_path):
    """C12624 came out of EasyEDA as '0603 Green 509-620mcd'; C19193807's part number
    'XDFH-0254-2*5P' crashed the write, '*' being no part of a Windows file name."""
    symbol = sexpr.parse(
        '(symbol "0603 Green 509-620mcd" (symbol "0603 Green 509-620mcd_0_1")'
        ' (symbol "0603 Green 509-620mcd_1_1"))'
    ).root
    lcsc = intake.Bundle(tmp_path, tmp_path, vendor="LCSC / EasyEDA",
                         meta={"PartNumber": "KT-0603G"})  # fmt: skip
    assert intake._symbol_name(symbol, lcsc) == "KT-0603G"
    intake._rename_symbol(symbol, "KT-0603G")
    assert [s.arg(0) for s in symbol.walk() if s.head == "symbol"] == [
        "KT-0603G", "KT-0603G_0_1", "KT-0603G_1_1"]  # fmt: skip

    header = intake.Bundle(tmp_path, tmp_path, vendor="LCSC / EasyEDA",
                           meta={"PartNumber": "XDFH-0254-2*5P"})  # fmt: skip
    assert intake._symbol_name(symbol, header) == "XDFH-0254-2x5P"
    other = intake.Bundle(tmp_path, tmp_path, vendor="Ultra Librarian",
                          meta={"PartNumber": "X"})  # fmt: skip
    assert intake._symbol_name(sexpr.parse('(symbol "A:B")').root, other) == "AxB"


def test_easyeda_lead_shapes_stop_being_rule_areas():
    """C42394092 (SOT-23-6): six lead shapes on User.4 with (keepout) and (placement) - every
    board using it got DRC 'items not allowed (keepout area of U4)'."""
    root = sexpr.parse(
        '(footprint "X" (layer "F.Cu")'
        ' (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))'
        ' (zone (layer "User.4") (keepout (tracks allowed) (copperpour not_allowed))'
        '  (placement (enabled no) (sheetname "")) (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))'
        ' (zone (layer "F.Cu") (keepout (tracks not_allowed)) (polygon (pts (xy 0 0) (xy 1 1)))))'
    ).root
    done = intake._clean_imported_footprint(root)
    lead, real = root.find_all("zone")
    assert lead.find("keepout") is None and lead.find("placement") is None
    assert lead.find("polygon") is not None  # the outline stays
    assert real.find("keepout") is not None  # a real keepout on copper is left alone
    assert any("1 lead-shape zone" in d for d in done)


def test_newest_kicad_flavour_and_the_footprint_the_symbol_names(library, env, tmp_path):
    """As Ultra Librarian ships: v5 and v6 folders, density variants, the STEP at the top."""
    sym = CSE_SYMBOL.replace('"Footprint" "SW123"', '"Footprint" "SOT_X"')
    fp = CSE_FOOTPRINT.replace('"SW123"', '"SOT_X"').replace("(model SW123.stp", "(model none.stp")
    path = tmp_path / "PART.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("KiCADv5/old.lib", "EESchema-LIBRARY Version 2.3\n#End Library\n")
        z.writestr("KiCADv6/2026-09-15_09-32-17.kicad_sym", sym)
        for name in ("SOT_X", "SOT_X-L", "SOT_X-M"):
            z.writestr(f"KiCADv6/footprints.pretty/{name}.kicad_mod", fp.replace("SOT_X", name))
        z.writestr("SOT_X.step", _step(_module()))
    found = intake.look(path, library, env)
    assert found.bundle.vendor == "Ultra Librarian" and not found.record.blocked
    assert found.footprint_name == "SOT_X"
    assert "SOT_X-L, SOT_X-M" in found.notes[0]
    assert found.step_file.name == "SOT_X.step"  # the only model: taken, placed by geometry
    assert found.placements and "as placed by" not in found.placements[0].label


def test_pins_without_pads_and_name_clashes_block(cse_zip, library, env, tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(cse_zip) as src, zipfile.ZipFile(bad, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename.endswith(".kicad_mod"):
                data = data.replace(b"(pad 2 thru_hole", b"(pad 9 thru_hole")
            dst.writestr(item, data)
    found = intake.look(bad, library, env)
    assert found.record.blocked
    assert any(c.id == "X-PINPAD" and "pins with no pad" in c.text for c in found.record.checks)
    assert not intake.plan(found).edits

    fixes.apply(intake.plan(intake.look(cse_zip, library, env)))
    commit_all(library, "part")
    other = tmp_path / "other.zip"
    with zipfile.ZipFile(cse_zip) as src, zipfile.ZipFile(other, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item).replace(b'(name "B"', b'(name "COM"'))
    clash = intake.look(other, library, env)
    assert any(c.id == "L-CLASH" and "DIFFERENT symbol" in c.text for c in clash.record.checks)
