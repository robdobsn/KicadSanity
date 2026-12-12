"""The restructure dialogs, driven like a person would: press, see it working, see the result."""

import asyncio
import copy
from pathlib import Path

from nicegui import ui
from nicegui.testing import User

from kicadsanity import fixes, libops, ui_manifest
from kicadsanity import ui as sanity_ui
from test_ui import SAMPLE


async def test_split_dialog_shows_it_is_working_then_the_result_and_no_spinner(
    user: User, monkeypatch
) -> None:
    """Seen for real: the result appeared ABOVE a spinner that kept spinning, under the old
    heading. The spinner must go when the result comes, and the heading must say what it is."""
    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    lib["issues"] = [
        {
            "check": "L-STR-02",
            "severity": "warning",
            "target": "Parts.kicad_sym",
            "message": "one file",
            "fixers": ["F-SPLIT"],
            "evidence": {"path": "/libs/PartsLib/Parts.kicad_sym"},
        }
    ]
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("lib:" + lib["path"])
    started = asyncio.Event()

    def fake_build():
        started.set()
        return None

    def fake_split(cat, env, source, root):
        plan = fixes.FixPlan(project="x")
        plan.skipped.append(libops.Action("F-SPLIT", "Parts.kicad_sym", "already split"))
        return plan, None

    monkeypatch.setattr(ui_manifest, "_build", fake_build)
    monkeypatch.setattr(libops, "plan_split", fake_split)
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    await user.open("/")
    # the library's Issues tab: click the 'one file' finding -> the split dialog
    user.find(marker="issues").trigger("rowClick", [None, {"target": "Parts.kicad_sym"}, 0])
    await user.should_see("One symbol per file")
    # evaluation starts by itself (2026-09-27: an extra "work out" button was woolly)
    await started.wait()
    await asyncio.sleep(1.0)
    await user.should_see("Cannot be made yet")
    await user.should_see("Parts.kicad_sym: already split")
    await user.should_see("Check again")
    await user.should_not_see("Working out exactly what would change")
    await user.should_not_see(marker="make")
    # 2026-09-29: the dialog vanished and nothing said it had ever run. The job is the
    # server's, not the dialog's: the library page says what came of it, and can open it again
    job = state.jobs.get("lib:missing") or next(iter(state.jobs.items.values()))
    assert job.stage == "cannot" and job.scope == lib["path"]
    await asyncio.sleep(1.2)  # the page's own tick
    await user.should_see("cannot be made yet (checked at")
    user.find(marker="jobs")


async def test_an_old_format_project_offers_the_upgrade_and_evaluates_it(
    user: User, monkeypatch
) -> None:
    """2026-09-28: 'it says I can run kicad-cli upgrade but it would be good to have the
    option to do this from the UI'."""
    from kicadsanity import upgrade

    data = copy.deepcopy(SAMPLE)
    old = data["projects"][1]  # OldBoard: needs_upgrade
    assert old["needs_upgrade"]
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("pro:" + old["path"])
    asked: list[str] = []

    def fake_plan(pro, env):
        asked.append(str(pro))
        plan = fixes.FixPlan(project="OldBoard")
        plan.edits[pro.with_suffix(".kicad_pcb")] = ("(kicad_pcb (version 20221018))", "(kicad_pcb (version 20260206))")  # noqa: E501
        plan.actions.append(fixes.Action("F-UPGRADE", "OldBoard.kicad_pcb", "rewritten in the current KiCad pcb format"))  # noqa: E501
        plan.skipped.append(fixes.Action("F-UPGRADE", "OldBoard.kicad_sch", "already in the current format"))  # noqa: E501
        return plan

    monkeypatch.setattr(upgrade, "plan_upgrade", fake_plan)
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    monkeypatch.setattr(fixes, "gate_problems", lambda paths: [])
    await user.open("/")
    await user.should_see("pre-KiCad-10 file format")
    user.find(marker="upgrade").click()
    await asyncio.sleep(1.0)
    await user.should_see("Can be made")
    await user.should_see("OldBoard.kicad_pcb: rewritten in the current KiCad pcb format")
    await user.should_see("Left as they are (1)")
    await user.should_see("OldBoard.kicad_sch: already in the current format")
    assert [Path(a) for a in asked] == [Path(old["path"])]
    user.find(marker="make")  # the Make it button is offered


async def test_every_entry_of_a_step_in_one_go_then_done_and_scanned_again(
    user: User, monkeypatch
) -> None:
    """2026-09-29: more than 20 entries, each its own 30-second wait, Make it, vanishing
    Done screen and a manual Rescan - 'asking the user to do all this is pointless'."""
    from kicadsanity import restructure

    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    target = {"target": "Parts.kicad_symdir", "target_path": "/libs/PartsLib/Parts.kicad_symdir"}
    lib["issues"] = [
        {"check": "L-LAY-01", "severity": "info", "target": "A.kicad_sym",
         "message": "belongs in Parts.kicad_symdir", "fixers": [], "evidence": dict(target)},
        {"check": "L-LAY-01", "severity": "info", "target": "B.kicad_sym",
         "message": "belongs in Parts.kicad_symdir", "fixers": [], "evidence": dict(target)},
        {"check": "L-STR-03", "severity": "warning", "target": "Nested/C.pretty",
         "message": "nested inside a sub-folder", "fixers": ["F-CONSOLIDATE"], "evidence": {}},
    ]  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("lib:" + lib["path"])

    def steps(block):
        step = restructure.Step("consolidate", restructure.TITLES["consolidate"],
                                restructure.WHY["consolidate"], items=block["issues"])  # fmt: skip
        return [step, restructure.Step("report", "report", "", done=False)]

    class Cat:
        entities: list = []

    asked: list = []
    applied: list = []
    rescans: list = []

    def fake_many(cat, env, groups, choices=None):
        asked.append([str(d) for _, d in groups])
        plan = fixes.FixPlan(project="libraries")
        plan.edits[Path("/libs/PartsLib/Parts.kicad_symdir/X.kicad_sym")] = ("", "(kicad_symbol_lib)")  # noqa: E501
        plan.actions.append(fixes.Action("F-MOVE", "X", "copied into Parts.kicad_symdir"))
        plan.actions.append(fixes.Action("F-MOVE", "Y", "copied into Parts.kicad_symdir"))
        return plan

    def fake_apply(plan, force=False, label=""):
        applied.append(label)
        return [Path("/libs/PartsLib/Parts.kicad_symdir/X.kicad_sym")]

    async def fake_rescan(self, rules=None):
        rescans.append(True)

    monkeypatch.setattr(restructure, "steps_for", steps)
    monkeypatch.setattr(ui_manifest, "_build", lambda: Cat())
    monkeypatch.setattr(libops, "plan_consolidate_many", fake_many)
    monkeypatch.setattr(fixes, "gate_problems", lambda paths: [])
    monkeypatch.setattr(fixes, "apply", fake_apply)
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", fake_rescan)
    await user.open("/")
    user.find("Do this step").click()
    await user.should_see("Do all 3 in one go")
    await user.should_see("Or one at a time")
    user.find(marker="do-all").click()
    await asyncio.sleep(1.0)
    await user.should_see("Can be made")
    await user.should_see("Make all of it (2 sub-libraries)")  # A and B; C has no target
    await user.should_see("Nested/C.pretty: the manifest names no target for it")
    assert asked == [["\\libs\\PartsLib\\Parts.kicad_symdir"] * 2] or len(asked[0]) == 2
    assert applied == []  # nothing written until Make it
    user.find(marker="make").click()
    await asyncio.sleep(2.5)  # made, shown, and the page's tick asks for the scan
    await user.should_see("Done at")
    await user.should_see("Undo this")
    assert applied == ["consolidate 3 sub-libraries of PartsLib"]
    assert rescans == [True]  # by itself: no 'out of date, press Rescan'
    job = next(iter(state.jobs.items.values()))
    assert job.stage == "done" and job.written
    await user.should_see("Move all 3 sub-libraries into their targets: done at")


async def test_a_project_is_renamed_from_its_page_and_the_tab_follows(
    user: User, monkeypatch
) -> None:
    """2026-10-01: an EasyEDA download arrives as 'BackupProjects_someone_personal_0_…' -
    rename it, folder and all, from the dashboard."""
    from kicadsanity import rename_project

    data = copy.deepcopy(SAMPLE)
    p = data["projects"][0]
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("pro:" + p["path"])
    new_pro = Path("/boards/power-test/power-test.kicad_pro")
    asked, made, scans = [], [], []

    def fake_plan(pro, name, parent, rename_folder):
        asked.append((name, rename_folder))
        plan = rename_project.RenamePlan(Path(pro), new_pro)
        if name != "power-test":
            plan.problems.append("that is its name and place already - nothing would change")
        plan.changes.append("symbols' project name in the schematic: 156")
        return plan

    async def fake_rescan(self, rules=None):
        scans.append(1)

    monkeypatch.setattr(rename_project, "plan_rename", fake_plan)
    monkeypatch.setattr(rename_project, "apply_rename", lambda plan: made.append(plan) or new_pro)
    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", fake_rescan)
    await user.open("/")
    user.find(marker="rename").click()
    user.find(marker="new-name").clear().type("power-test")
    await asyncio.sleep(0.5)
    await user.should_see("symbols' project name in the schematic: 156")
    user.find(marker="rename-it").click()
    await asyncio.sleep(0.5)
    assert asked[-1] == ("power-test", True) and len(made) == 1 and scans
    assert state.open_tabs == ["pro:" + str(new_pro)]


async def test_the_link_step_is_shown_before_it_is_made(user: User, monkeypatch) -> None:
    """2026-10-01: 'Do this step' on the 3D model step 'just blips the UI'. It ran off a
    timer inside the page, and the page redraw it started deleted the timer - so it was
    cancelled, wrote nothing and said nothing. Now it is a job like the other steps. (Since
    2026-10-27 the step makes models library files instead of embedding them.)"""
    from kicadsanity import restructure

    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    lib["issues"] = [{"check": "L-STR-04", "severity": "warning", "target": "Parts.pretty",
                      "message": "1 footprint(s) reference a 3D model file", "fixers": [],
                      "evidence": {"footprints": ["R_0603"]}}]  # fmt: skip
    lib["footprints"] = [dict(lib["footprints"][0], name="R_0603", model_state="external",
                              file="/libs/PartsLib/Parts.pretty/R_0603.kicad_mod")]  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("lib:" + lib["path"])
    asked, applied = [], []

    def steps(block):
        step = restructure.Step("link", restructure.TITLES["link"], restructure.WHY["link"],
                                items=block["issues"])  # fmt: skip
        return [step, restructure.Step("report", "report", "", done=False)]

    def fake_link(files, root, env):
        asked.append([f.name for f in files])
        plan = fixes.FixPlan(project="PartsLib")
        plan.edits[Path(files[0])] = ("(footprint)", "(footprint (model \"x\"))")
        plan.actions.append(fixes.Action("F-MODEL-LINK", "R_0603",
                                         "linked ${PARTS_LIB}/Parts.3dshapes/R_0603.step "
                                         "(12 KB)"))  # fmt: skip
        return plan

    async def no_rescan(self, rules=None):
        pass

    monkeypatch.setattr(restructure, "steps_for", steps)
    monkeypatch.setattr(fixes, "plan_library_link", fake_link)
    monkeypatch.setattr(fixes, "gate_problems", lambda paths: [])
    monkeypatch.setattr(fixes, "apply", lambda plan, force=False, label="": applied.append(label)
                        or list(plan.edits))  # fmt: skip
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", no_rescan)
    await user.open("/")
    user.find("Do this step").click()
    await asyncio.sleep(1.0)
    await user.should_see("Can be made")
    await user.should_see("R_0603: linked ${PARTS_LIB}/Parts.3dshapes/R_0603.step (12 KB)")
    assert asked == [["R_0603.kicad_mod"]] and applied == []  # shown first, nothing written
    user.find(marker="make").click()
    await asyncio.sleep(1.5)
    await user.should_see("Done at")
    assert applied == ["linked 3D models in PartsLib"]


async def test_parts_of_the_same_name_are_settled_in_the_step_dialog(
    user: User, monkeypatch
) -> None:
    """2026-10-01: 'a DIFFERENT BD49K32G-TL is already in Shared.kicad_symdir - yours to
    settle' - with no way to settle it. Now the step shows what differs and what is advised,
    and a changed choice is worked out again before anything is written."""
    from kicadsanity import manifest, restructure, settle

    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    lib["issues"] = [{"check": "L-STR-07", "severity": "warning", "target": "Old.lib",
                      "message": "a legacy library", "fixers": [], "evidence": {}}]  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("lib:" + lib["path"])
    seen: list = []

    def steps(block):
        step = restructure.Step("legacy", restructure.TITLES["legacy"], restructure.WHY["legacy"],
                                items=block["issues"])  # fmt: skip
        return [step, restructure.Step("report", "report", "", done=False)]

    def fake_legacy(cat, env, root, target, choices=None):
        seen.append(dict(choices or {}))
        plan = fixes.FixPlan(project="PartsLib")
        plan.edits[Path("/libs/PartsLib/Parts.kicad_symdir/X.kicad_sym")] = ("a", "b")
        c = settle.Conflict("X", "Old.lib", "Parts.kicad_symdir",
                            ["pins 4 only in the incoming copy"],
                            "They are different - keep both", settle.BOTH, "X_Old")  # fmt: skip
        c = settle.chosen(c, choices)
        plan.conflicts.append(c)
        plan.actions.append(fixes.Action("F-UPGRADE-LIB", "X", settle.summary(c)))
        return plan

    monkeypatch.setattr(restructure, "steps_for", steps)
    monkeypatch.setattr(
        manifest, "read", lambda root: manifest.Manifest(symbol_target="Parts.kicad_symdir")
    )
    monkeypatch.setattr(ui_manifest, "_build", lambda: None)
    monkeypatch.setattr(libops, "plan_legacy", fake_legacy)
    monkeypatch.setattr(fixes, "gate_problems", lambda paths: [])
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    await user.open("/")
    user.find("Do this step").click()
    await asyncio.sleep(1.0)
    await user.should_see("Same name, different copy - your call (1)")
    await user.should_see("pins 4 only in the incoming copy")
    await user.should_see("both kept - the incoming one as X_Old")
    user.find(kind=ui.radio).elements.pop().set_value(settle.KEEP)
    await asyncio.sleep(1.0)
    assert seen[-1] == {"Old.lib|X": (settle.KEEP, "X_Old")}
    await user.should_see("the library's copy kept, the incoming one dropped")


async def test_the_parts_tab_counts_parts_and_shows_each_record(user: User) -> None:
    """PLAN-COMPONENTS C3: every number is a count of parts and shows exactly those parts;
    a part opens its record - the differences in words."""
    from kicadsanity import components as comp

    def record(ref, sym_state, fp_state, differences=(), anomalies=()):
        link = comp.Link(f"Parts:{ref}", comp.RESOLVES, "Parts", "/libs/Parts")
        return comp.Component(
            ref, "1k",
            comp.SymbolPart(link, [1], True, comp.Compared(sym_state, list(differences))),
            comp.FootprintPart(link, "front", comp.Compared(fp_state)),
            [comp.ModelPart("m.step", comp.EMBEDDED, comp.SAME_MODEL_SAME_PLACEMENT,
                            comp.ON_ITS_PADS)],
            anomalies=list(anomalies),
        ).to_dict()  # fmt: skip

    data = copy.deepcopy(SAMPLE)
    p = data["projects"][0]
    p["components"] = [
        record("R1", comp.IDENTICAL, comp.IDENTICAL),
        record("R2", comp.IDENTICAL, comp.IDENTICAL),
        record("U1", comp.PIN_TYPES_DIFFER, comp.IDENTICAL,
               ["pin 1: GND passive on the board, GND power_in in the library"],
               ["pins with no pad: 5"]),  # fmt: skip
    ]
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("pro:" + p["path"])
    await user.open("/")
    await user.should_see("Parts (3)")
    await user.should_see("Parts · same as library 2")  # a chip: two parts' symbols
    await user.should_see("Parts · pin types differ 1")
    await user.should_see("something odd 1")
    table = user.find(marker="parts").elements.pop()
    assert len(table.rows) == 3
    user.find("Parts · pin types differ 1").click()
    await asyncio.sleep(0.2)
    assert [r["ref"] for r in table.rows] == ["U1"]  # just the part that number counts
    await user.should_see("Showing 1 of 3 parts")
    user.find(marker="parts").trigger("rowClick", [None, {"ref": "U1"}, 0])
    await user.should_see("pin 1: GND passive on the board, GND power_in in the library")
    await user.should_see("! pins with no pad: 5")
    user.find("all 3").click()
    await asyncio.sleep(0.2)
    assert len(table.rows) == 3


async def test_a_number_on_the_projects_table_opens_just_those_parts(user: User) -> None:
    """PLAN-COMPONENTS C4: the Projects table's Symbols / Footprints / 3D cells are counts of
    parts by library; clicking one opens the project's Parts tab filtered to them."""
    from kicadsanity import components as comp

    def record(ref, nick, state):
        link = comp.Link(f"{nick}:X", comp.RESOLVES, nick, "/libs", stock=nick == "Device")
        return comp.Component(
            ref, "1k", comp.SymbolPart(link, [1], True, comp.Compared(state)),
            comp.FootprintPart(link, "front", comp.Compared(comp.IDENTICAL)), [],
        ).to_dict()  # fmt: skip

    data = copy.deepcopy(SAMPLE)
    p = data["projects"][0]
    p["components"] = [record("R1", "Shared", comp.IDENTICAL),
                       record("R2", "Shared", comp.DRAWING_ONLY),
                       record("C1", "Device", comp.IDENTICAL)]  # fmt: skip
    sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    await user.open("/")
    row = user.find(marker="projects").elements.pop().rows[0]
    assert [c["text"] for c in row["symbols_chips"]] == ["Shared 2 (1 differ)", "KiCad 1"]
    assert row["parts"] == 3
    user.find(marker="projects").trigger("pick", ["pro:" + p["path"], "_sym_label", "Shared"])
    await user.should_see("Showing 2 of 3 parts", retries=30)  # slower with the suite running
    table = user.find(marker="parts").elements.pop()
    assert sorted(r["ref"] for r in table.rows) == ["R1", "R2"]


async def test_a_librarys_parts_tab_lists_each_part_and_who_uses_it(
    user: User, monkeypatch
) -> None:
    """PLAN-LIBVIEW: one compact row per part - as the Symbols table - with the boards that use
    it; 'only parts no board uses' leaves the rest out; the pictures are made in the background,
    once; ticked parts are removed through a plan shown first."""
    from kicadsanity import libview, pictures
    from kicadsanity.catalogue import Catalogue

    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    entries = [
        libview.Entry("part", "R1K", value="1k", symbol_library="Parts.kicad_symdir",
                      symbol_users="Board (R1, R2)", boards_known=3),
        libview.Entry("footprint", "OLD_FP", footprint_library="Parts.pretty",
                      footprint_file="/libs/PartsLib/Parts.pretty/OLD_FP.kicad_mod",
                      boards_known=3),
    ]  # fmt: skip
    made, removed = [], []
    monkeypatch.setattr(libview, "entries", lambda cat, root, env=None: entries)
    monkeypatch.setattr(pictures, "make_all", lambda env, found, progress=None: made.append(found))
    monkeypatch.setattr(pictures, "wanted_for", lambda e, env: {})
    monkeypatch.setattr(sanity_ui.Dashboard, "env", property(lambda self: None))
    monkeypatch.setattr(fixes, "gate_problems", lambda paths: [])

    def fake_apply(plan, force=False, label="", undo_is_enough=False):
        removed.append((label, [p.name for p in plan.deletes], undo_is_enough))
        return list(plan.deletes)

    monkeypatch.setattr(fixes, "apply", fake_apply)
    state = sanity_ui.State(data=data, scanned_at="12:00:00")
    state.parts_index["catalogue"] = Catalogue(projects=["a", "b", "c"])
    sanity_ui.register(state)
    state.open_tabs.append("lib:" + lib["path"])
    await user.open("/")
    table = user.find(marker="libparts").elements.pop()
    assert [r["name"] for r in table.rows] == ["R1K", "(footprint only) OLD_FP"]
    assert table.rows[0]["used"] == "Board (R1, R2)" and table.rows[1]["used"] == "no board"
    assert table.props["pagination"]["rowsPerPage"] == 100
    await user.should_see("2 of 2 entries · 1 used by the 3 boards KiCadSanity knows")
    user.find("only parts no board uses").click()
    await asyncio.sleep(0.2)
    assert [r["name"] for r in table.rows] == ["(footprint only) OLD_FP"]
    await asyncio.sleep(0.3)
    assert made == [entries]  # the pictures: started once, in the background

    # tick it, as a click in the browser does
    user.find(marker="libparts").trigger("selection", {"added": True, "rows": [table.rows[0]],
                                                       "keys": [table.rows[0]["id"]]})  # fmt: skip
    await asyncio.sleep(0.2)
    await user.should_see("Delete chosen (1)…")
    user.find(marker="delete-chosen").click()
    await asyncio.sleep(1.0)
    await user.should_see("Can be made")
    await user.should_see("footprint removed: OLD_FP.kicad_mod")
    assert removed == []  # nothing written until Make it
    user.find(marker="make").click()
    await asyncio.sleep(1.0)
    await user.should_see("Done at")
    assert removed == [("remove 1 part(s) from PartsLib", ["OLD_FP.kicad_mod"], True)]
