"""Finding a 3D model for a library footprint (2026-10-19: from SK6812Side on a board to a
library page that did not say which part it was)."""

import os
import time
import zipfile

from kicadsanity import fixes, modelfind, sexpr


def _record(project_ref: str, fpid: str, mpn="", maker="", lcsc="") -> dict:
    return {"ref": project_ref, "value": "SK6812Side",
            "footprint": {"link": {"lib_id": fpid}},
            "fields": {"mpn": mpn, "manufacturer": maker, "lcsc": lcsc}}  # fmt: skip


def test_the_part_a_footprint_is_for_comes_from_its_symbols_and_boards():
    data = {"projects": [
        {"project": "photogate", "components": [
            _record("D11", "Shared:SK6812Side", "SK6812SIDE-A-S", "OPSCO", "C5378737"),
            _record("D12", "Shared:SK6812Side", "SK6812SIDE-A-S", "", ""),
            _record("R1", "Resistor_SMD:R_0603_1608Metric", "RC0603FR-0710KL")]}]}  # fmt: skip
    lib = {"symbols": [{"name": "SK6812Side", "footprint": "Shared:SK6812Side",
                        "mpn": "", "lcsc": ""}]}  # fmt: skip
    found = modelfind.identities("Shared:SK6812Side", data, lib)
    assert len(found) == 1  # the library's symbol without numbers is the same part
    one = found[0]
    assert one.label == "SK6812SIDE-A-S, OPSCO, LCSC C5378737"
    assert one.where == ["photogate D11", "photogate D12", "library symbol SK6812Side"]
    links = dict(modelfind.searches(one))
    assert links["LCSC"].endswith("/C5378737.html")
    assert links["SnapMagic"].endswith("q=SK6812SIDE-A-S")
    assert "Component Search Engine (Mouser's models)" in links


def test_what_was_just_downloaded_is_found_and_a_zip_unpacked(tmp_path):
    downloads, unpack = tmp_path / "Downloads", tmp_path / "unpacked"
    downloads.mkdir()
    old = downloads / "old.step"
    old.write_text("ISO-10303-21;", encoding="utf-8")
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    since = time.time()
    path, why = modelfind.newest_download(since, downloads, unpack)
    assert path is None and "nothing new" in why
    with zipfile.ZipFile(downloads / "SK6812SIDE-A-S.zip", "w") as z:
        z.writestr("KiCad/readme.txt", "x")
        z.writestr("3D/SK6812SIDE-A-S.stp", "ISO-10303-21; a model")
    path, why = modelfind.newest_download(since, downloads, unpack)
    assert path == unpack / "SK6812SIDE-A-S.stp" and "SK6812SIDE-A-S.zip" in why
    assert path.read_text(encoding="utf-8") == "ISO-10303-21; a model"


def test_kicads_own_model_is_found_by_the_footprints_name(tmp_path):
    models = tmp_path / "3dmodels" / "LED_SMD.3dshapes"
    models.mkdir(parents=True)
    (models / "LED_0603_1608Metric.step").write_text("x", encoding="utf-8")
    found = modelfind.kicad_models("LED_0603_1608Metric", tmp_path / "3dmodels")
    assert [p.name for p in found] == ["LED_0603_1608Metric.step"]
    assert modelfind.kicad_models("SK6812Side", tmp_path / "3dmodels") == []


def test_the_parts_numbers_go_onto_the_library_symbol_once(tmp_path):
    symdir = tmp_path / "Shared.kicad_symdir"
    symdir.mkdir()
    file = symdir / "SK6812Side.kicad_sym"
    file.write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x")\n\t(symbol "SK6812Side"\n'
        '\t\t(property "Reference" "D" (at 0 0 0))\n'
        '\t\t(property "Value" "SK6812Side" (at 0 0 0))\n'
        '\t\t(property "Datasheet" "" (at 0 0 0))\n'
        '\t\t(property "Footprint" "Shared:SK6812Side" (at 0 0 0))))\n', encoding="utf-8")  # fmt: skip  # noqa: E501
    lib = {"path": str(tmp_path), "symbols": [{"name": "SK6812Side", "file": str(symdir),
                                              "footprint": "Shared:SK6812Side"}]}  # fmt: skip
    who = modelfind.Identity("SK6812SIDE-A-S", "OPSCO", "C5378737")
    plan = modelfind.plan_symbol_numbers(lib, "Shared:SK6812Side", who)
    assert [a.target for a in plan.actions] == ["SK6812Side"]
    fixes.apply(plan, undo_is_enough=True)
    node = sexpr.load(file).root.find("symbol")
    assert node.prop("Manufacturer Part") == "SK6812SIDE-A-S"
    assert node.prop("LCSC Part #") == "C5378737"
    assert node.prop("Manufacturer") == "OPSCO"
    assert modelfind.plan_symbol_numbers(lib, "Shared:SK6812Side", who).empty  # said once
