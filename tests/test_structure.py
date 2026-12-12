"""Structural checks: is a library in the canonical form?"""
# ruff: noqa: E501

from kicadsanity import kicadenv, library, manifest, structure
from kicadsanity.kicadenv import LibRow, LibTables
from kicadsanity.scan import scan_library_path
from test_catalogue import footprint, symbol

HEAD = '(kicad_symbol_lib (version 20251024) (generator "x") '


def _lib(tmp_path):
    root = tmp_path / "Lib"
    (root / "Parts.pretty").mkdir(parents=True)
    (root / "Parts.pretty" / "C.kicad_mod").write_text(footprint(name="C"), encoding="utf-8")
    (root / "Parts.kicad_sym").write_text(HEAD + symbol("CAP") + ")", encoding="utf-8")
    (root / "3D").mkdir()
    (root / "3D" / "x.step").write_bytes(b"ISO-10303-21;")
    (root / "Old" / "Old.pretty").mkdir(parents=True)
    (root / "Old" / "Old.pretty" / "R.kicad_mod").write_text(footprint(name="R"), encoding="utf-8")
    (root / "legacy.lib").write_text("EESchema-LIBRARY Version 2.4\n", encoding="utf-8")
    return root


def test_a_packed_library_gets_every_structural_finding_and_the_verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = _lib(tmp_path)
    env = kicadenv.discover()
    issues = structure.check_structure(library.scan_library(root, env))
    by: dict[str, list[str]] = {}
    for i in issues:
        by.setdefault(i.check, []).append(i.target)
    assert by["L-STR-01"] == ["Lib"]  # no manifest
    assert by["L-STR-02"] == ["Parts.kicad_sym"]  # one file, not a symdir
    assert by["L-STR-03"] == ["Old/Old.pretty"]  # nested
    assert by["L-STR-08"] == ["3D"]  # loose models nothing references: not blocking
    assert by["L-STR-05"] == ["Lib"]  # legacy
    assert set(by["L-STR-06"]) == {"Parts.kicad_sym", "Parts.pretty", "Old/Old.pretty"}
    assert structure.verdict(issues) == "needs restructure"
    block = scan_library_path(root, env)
    assert block["structure"] == {"verdict": "needs restructure", "count": len(issues)}
    assert "restructure it first" in structure.write_blockers(block)[0]

    # the manifest's exceptions are honoured: keep / later excuse a sub-library
    m = manifest.Manifest(
        role="personal",
        symbol_target="Parts.kicad_symdir",
        footprint_target="Parts.pretty",
        homes={"Old/Old.pretty": "later", "3D": "later"},
    )
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    issues = structure.check_structure(library.scan_library(root, env))
    checks = {i.check for i in issues}
    assert not {"L-STR-01", "L-STR-03", "L-STR-04", "L-STR-08"} & checks


def test_a_kicad_symdir_is_recognised_and_is_canonical_once_registered(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = tmp_path / "Good"
    (root / "Parts.kicad_symdir").mkdir(parents=True)
    (root / "Parts.kicad_symdir" / "CAP.kicad_sym").write_text(
        HEAD + symbol("CAP") + ")", encoding="utf-8"
    )
    (root / "Parts.pretty").mkdir()
    (root / "Parts.pretty" / "C.kicad_mod").write_text(footprint(name="C"), encoding="utf-8")
    m = manifest.Manifest(
        role="personal", symbol_target="Parts.kicad_symdir", footprint_target="Parts.pretty"
    )
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    env = kicadenv.discover()
    lib = library.scan_library(root, env)
    assert [(s.path.name, s.folder_style, len(s.symbols)) for s in lib.symbol_libs] == [
        ("Parts.kicad_symdir", True, 1)
    ]
    # no path variable named for the library: its footprints could not link their 3D models
    assert {i.check for i in structure.check_structure(lib)} == {"L-STR-06", "L-STR-10"}
    m.variable = "GOOD_LIB"
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    assert {i.check for i in structure.check_structure(lib)} == {"L-STR-06"}  # unregistered only

    real = env.global_tables()
    sym = LibRow(
        "Parts",
        "KiCad",
        str(root / "Parts.kicad_symdir"),
        root / "Parts.kicad_symdir",
        tmp_path / "t",
        "global",
    )
    fp = LibRow(
        "Parts",
        "KiCad",
        str(root / "Parts.pretty"),
        root / "Parts.pretty",
        tmp_path / "t",
        "global",
    )
    rows = LibTables(real.symbols | {"Parts": sym}, real.footprints | {"Parts": fp})
    monkeypatch.setattr(env, "global_tables", lambda: rows)
    issues = structure.check_structure(library.scan_library(root, env))
    assert issues == [] and structure.verdict(issues) == "canonical"
    assert structure.write_blockers({"structure": {"verdict": "canonical"}}) == []
