"""Waivers: findings a person judged acceptable stay visible as notes, stored with the
library (kicad-library.toml) or the project (kicadsanity.toml)."""

from pathlib import Path

from kicadsanity import checks, fixes, manifest, standards, waivers
from kicadsanity.checks import INFO, WARNING, Issue


def _issues() -> list[Issue]:
    return [
        Issue("L-SYM-02", WARNING, "Shared.kicad_symdir:+3V3", "symbol has no footprint"),
        Issue("L-SYM-02", WARNING, "Shared.kicad_symdir:TC118", "symbol has no footprint"),
        Issue("L-ORPH-01", INFO, "Shared:X", "footprint is not referenced"),
        Issue("L-ORPH-01", INFO, "Shared:Y", "footprint is not referenced"),
    ]


def test_waived_findings_become_notes_and_count_apart():
    issues = _issues()
    waived = {"L-SYM-02 Shared.kicad_symdir:+3V3": "a power symbol", "L-ORPH-01 *": "kept"}
    assert waivers.apply(issues, waived) == 3
    assert waivers.apply(issues, waived) == 0  # a second pass changes nothing
    by_target = {i.target: i for i in issues}
    waived_one = by_target["Shared.kicad_symdir:+3V3"]
    assert waived_one.severity == INFO and waived_one.evidence["was"] == WARNING
    assert waived_one.message.startswith("waived - a power symbol - ")
    assert by_target["Shared.kicad_symdir:TC118"].severity == WARNING  # not waived
    assert all(i.evidence.get("waived") == "kept" for i in issues if i.check == "L-ORPH-01")
    summary = checks.summarise(issues)["by_severity"]
    assert summary == {"warning": 1, "waived": 3}


def test_library_waiver_lives_in_the_manifest(tmp_path: Path):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / manifest.FILE).write_text(
        manifest.text(manifest.Manifest(role="base", symbol_target="L.kicad_symdir")),
        encoding="utf-8",
    )
    plan = waivers.plan(lib, "L-SYM-02", "L.kicad_symdir:+3V3", "a power symbol")
    assert [a.target for a in plan.actions] == ["L-SYM-02 L.kicad_symdir:+3V3"]
    fixes.apply(plan, undo_is_enough=True)
    text = (lib / manifest.FILE).read_text(encoding="utf-8")
    assert '[waived]\n"L-SYM-02 L.kicad_symdir:+3V3" = "a power symbol"' in text
    assert waivers.read(lib) == {"L-SYM-02 L.kicad_symdir:+3V3": "a power symbol"}
    assert manifest.read(lib).symbol_target == "L.kicad_symdir"  # the rest of it kept
    # lifting it
    fixes.apply(waivers.plan(lib, "L-SYM-02", "L.kicad_symdir:+3V3", lift=True),
                undo_is_enough=True)  # fmt: skip
    assert waivers.read(lib) == {} and "[waived]" not in (lib / manifest.FILE).read_text()


def test_project_waiver_lives_in_the_notes_file(tmp_path: Path):
    project = tmp_path / "board"
    project.mkdir()
    plan = waivers.plan(project, "P-SYM-06", "*", "imported symbols, pin types set later")
    fixes.apply(plan, undo_is_enough=True)
    notes = project / standards.PROJECT_FILE
    assert '[waived]\n"P-SYM-06 *" = "imported symbols, pin types set later"' in notes.read_text()
    assert waivers.read(project) == {"P-SYM-06 *": "imported symbols, pin types set later"}
    # the exemption writer keeps the waivers, and the waiver writer keeps the exemption
    fixes.apply(standards.plan_exemption(project, True, "made in volume"), undo_is_enough=True)
    assert standards.exemption(project) == "made in volume"
    assert waivers.read(project) == {"P-SYM-06 *": "imported symbols, pin types set later"}
    fixes.apply(waivers.plan(project, "P-SYM-06", "*", lift=True), undo_is_enough=True)
    assert waivers.read(project) == {} and standards.exemption(project) == "made in volume"
    # the last note gone -> the file goes
    fixes.apply(standards.plan_exemption(project, False), undo_is_enough=True)
    assert not notes.exists()
