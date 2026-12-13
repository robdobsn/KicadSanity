"""The import wizard: every fix + promotion as one plan, on a pristine EasyEDA import."""

import pytest

from conftest import commit_all
from kicadsanity import fixes, kicadcli, kicadenv, state, wizard
from kicadsanity.scan import scan_project

FAKE_STEP = b"ISO-10303-21;\n" + bytes(range(256)) * 50


def fake_fetch(model_id: str) -> bytes:
    return FAKE_STEP + model_id.encode()


def test_one_plan_takes_a_fresh_import_all_the_way(imported_boards, sandbox):
    env, library = sandbox
    project = imported_boards["main"]
    commit_all(project, "as imported")
    before_files = {f.name: f.read_bytes() for f in project.iterdir() if f.is_file()}

    result = wizard.plan_import(project, env, library, fetch=fake_fetch)
    plan = result.plan
    # planning wrote nothing, anywhere
    assert {f.name: f.read_bytes() for f in project.iterdir() if f.is_file()} == before_files
    assert not (library / "PartsLib.pretty").exists()

    counts = plan.counts()
    # 15 swaps = 11 parts + the 4 loose drilled pads, which become stock mounting holes - and
    # then get schematic symbols, so nothing is left that is "not in schematic"
    assert counts["F-SWAP"] == 15 and counts["F-LINK"] == 17 and counts["F-HOLESYM"] == 4
    assert "F-BOARDONLY" not in counts
    assert counts["F-PROMOTE"] >= 15  # the footprints that stayed + every symbol
    project_files = sorted(p.suffix for p in plan.edits
                           if p.parent == project and p.name != ".gitignore")  # fmt: skip
    assert project_files == [".kicad_pcb", ".kicad_sch"]  # one before/after per real file
    assert project / ".gitignore" in plan.edits  # KiCad's working files kept out of git
    assert all(before_files[p.name].decode() == plan.edits[p][0] for p in plan.edits
               if p.parent == project and p.name != ".gitignore")  # fmt: skip
    assert any(p.parent == library / "PartsLib.kicad_symdir" for p in plan.edits)
    assert result.registration.rows and not result.problems()

    # KiCad's configuration is never edited without an explicit yes - and then nothing is written
    with pytest.raises(fixes.GateError, match="not confirmed"):
        wizard.apply_import(result, registration_confirmed=False)
    assert {f.name: f.read_bytes() for f in project.iterdir() if f.is_file()} == before_files
    assert "PartsLib" not in (env.config_dir / "sym-lib-table").read_text(encoding="utf-8")

    written, backups = wizard.apply_import(result, registration_confirmed=True)
    assert len(backups) == 3 and len(written) == len(plan.edits)

    env = kicadenv.discover()
    after = scan_project(project, env)
    assert after["sources"]["symbols"] == {"library": 17, "stock": 4}  # 4 = mounting holes
    assert "P-LINK-09" not in after["summary"]["by_check"]
    assert after["sources"]["footprints"] == {"stock": 15, "library": 6}
    assert "P-LINK-04" not in after["summary"]["by_check"]  # the mounting holes are board-only
    assert after["summary"]["by_severity"].get("error", 0) == 0
    erc = kicadcli.run_erc(env, next(project.glob("*.kicad_sch")))
    assert not {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"} & set(
        erc.by_type
    )
    parity = kicadcli.run_drc(env, next(project.glob("*.kicad_pcb"))).parity_by_type
    assert not {"footprint_symbol_mismatch", "extra_footprint", "missing_footprint"} & set(parity)

    # refusals are remembered, so the next plan does not run KiCad again for them
    remembered = state.refused_swaps(next(project.glob("*.kicad_pro")))
    assert {k.split("|")[0] for k in remembered} == {"Q1", "R5", "U2", "U3", "U4"}
    commit_all(project, "imported")
    commit_all(library, "parts")
    again = wizard.plan_import(project, env, library, fetch=fake_fetch)
    # ... unless the board's layout has changed since (it has: parts were swapped), when what
    # KiCad's design-rule check said then may no longer be true - those are tried again
    # (pads that do not line up never will: those are not tried again whatever has changed)
    believed = [a for a in again.plan.skipped if "was tried before" in a.description]
    assert all("does not fit this part" in a.description for a in believed)
    retried = {k.split("|")[0] for k in again.plan.new_refusals}
    assert {a.target for a in believed} | retried == {"Q1", "R5", "U2", "U3", "U4"}
    assert retried  # KiCad's design-rule check was asked again, about the board as it is now
    # a third plan, the board unchanged: now none of them is tried again
    third = wizard.plan_import(project, env, library, fetch=fake_fetch)
    assert sum("was tried before" in a.description for a in third.plan.skipped) == 5
    # At most one thing is left for this second pass. Seen on a real import: parts that are the
    # same part, the library's copy exported from one of them, and KiCad finding a sibling
    # "does not match copy in library" (no pad differs). Only now is the library there to take
    # a fresh copy from. (This board's copies match: nothing is left.)
    assert set(again.plan.counts()) <= {"F-REFRESH"}
    assert all("fresh copy" in a.description for a in again.plan.actions)
    if again.plan.actions:
        wizard.apply_import(again, registration_confirmed=False)
        commit_all(project, "second pass")
    pcb = next(project.glob("*.kicad_pcb"))
    second = kicadcli.run_drc(env, pcb)
    assert not second.lib_mismatch
    parity_before = second.parity_by_type
    assert wizard.plan_import(project, env, library, fetch=fake_fetch).empty  # now it is clean

    # -- F-REFRESH: a footprint that no longer matches its library's copy -----------------
    from kicadsanity import sexpr

    doc = sexpr.load(pcb)
    ours = [f for f in doc.root.find_all("footprint")
            if (f.arg(0) or "").startswith("PartsLib:") and (f.get("layer") or "") == "F.Cu"
            and len(f.find_all("pad")) >= 2]  # fmt: skip
    rounded, altered = ours[0], next(f for f in ours if f.arg(0) != ours[0].arg(0))
    at = rounded.find("pad").find("at")
    at.set_arg(0, f"{float(at.arg(0)) + 0.0002:.4f}")  # what placing a rotated part costs
    size = altered.find("pad").find("size")
    size.set_arg(0, f"{float(size.arg(0)) + 0.3:.4f}")  # somebody changed a pad
    sexpr.save(doc, pcb)
    commit_all(project, "edited")
    refs = {f.prop("Reference") for f in (rounded, altered)}
    fields_before = {f.ref: f.fields for f in scan_board(project) if f.ref in refs}

    flagged = {i["target"]: i for i in scan_project(project, env, rules=True)["issues"]
               if i["check"] == "P-FP-12"}  # fmt: skip
    assert "decision" not in flagged[rounded.prop("Reference")]["evidence"]
    assert "width" in flagged[altered.prop("Reference")]["message"]  # says WHAT differs
    assert flagged[altered.prop("Reference")]["evidence"]["decision"]  # a person's call

    refresh = fixes.plan_project(project, env, ["F-REFRESH"])
    assert [a.target for a in refresh.actions] == [rounded.prop("Reference")]  # rounding: done
    assert [a.target for a in refresh.skipped] == [altered.prop("Reference")]  # the rest: asked
    assert "your call" in refresh.skipped[0].description

    fixes.apply(refresh)
    commit_all(project, "refreshed")

    # ... and when the person says "use the library's version", that one is refreshed too
    chosen = fixes.plan_project(
        project, env, ["F-SWAP"],
        swap_targets={altered.prop("Reference"): altered.arg(0)},
    )  # fmt: skip
    assert [(a.fixer, a.target) for a in chosen.actions] == [
        ("F-REFRESH", altered.prop("Reference"))
    ]
    fixes.apply(chosen)
    drc = kicadcli.run_drc(env, pcb)
    assert "lib_footprint_mismatch" not in drc.by_type
    # board and schematic agree exactly as much as before: nets and fields came across
    assert drc.parity_by_type == parity_before
    assert {f.ref: f.fields for f in scan_board(project) if f.ref in refs} == fields_before


def scan_board(project):
    from kicadsanity.project import read_project

    return read_project(project).board.footprints


def test_without_a_home_library_only_the_fixes_are_planned(imported_boards, sandbox):
    env, _ = sandbox
    project = imported_boards["main"]
    commit_all(project, "as imported")
    result = wizard.plan_import(project, env, None, fixers=["F-LINK"], fetch=fake_fetch)
    assert result.plan.counts() == {"F-LINK": 17}
    assert result.registration is None and "no home library" in result.notes[0]


def test_registration_is_asked_only_when_parts_move(sandbox):
    """Fixes alone link nothing to the library, so KiCad's list is left alone - no question."""
    from kicadsanity import promote, register

    env, library = sandbox
    registration = register.plan_registration(env, promote.default_destination(library))
    assert registration.edits
    fixes_only = fixes.FixPlan(project="p", actions=[fixes.Action("F-PWR-FLAG", "VCC", "x")])
    wizard.apply_import(wizard.ImportPlan(fixes_only, registration=registration), False)
    assert "PartsLib" not in (env.config_dir / "sym-lib-table").read_text(encoding="utf-8")
    moving = fixes.FixPlan(project="p", actions=[fixes.Action("F-PROMOTE", "X", "x")])
    with pytest.raises(fixes.GateError, match="not confirmed"):
        wizard.apply_import(wizard.ImportPlan(moving, registration=registration), False)


def test_model_files_and_library_edits_from_the_fixes_reach_the_plan(tmp_path, monkeypatch):
    """liquid-sensor 2026-11-15: F-MODEL-FETCH's downloaded models were dropped when the
    fixes and the promotion were merged (footprints linked to files never written), and a fix
    that edits a library footprint stopped the planning."""
    from types import SimpleNamespace

    from kicadsanity import promote

    board_dir, library = tmp_path / "board", tmp_path / "library"
    board_dir.mkdir()
    library.mkdir()
    (board_dir / "b.kicad_pro").write_text("{}", encoding="utf-8")
    model = library / "Lib.3dshapes" / "R0603.step"
    library_fp = library / "Lib.pretty" / "R0603.kicad_mod"
    planned = fixes.FixPlan(
        project="b",
        actions=[fixes.Action("F-MODEL-FETCH", "R1", "downloaded")],
        edits={library_fp: ("(footprint)", "(footprint (model x))")},
        files={model: b"step"},
    )
    project = SimpleNamespace(dir=board_dir, pro=board_dir / "b.kicad_pro", board=None,
                              needs_upgrade=False, name="b")  # fmt: skip
    monkeypatch.setattr(wizard, "read_project", lambda p: project)
    monkeypatch.setattr(wizard.cascade, "plan", lambda *a, **k: planned)
    monkeypatch.setattr(wizard.state, "refused_swaps", lambda *a: None)
    monkeypatch.setattr(wizard.state, "remember_refused_swaps", lambda *a: None)
    monkeypatch.setattr(promote, "plan_promotion", lambda *a: fixes.FixPlan(project="b"))
    monkeypatch.setattr(promote, "default_destination",
                        lambda root, env: promote.Destination(root, "Lib"))  # fmt: skip
    result = wizard.plan_import(project.pro, None, library)
    assert result.plan.files == {model: b"step"}
    assert library_fp in result.plan.edits
