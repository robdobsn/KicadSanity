"""Part repositories: a git repository of KiCad parts, added by URL, searched like a library,
and one symbol + its footprint + its model handed to the intake. A local repository stands in
for a vendor's (no network); configuration and cache are the test's own (conftest)."""

import json

import pytest

from conftest import commit_all
from kicadsanity import config, kicadenv
from kicadsanity.parts import intake, repos, search
from test_parts_intake import CSE_FOOTPRINT
from test_parts_model import _module, _step

SYMBOLS = """(kicad_symbol_lib
\t(version 20251024)
\t(generator "kicad_symbol_editor")
\t(symbol "BASE_MODULE"
\t\t(property "Reference" "U" (at 0 5 0))
\t\t(property "Value" "BASE_MODULE" (at 0 3 0))
\t\t(property "Footprint" "Vendor_Modules:SW123" (at 0 0 0))
\t\t(property "Datasheet" "" (at 0 0 0))
\t\t(property "Description" "A module, two pins" (at 0 0 0))
\t\t(symbol "BASE_MODULE_1_1"
\t\t\t(pin power_in line (at 0 0 0) (length 2.54) (name "VIN") (number "1"))
\t\t\t(pin output line (at 0 -2.54 0) (length 2.54) (name "OUT") (number "2"))
\t\t)
\t)
\t(symbol "MODULE-PRO"
\t\t(extends "BASE_MODULE")
\t\t(property "Reference" "U" (at 0 5 0))
\t\t(property "Value" "MODULE-PRO" (at 0 3 0))
\t\t(property "Description" "The pro variant" (at 0 0 0))
\t)
\t(symbol "UNRELATED"
\t\t(property "Reference" "U" (at 0 5 0))
\t\t(property "Value" "UNRELATED" (at 0 3 0))
\t)
)
"""


@pytest.fixture
def vendor(tmp_path):
    repo = tmp_path / "vendor-kicad-library"
    (repo / "symbols").mkdir(parents=True)
    (repo / "footprints" / "Vendor_Modules.pretty").mkdir(parents=True)
    (repo / "3d").mkdir()
    (repo / "symbols" / "Vendor_Modules.kicad_sym").write_text(SYMBOLS, encoding="utf-8")
    (repo / "footprints" / "Vendor_Modules.pretty" / "SW123.kicad_mod").write_text(
        CSE_FOOTPRINT, encoding="utf-8"
    )
    (repo / "3d" / "SW123.STP").write_bytes(_step(_module()))
    (repo / "LICENSE").write_text("MIT License\n\nCopyright (c) a vendor\n", encoding="utf-8")
    commit_all(repo)
    return repo


def test_add_search_pick_update_remove(vendor, tmp_path):
    with pytest.raises(repos.RepoError, match="starts with https://"):
        repos.add("ftp://example.com/x")
    with pytest.raises(repos.RepoError, match="starts with https://"):
        repos.add(str(vendor))  # a local path only when explicitly allowed

    added = repos.add(str(vendor), allow_local=True)
    assert added.name == "vendor-kicad-library" or added.name.endswith("vendor-kicad-library")
    assert (added.symbol_files, added.footprints) == (1, 1) and added.licence.startswith("MIT")
    assert config.load().sources == {added.name: str(vendor)}  # remembered
    with pytest.raises(repos.RepoError, match="already there"):
        repos.add(str(vendor), allow_local=True)

    # it is searched like a library, in its own tier
    hits = search.search_local("module pro", repos.files())
    assert [(h.tier, h.library, h.name) for h in hits] == [
        (search.REPOS, f"{added.name}/Vendor_Modules", "MODULE-PRO")
    ]
    assert hits[0].footprint == "Vendor_Modules:SW123"  # inherited from the symbol it extends

    # picking one symbol: it, its parent, its footprint, its model - and nothing else
    folder = repos.bundle(added.name, "Vendor_Modules", "MODULE-PRO")
    text = next(folder.glob("*.kicad_sym")).read_text(encoding="utf-8")
    assert '"MODULE-PRO"' in text and '"BASE_MODULE"' in text and "UNRELATED" not in text
    assert sorted(p.name for p in folder.iterdir() if p.suffix != ".kicad_sym") == [
        "SW123.STP", "SW123.kicad_mod", "kcs-source.json",
    ]  # fmt: skip
    marker = json.loads((folder / "kcs-source.json").read_text(encoding="utf-8"))
    assert marker["origin"].startswith(str(vendor)) and "@" in marker["origin"]
    assert marker["licence"].startswith("MIT")

    # ... which the intake takes like any download
    library = tmp_path / "PartsLib"
    library.mkdir()
    found = intake.look(folder, library, kicadenv.discover())
    assert found.bundle.vendor == f"repository {added.name}" and not found.record.blocked
    assert found.footprint_name == "SW123" and found.step_file.name == "SW123.STP"
    assert {s.arg(0) for s in found.symbols} == {"BASE_MODULE", "MODULE-PRO"}

    # the vendor publishes something new
    (vendor / "symbols" / "More.kicad_sym").write_text(SYMBOLS, encoding="utf-8")
    commit_all(vendor, "more parts")
    assert repos.update(added.name).symbol_files == 2

    repos.remove(added.name)
    assert config.load().sources == {} and not added.path.exists()
    assert repos.files() == {}


def test_a_repository_without_kicad_parts_is_not_kept(tmp_path):
    empty = tmp_path / "just-docs"
    empty.mkdir()
    (empty / "README.md").write_text("no parts here", encoding="utf-8")
    commit_all(empty)
    with pytest.raises(repos.RepoError, match="no KiCad symbols or footprints"):
        repos.add(str(empty), allow_local=True)
    assert config.load().sources == {}
