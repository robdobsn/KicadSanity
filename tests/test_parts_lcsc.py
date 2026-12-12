"""The LCSC / EasyEDA source, offline: a hand-made EasyEDA document (a 2-pad 0603-style part,
EasyEDA's units are 10 mil) goes through a fake network call, KiCad's own importer, the
clean-up of what that importer leaves behind, and the preference for a standard footprint."""
# ruff: noqa: E501  (EasyEDA shape strings are long single lines)

import json
import tomllib

import pytest

from conftest import commit_all
from kicadsanity import fixes, kicadenv, sexpr
from kicadsanity.parts import intake, lcsc

LAYERS = ["1~TopLayer~#FF0000~true~true~true~", "2~BottomLayer~#0000FF~true~false~true~",
          "3~TopSilkLayer~#FFCC00~true~false~true~", "5~TopPasteMaskLayer~#808080~true~false~true~",
          "7~TopSolderMaskLayer~#800080~true~false~true~0.3", "10~BoardOutLine~#FF00FF~true~false~true~",
          "12~Document~#FFFFFF~true~false~true~", "99~ComponentShapeLayer~#00CCCC~true~false~true~0.4",
          "100~LeadShapeLayer~#CC9999~true~false~true~", "101~ComponentMarkingLayer~#66FFCC~true~false~true~"]  # fmt: skip


def _pad(number: int, x: float) -> str:
    w, h = 3.15, 3.74  # 0.8 x 0.95 mm
    corners = f"{x - w / 2} {3000 + h / 2} {x - w / 2} {3000 - h / 2} {x + w / 2} {3000 - h / 2} {x + w / 2} {3000 + h / 2}"  # noqa: E501
    return f"PAD~RECT~{x}~3000~{w}~{h}~1~~{number}~0~{corners}~0~gge{number}~0~~Y~0~0~0.2~{x},3000"


def _part(pad_pitch_units: float = 3.248, package: str = "R0603") -> dict:
    footprint = {
        "head": {"docType": "4", "editorVersion": "6.5.43", "x": 4000, "y": 3000,
                 "c_para": {"package": package, "pre": "R?", "link": "https://example.com/r.pdf?x=1"}},
        "canvas": "CA~1000~1000~#000000~yes~#FFFFFF~10~1000~1000~line~0.03937~mm~1~45~visible~0.5~4000~3000~0~none",
        "shape": [
            "SOLIDREGION~99~~M 3996.85 3001.57 L 3996.85 2998.43 L 4003.15 2998.43 L 4003.15 3001.57 Z ~solid~gge9~~~~0",
            "TRACK~0.6~3~~3994.5 3002.6 4005.5 3002.6 4005.5 2997.4 3994.5 2997.4 3994.5 3002.6~gge8~0",
            _pad(1, 4000 - pad_pitch_units), _pad(2, 4000 + pad_pitch_units),
        ],
        "layers": LAYERS, "objects": ["All~true~false"], "BBox": {"x": 3994, "y": 2997, "width": 11, "height": 6},
        "netColors": [],
    }  # fmt: skip
    symbol = {
        "head": {"docType": "2", "editorVersion": "6.5.43", "x": 20, "y": 0,
                 "c_para": {"pre": "R?", "name": "RES-TEST", "package": package, "Supplier": "LCSC",
                            "Supplier Part": "C12345", "Manufacturer": "Acme",
                            "Manufacturer Part": "RES-TEST"}},
        "canvas": "CA~1000~1000~#FFFFFF~yes~#CCCCCC~5~1000~1000~line~5~pixel~5~20~0",
        "shape": [
            "P~show~1~2~40~0~0~rep2~0^^40~0^^M 40 -0 h-10~#000000^^0~25~3~0~2~end~~~#000000^^0~35~-1~0~2~start~~~#000000^^0~33~0^^0~M 30 -3 L 27 0 L 30 3",
            "P~show~1~1~0~0~180~rep3~0^^0~0^^M 0 -0 h10~#000000^^0~15~3~0~1~start~~~#000000^^0~5~-1~0~1~end~~~#000000^^0~7~0^^0~M 10 3 L 13 0 L 10 -3",
            "R~10~-4~~~20~8~#880000~1~0~none~rep4~0",
        ],
        "BBox": {"x": -4, "y": -4, "width": 48, "height": 8}, "colors": [],
    }  # fmt: skip
    return {"success": True, "code": 0,
            "result": {"title": "RES-TEST", "dataStr": symbol,
                       "packageDetail": {"title": package, "dataStr": json.dumps(footprint)}}}  # fmt: skip


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "PartsLib"
    lib.mkdir()
    (lib / "README.md").write_text("parts", encoding="utf-8")
    commit_all(lib)
    return lib


@pytest.fixture(scope="module")
def env():
    return kicadenv.discover()


def test_part_numbers():
    assert lcsc.is_part_number("C21189") and lcsc.is_part_number(" c5159510 ")
    assert not lcsc.is_part_number("R0603") and not lcsc.is_part_number("C:")
    with pytest.raises(lcsc.SourceError, match="not an LCSC part number"):
        lcsc.fetch("LM358")
    with pytest.raises(lcsc.SourceError, match="no CAD data"):
        lcsc.fetch("C99", get=lambda url, timeout: {"success": False})


def test_a_standard_footprint_is_preferred_to_a_bespoke_copy(library, env):
    asked = []

    def get(url, timeout):
        asked.append(url)
        return _part()

    folder = lcsc.fetch("c12345", get=get)
    assert asked == ["https://easyeda.com/api/products/C12345/components?version=6.4.19.5"]
    found = intake.look(folder, library, env)
    assert found.bundle.vendor == "LCSC / EasyEDA" and not found.record.blocked
    by_id = {c.id: c for c in found.record.checks}
    assert "Resistor_SMD:R_0603_1608Metric" in by_id["F-STANDARD"].text
    assert "type set to smd" in by_id["F-CLEAN"].text  # what the importer leaves undone

    plan = intake.plan(found)
    fixes.apply(plan)
    assert not (library / "PartsLib.pretty").exists()  # no copy of a standard footprint
    symbol = sexpr.load(library / "PartsLib.kicad_symdir" / "RES-TEST.kicad_sym").root.find("symbol")
    assert symbol.prop("Footprint") == "Resistor_SMD:R_0603_1608Metric"
    assert symbol.prop("Reference") == "R"  # not EasyEDA's "R?"
    assert symbol.prop("LCSC Part #") == "C12345" and symbol.prop("Supplier") is None
    assert symbol.prop("MPN") == "RES-TEST" and symbol.prop("Manufacturer") == "Acme"
    assert symbol.prop("Datasheet") == "https://example.com/r.pdf"
    ledger = tomllib.loads((library / "parts-provenance.toml").read_text(encoding="utf-8"))
    entry = ledger["symbol:PartsLib/RES-TEST"]
    assert entry["source"] == "LCSC / EasyEDA"
    assert entry["origin"].startswith("https://www.lcsc.com/product-detail/C12345.html")


def test_a_footprint_no_standard_one_matches_is_added_cleaned(library, env):
    # pads 2 mm apart: no 0603, so the rule's standard footprint does not match pad for pad
    folder = lcsc.fetch("C12345", get=lambda url, timeout: _part(pad_pitch_units=7.9))
    found = intake.look(folder, library, env)
    assert not found.record.blocked
    assert "F-STANDARD" not in {c.id for c in found.record.checks}
    fixes.apply(intake.plan(found))
    footprint = sexpr.load(library / "PartsLib.pretty" / "R0603.kicad_mod").root
    assert footprint.prop("Reference") == "REF**" and "smd" in footprint.find("attr").atoms()
    symbol_file = next((library / "PartsLib.kicad_symdir").glob("*.kicad_sym"))
    symbol = sexpr.load(symbol_file).root.find("symbol")
    assert symbol.prop("Footprint") == "PartsLib:R0603"
