"""The library manifest: proposed from what is found, read as policy, acted on."""
# ruff: noqa: E501

from kicadsanity import catalogue, catchecks, fixes, libops, manifest, sexpr
from test_libops import _setup


def test_a_manifest_is_proposed_read_and_drives_the_layout_check(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    # LibA also has a stray single-symbol file and a graphics folder
    (a / "Stray.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") (symbol "ODD" (property "Reference" "U") (symbol "ODD_1_1" (pin passive line (at 0 0 0) (length 2.54) (name "A") (number "1")))))',
        encoding="utf-8",
    )
    (a / "Logos.pretty").mkdir()
    (a / "Logos.pretty" / "Logo.kicad_mod").write_text(
        '(footprint "Logo" (layer "F.Cu") (attr board_only) (fp_poly (pts (xy 0 0) (xy 1 0) (xy 1 1)) (layer "F.SilkS")))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [a, b], [pro])
    m = manifest.propose(a, cat)
    assert (m.role, m.symbol_target, m.footprint_target) == (
        "personal",
        "A.kicad_symdir",
        "A.pretty",
    )
    assert m.homes == {
        "A.kicad_sym": "A.kicad_symdir",
        "Logos.pretty": "keep",
        "Stray.kicad_sym": "A.kicad_symdir",
    }
    (a / manifest.FILE).write_text(
        manifest.text(m).replace("\n[deprecated]\n", '\n[deprecated]\n"A:RES" = "A:CAP"\n'),
        encoding="utf-8",
    )
    m2 = manifest.read(a)
    assert m2.homes == m.homes and m2.deprecated == {"A:RES": "A:CAP"}
    assert m2.home_of("Stray.kicad_sym", "symbol") == "A.kicad_symdir"
    assert (
        m2.home_of("A.kicad_sym", "symbol") == "A.kicad_symdir"
        and m2.home_of("Logos.pretty", "footprint") == "keep"
    )

    issues = catchecks.manifest_issues(cat, env, a, m2)
    lay = {i.target: i for i in issues if i.check == "L-LAY-01"}
    assert (
        sorted(lay) == ["Stray.kicad_sym"]  # A.kicad_sym -> its own symdir is a split
        and "1 symbol(s) belong in A.kicad_symdir" in lay["Stray.kicad_sym"].message
    )
    assert lay["Stray.kicad_sym"].evidence["target_path"] == str(a / "A.kicad_symdir")
    # Seen for real (2026-09-27): once the target symdir EXISTS and holds symbols, the target
    # path must still be the folder KiCad registers - not the first symbol file inside it
    (a / "A.kicad_symdir").mkdir()
    (a / "A.kicad_symdir" / "+3V3.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") (symbol "+3V3" (property "Reference" "#PWR") (symbol "+3V3_1_1" (pin power_in line (at 0 0 0) (length 2.54) (name "+3V3") (number "1")))))',
        encoding="utf-8",
    )
    cat = catalogue.build(env, [a, b], [pro])
    issues = catchecks.manifest_issues(cat, env, a, m2)
    lay = {i.target: i for i in issues if i.check == "L-LAY-01"}
    assert lay["Stray.kicad_sym"].evidence["target_path"] == str(a / "A.kicad_symdir")
    assert not [i for i in issues if i.check == "L-DEP-01"]  # A:RES is used by no known board

    # Seen for real (2026-10-01): after the move, the .step files left in an old .pretty
    # kept the step open for ever - a model is embedded, never moved, so it is no move to make
    (a / "Old.pretty").mkdir()
    (a / "Old.pretty" / "part.step").write_bytes(b"ISO-10303-21;\n")
    m2.homes["Old.pretty"] = "A.pretty"
    cat = catalogue.build(env, [a, b], [pro])
    assert "Old.pretty" in {e.sub_library for e in cat.entities}
    lay = [i for i in catchecks.manifest_issues(cat, env, a, m2) if i.check == "L-LAY-01"]
    assert "Old.pretty" not in {i.target for i in lay}

    # consolidate: the stray symbol moves into the target, as one plan
    entities = [e for e in cat.entities if e.sub_library == "Stray.kicad_sym"]
    plan = libops.plan_consolidate(cat, env, entities, a / "A.kicad_sym")
    assert [f"{x.target}: {x.description}" for x in plan.actions][:2] == [
        "ODD: copied into A.kicad_sym",
        "ODD: removed from Stray.kicad_sym",
    ]
    fixes.apply(plan, label="consolidate")
    assert [
        s.arg(0) for s in sexpr.load(a / "A.kicad_sym").root.find_all("symbol") if s.arg(0) == "ODD"
    ]


def test_a_base_library_twin_of_a_personal_part_is_reported(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    # B (used by P for CAP) is personal; A holds the same CAP and is declared base
    (a / manifest.FILE).write_text(manifest.text(manifest.Manifest(role="base")), encoding="utf-8")
    (b / manifest.FILE).write_text(
        manifest.text(manifest.Manifest(role="personal")), encoding="utf-8"
    )
    manifests = {str(a): manifest.read(a), str(b): manifest.read(b)}
    issues = catchecks.policy_issues(cat, manifests)
    use = [i for i in issues if i.check == "L-USE-01"]
    assert len(use) == 1 and "P (C1)" in use[0].message and "A.kicad_sym" in use[0].message
    assert use[0].evidence["places"]  # the two copies, for the Resolve dialog (merge into the base)


def test_several_sub_libraries_move_as_one_plan(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    for name in ("ODD", "EVEN"):
        (a / f"{name}.kicad_sym").write_text(
            '(kicad_symbol_lib (version 20251024) (generator "x") (symbol "NAME" (property "Reference" "U") (symbol "NAME_1_1" (pin passive line (at 0 0 0) (length 2.54) (name "A") (number "1")))))'.replace(
                "NAME", name
            ),
            encoding="utf-8",
        )
    cat = catalogue.build(env, [a, b], [pro])
    groups = [
        ([e for e in cat.entities if e.sub_library == f"{name}.kicad_sym"], a / "A.kicad_sym")
        for name in ("ODD", "EVEN")
    ]
    plan = libops.plan_consolidate_many(cat, env, groups)
    told = [f"{x.target}: {x.description}" for x in plan.actions]
    assert "ODD: copied into A.kicad_sym" in told and "EVEN: copied into A.kicad_sym" in told
    fixes.apply(plan, label="consolidate 2")
    names = {s.arg(0) for s in sexpr.load(a / "A.kicad_sym").root.find_all("symbol")}
    assert {"ODD", "EVEN"} <= names
