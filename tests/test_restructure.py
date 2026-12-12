"""The guided restructure: steps in order, the legacy and register steps."""
# ruff: noqa: E501

import subprocess

from kicadsanity import catalogue, kicadenv, libops, manifest, register, restructure
from kicadsanity.scan import scan_library_path
from test_catalogue import footprint, symbol
from test_libops import _setup

HEAD = '(kicad_symbol_lib (version 20251024) (generator "x") '


def test_steps_follow_the_findings_in_order(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = tmp_path / "Lib"
    (root / "Parts.pretty").mkdir(parents=True)
    (root / "Parts.pretty" / "C.kicad_mod").write_text(footprint(name="C"), encoding="utf-8")
    (root / "Parts.kicad_sym").write_text(HEAD + symbol("CAP") + ")", encoding="utf-8")
    env = kicadenv.discover()
    steps = restructure.steps_for(scan_library_path(root, env))
    assert [s.key for s in steps] == list(restructure.ORDER)
    state = {s.key: s.done for s in steps}
    assert state["manifest"] is False and state["split"] is False and state["link"] is True
    assert restructure.next_step(steps).key == "manifest"
    (root / manifest.FILE).write_text(
        manifest.text(
            manifest.Manifest(
                role="personal", symbol_target="Parts.kicad_symdir", footprint_target="Parts.pretty"
            )
        ),
        encoding="utf-8",
    )
    steps = restructure.steps_for(scan_library_path(root, env))
    assert restructure.next_step(steps).key == "split"
    assert [i["target"] for i in restructure.next_step(steps).items] == ["Parts.kicad_sym"]


def test_legacy_symbols_are_rescued_into_the_symdir_and_the_files_removed(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "base"],
    ):
        subprocess.run(["git", "-C", str(a), *args], check=True, capture_output=True)
    target = a / "A.kicad_symdir"
    target.mkdir()
    # a legacy library with one symbol; the same one, converted, already lives in the target
    legacy = a / "old.lib"
    legacy.write_text(
        "EESchema-LIBRARY Version 2.4\n#encoding utf-8\n#\n# OLDPART\n#\nDEF OLDPART U 0 40 Y Y 1 F N\n"
        'F0 "U" 0 0 50 H V C CNN\nF1 "OLDPART" 0 0 50 H V C CNN\nF2 "" 0 0 50 H I C CNN\nF3 "" 0 0 50 H I C CNN\n'
        "DRAW\nX A 1 0 0 100 R 50 50 1 1 P\nENDDRAW\nENDDEF\n#\n#End Library\n",
        encoding="utf-8",
    )
    (a / "old.dcm").write_text("EESchema-DOCLIB  Version 2.0\n#End Doc Library\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(a), "add", "."], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(a),
            "-c",
            "user.email=t@x",
            "-c",
            "user.name=t",
            "commit",
            "-qm",
            "legacy",
        ],
        check=True,
        capture_output=True,
    )
    cat = catalogue.build(env, [a, b], [pro])
    plan = libops.plan_legacy(cat, env, a, target)
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "OLDPART: old.lib: rescued into A.kicad_symdir" in texts
    assert "old.lib: legacy file(s) removed (everything in it is in the target)" in texts
    assert sorted(p.name for p in plan.deletes) == ["old.dcm", "old.lib"]
    assert (target / "OLDPART.kicad_sym") in plan.edits


def test_registration_rows_for_unregistered_sub_libraries(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    (a / "A.kicad_symdir").mkdir()
    (a / "A.kicad_symdir" / "X.kicad_sym").write_text(HEAD + symbol("X") + ")", encoding="utf-8")
    lib = scan_library_path(a, env, detail=False)
    plan = libops.plan_register(env, a, lib)
    rows = {(f, n): u for f, n, u in plan.rows}
    # A.kicad_sym and A.pretty are registered as "A" in the fake tables; the symdir is not,
    # and it would clash with the existing "A" symbol row -> a problem, not a silent second row
    assert ("sym-lib-table", "A") not in rows
    assert any("nickname 'A' is already used" in p for p in plan.problems)
    assert isinstance(plan, register.RegistrationPlan)
