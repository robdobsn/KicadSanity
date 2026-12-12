"""Library tidy steps on a small synthetic library (KiCad's own tools do the conversions)."""

import pytest

from conftest import commit_all
from kicadsanity import fixes, kicadenv, sexpr, tidy

LEGACY_FOOTPRINT = """(module OLD_PART (layer F.Cu) (tedit 5B337E99)
  (descr "an old KiCad 5 footprint")
  (fp_text reference REF** (at 0 -2) (layer F.SilkS)
    (effects (font (size 1 1) (thickness 0.15)))
  )
  (fp_text value OLD_PART (at 0 2) (layer F.Fab)
    (effects (font (size 1 1) (thickness 0.15)))
  )
  (pad 1 smd rect (at -1 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask))
  (pad 2 smd rect (at 1 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask))
)
"""

LEGACY_LIB = """EESchema-LIBRARY Version 2.4
#encoding utf-8
#
# RESCUE_ME
#
DEF RESCUE_ME U 0 40 Y Y 1 F N
F0 "U" 0 150 50 H V C CNN
F1 "RESCUE_ME" 0 -150 50 H V C CNN
F2 "" 0 0 50 H I C CNN
F3 "" 0 0 50 H I C CNN
DRAW
S -200 100 200 -100 0 1 0 f
X IN 1 -300 0 100 R 50 50 1 1 I
X OUT 2 300 0 100 L 50 50 1 1 O
ENDDRAW
ENDDEF
#
#End Library
"""


def _symbol(name: str, pins: str = "") -> str:
    return (
        f'\t(symbol "{name}"\n\t\t(property "Reference" "U")\n\t\t(property "Value" "{name}")\n'
        f'\t\t(symbol "{name}_0_1"\n{pins}\t\t)\n\t)\n'
    )


PIN = '\t\t\t(pin input line (at 0 0 0) (length 2.54) (name "A") (number "1"))\n'


@pytest.fixture
def library(tmp_path):
    lib = tmp_path / "PartsLib"
    (lib / "Old.pretty").mkdir(parents=True)
    (lib / "Old.pretty" / "OLD_PART.kicad_mod").write_text(LEGACY_FOOTPRINT, encoding="utf-8")
    (lib / "PartsLib.kicad_sym").write_text(
        "(kicad_symbol_lib\n\t(version 20251024)\n\t(generator \"kicad_symbol_editor\")\n"
        + _symbol("MAIN_PART", PIN) + _symbol("SHARED", PIN) + ")\n",
        encoding="utf-8",
    )  # fmt: skip
    (lib / "Legacy.lib").write_text(LEGACY_LIB, encoding="utf-8")
    (lib / "Legacy.dcm").write_text("EESchema-DOCLIB  Version 2.0\n#End Doc Library\n")
    (lib / "SHARED.kicad_sym").write_text(  # duplicates a symbol the main library already has
        "(kicad_symbol_lib\n\t(version 20211014)\n" + _symbol("SHARED", PIN) + ")\n",
        encoding="utf-8",
    )
    (lib / "EXTRA.kicad_sym").write_text(  # holds a symbol found nowhere else
        "(kicad_symbol_lib\n\t(version 20211014)\n" + _symbol("EXTRA", PIN) + ")\n",
        encoding="utf-8",
    )
    commit_all(lib)
    return lib


@pytest.fixture
def env():
    return kicadenv.discover()


def test_upgrade_footprints_keeps_every_pad(library, env):
    plan = tidy.plan_upgrade_footprints(library, env)
    target = library / "Old.pretty" / "OLD_PART.kicad_mod"
    assert list(plan.edits) == [target] and not plan.deletes
    assert target.read_text(encoding="utf-8") == LEGACY_FOOTPRINT  # planning wrote nothing
    fixes.apply(plan)
    root = sexpr.load(target).root
    assert root.head == "footprint" and int(root.get("version")) >= 20240000
    assert sorted(p.arg(0) for p in root.find_all("pad")) == ["1", "2"]
    assert tidy.plan_upgrade_footprints(library, env).empty  # nothing left to upgrade


def test_deletion_needs_a_file_git_can_give_back(library, env):
    """A plan that deletes files is all or nothing, and an untracked file is never deleted:
    only a file git can give back may go (the legacy and merge steps relied on this; the
    restructure's steps still do)."""
    (library / "Untracked.lib").write_text(LEGACY_LIB.replace("RESCUE_ME", "UNTRACKED"))
    plan = fixes.FixPlan(project=library.name)
    plan.deletes += [library / "Untracked.lib", library / "Legacy.lib"]
    with pytest.raises(fixes.GateError, match="not tracked by git"):
        fixes.apply(plan)
    assert (library / "Untracked.lib").exists() and (
        library / "Legacy.lib"
    ).exists()  # all or nothing
