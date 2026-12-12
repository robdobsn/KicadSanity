"""Dashboard smoke tests with NiceGUI's simulated user (no browser, no KiCad needed)."""

import asyncio

from nicegui.testing import User

from kicadsanity import ui as sanity_ui

GIT = {"lamp": "green", "summary": "up to date", "remote": "https://example.com/x.git",
       "branch": "main", "root": "", "gate_open": True}  # fmt: skip

SAMPLE = {
    "kicad": {"version": "10.0", "root": "/kicad"},
    "cross_library_issues": [],
    "libraries": [
        {
            "library": "PartsLib", "path": "/libs/PartsLib", "present": True, "git": GIT,
            "counts": {"symbol_libs": 1, "symbols": 2, "footprint_libs": 1, "footprints": 1,
                       "model_files": 0, "legacy_files": 0, "registered": 1, "sub_libraries": 2},
            "sub_libraries": [
                {"kind": "symbols", "name": "Parts.kicad_sym", "nicknames": ["Parts"], "items": 2,
                 "path": "/libs/PartsLib/Parts.kicad_sym"},
                {"kind": "footprints", "name": "Parts.pretty", "nicknames": [], "items": 1,
                 "path": "/libs/PartsLib/Parts.pretty"},
            ],
            "completeness": {"symbols_total": 2, "symbols_with_footprint": 1, "symbols_pct": 50,
                             "footprints_total": 1, "footprints_with_model": 1,
                             "footprints_pct": 100},
            "summary": {"by_check": {"L-SYM-02": 1}, "by_severity": {"warning": 1}},
            "issues": [{"check": "L-SYM-02", "severity": "warning", "target": "Parts:WIDGET",
                        "message": "symbol has no footprint", "fixers": ["F-SET-FP"],
                        "evidence": {}}],
            "symbols": [
                {"library": "Parts", "name": "WIDGET", "description": "a widget", "footprint": "",
                 "footprint_state": "empty", "footprint_detail": "", "model_state": "",
                 "mpn": "W-1", "lcsc": "", "datasheet": "", "extends": "", "file": "/x"},
            ],
            "footprints": [
                {"library": "Parts", "name": "WIDGET_FP", "pads": 2, "model_state": "embedded",
                 "model": "kicad-embed://w.step", "file": "/y"},
            ],
        }
    ],
    "projects": [
        {
            "project": "BlinkyBoard", "path": "/boards/blinky/BlinkyBoard.kicad_pro",
            "dir": "/boards/blinky", "schematic": "/boards/blinky/BlinkyBoard.kicad_sch",
            "board": "/boards/blinky/BlinkyBoard.kicad_pcb", "needs_upgrade": False, "git": GIT,
            "part_count": 1,
            "sources": {"symbols": {"local": 1}, "footprints": {"local": 1},
                        "models": {"missing": 1}},
            "summary": {"by_check": {"P-LINK-01": 1}, "by_severity": {"error": 1}},
            "issues": [{"check": "P-LINK-01", "severity": "error", "target": "R1",
                        "message": "board footprint is not linked to its schematic symbol",
                        "fixers": ["F-LINK"], "evidence": {}}],
            "parts": [{"ref": "R1", "value": "10k", "symbol": "R_THING", "symbol_source": "local",
                       "symbol_kind": "local", "sym_footprint": "", "footprint": "R0603",
                       "footprint_source": "local", "footprint_kind": "local",
                       "model": "missing", "model_kind": "missing", "mpn": "", "lcsc": "C25804",
                       "issues": 1, "layer": "F.Cu"}],
        },
        {"project": "OldBoard", "path": "/boards/old/OldBoard.kicad_pro", "dir": "/boards/old",
         "schematic": "", "board": "", "needs_upgrade": True, "git": GIT, "part_count": 0,
         "sources": {}, "summary": {"by_check": {}, "by_severity": {}}, "issues": []},
        {"project": "Broken", "path": "/boards/broken/Broken.kicad_pro",
         "error": "SexprError: unbalanced"},
    ],
}  # fmt: skip


def _mount() -> sanity_ui.State:
    return sanity_ui.register(sanity_ui.State(data=SAMPLE, scanned_at="12:00:00"))


async def test_dashboard_lists_libraries_and_projects(user: User) -> None:
    _mount()
    await user.open("/")
    await user.should_see("KiCadSanity")
    await user.should_see("Libraries")
    await user.should_see("Projects")
    # the Git column names the branch as well as the state (2026-09-27)
    rows = user.find(marker="projects").elements.pop().props["rows"]
    assert rows[0]["git"] == "main · up to date"


def test_git_words_for_a_branch_nobody_pushed_and_a_repo_without_a_remote(tmp_path) -> None:
    from conftest import commit_all, git
    from kicadsanity import gitops

    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "a.txt").write_text("a")
    commit_all(repo)
    st = gitops.status(repo)
    assert st.summary == "no remote" and st.label == "main · no remote" and st.lamp == "grey"
    git(repo, "remote", "add", "origin", "https://example.com/r.git")
    st = gitops.status(repo)
    assert st.summary == "not pushed yet" and st.label == "main · not pushed yet"


async def test_opening_project_and_library_tabs(user: User) -> None:
    state = _mount()
    await user.open("/")
    state.open_tabs.extend(["pro:/boards/blinky/BlinkyBoard.kicad_pro", "lib:/libs/PartsLib"])
    await user.open("/")
    await user.should_see("Open in KiCad")
    await user.should_see("Issues (1)")
    await user.should_see("Sub-libraries (2)")


async def test_fixes_tab_shows_the_preview_and_needs_no_commit(
    user: User, tmp_path, monkeypatch
) -> None:
    from kicadsanity import fixes, promote, register, wizard

    monkeypatch.setattr(register, "kicad_running", lambda: [])  # whatever this machine is doing
    state = _mount()
    pro = "/boards/blinky/BlinkyBoard.kicad_pro"
    state.open_tabs.append("pro:" + pro)
    plan = fixes.FixPlan(
        project="BlinkyBoard",
        actions=[
            fixes.Action("F-LINK", "R1", "linked to symbol /abc"),
            fixes.Action("F-PROMOTE", "WIDGET", "symbol -> Parts:WIDGET"),
        ],
        edits={tmp_path / "BlinkyBoard.kicad_pcb": ("(a)", "(a (path))")},  # not in a git repo
    )
    registration = register.RegistrationPlan(
        variable="KICAD_LIB_1", variable_is_new=True, library_root=tmp_path,
        rows=[("sym-lib-table", "Parts", "${KICAD_LIB_1}/Parts.kicad_sym")],
        broken_rows=["sym-lib-table: 'Gone' -> C:/nowhere (not found)"],
        edits={tmp_path / "sym-lib-table": ("", "(sym_lib_table)")},
    )  # fmt: skip
    state.plans[pro] = wizard.ImportPlan(
        plan=plan, destination=promote.Destination(tmp_path, "Parts"), registration=registration
    )
    await user.open("/")
    await user.should_see("Check what can be improved")  # one button, in plain words
    await user.should_see("it either can be made, and you choose whether to")
    await user.should_see("Nothing has been written yet. Untick what you do not want")
    await user.should_not_see("Full Import")  # the old jargon for "also move the parts"
    await user.should_see("Can be made (2)")
    await user.should_see("Link each footprint to its schematic symbol (1)")  # no fixer ids
    await user.should_see("would add the part a second time")  # ... and why
    await user.should_see("R1: linked to symbol /abc")  # exactly what changes
    await user.should_see("Move this project's own parts into the library (1)")
    await user.should_not_see("F-LINK")
    await user.should_see("add to sym-lib-table: 'Parts'")  # what will happen to KiCad's config
    await user.should_see("KiCad's library list will change")  # said up front, with a confirm
    await user.should_see("points at a file which is not there")  # reported, never removed
    await user.should_see("you can delete it in KiCad")
    # the files are in no git repository at all: that does not stop anything any more
    await user.should_see("Ready. A copy of every file is kept first")
    await user.should_see("Make the chosen improvements")
    await user.should_not_see("cannot be applied yet")
    await user.should_see("Undo last change")  # in the header


DECISION = {
    "check": "P-FP-09", "severity": "warning", "target": "R5, R6",
    "message": "the same part (0603WAF) is on different footprints",
    "fixers": ["F-SWAP"],
    "evidence": {"decision": "P-FP-09|0603WAF|Parts:R0603|Resistor_SMD:R_0603_1608Metric",
                 "part": "0603WAF",
                 "footprints": {"Parts:R0603": ["R5"],
                                "Resistor_SMD:R_0603_1608Metric": ["R6"]},
                 "standard": ["Resistor_SMD:R_0603_1608Metric"]},
}  # fmt: skip

BLOCKED = {
    "check": "P-FP-10", "severity": "warning", "target": "R5",
    "message": "cannot use the standard footprint Resistor_SMD:R_0603_1608Metric yet",
    "fixers": ["F-SWAP"],
    "evidence": {"blocked": "drc",
                 "decision": "P-FP-10|R5|R0603|Resistor_SMD:R_0603_1608Metric",
                 "wanted": "Resistor_SMD:R_0603_1608Metric", "current": "Parts:R0603",
                 "reason": "Clearance violation (clearance 0.1270 mm; actual 0.1249 mm) - "
                           "Track [PDM_D] on TopLayer",
                 "current_pads": "0.864 x 0.806 mm", "wanted_pads": "0.95 x 0.8 mm"},
}  # fmt: skip


def _with_decision(*extra: dict) -> tuple[sanity_ui.State, str]:
    import copy

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["issues"] += [copy.deepcopy(i) for i in (DECISION, *extra)]
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    pro = data["projects"][0]["path"]
    state.open_tabs.append("pro:" + pro)
    return state, pro


async def test_inconsistency_is_flagged_with_options(user: User) -> None:
    state, _ = _with_decision()
    assert sanity_ui.project_rows(state.data)[0]["decide"] == "1 to decide"  # dashboard row
    await user.open("/")
    await user.should_see("1 finding(s) need you")  # banner in the project
    await user.should_see("Decisions (1)")
    await user.should_see("The same part is on different footprints: 0603WAF")
    await user.should_see("Use R0603 for all")
    await user.should_see("Use R_0603_1608Metric for all (recommended)")  # the standard one
    await user.should_see("Leave as it is")


async def test_blocked_standard_footprint_says_why_and_what_to_do(user: User) -> None:
    """The aim is the standard footprint: when a part cannot take it, the reason, the change
    to make on the board and a retry come first; settling for less is tucked away."""
    state, _ = _with_decision(BLOCKED)
    # R5's blocked swap EXPLAINS the R5/R6 difference: one thing to deal with, not two
    assert sanity_ui.project_rows(state.data)[0]["decide"] == "1 to decide"
    await user.open("/")
    await user.should_see("R5: the standard footprint cannot be used yet")
    await user.should_see("Track [PDM_D] on TopLayer")  # KiCad's own reason
    await user.should_see("Its pads are 0.95 x 0.8 mm")
    await user.should_see("R6 is the same part (0603WAF) and already uses it")
    await user.should_see("1. Make room around R5")
    await user.should_see("Open board in KiCad")
    await user.should_see("Check again")
    await user.should_see("No need to commit, or to close KiCad, to check")
    await user.should_see("Other options")
    await user.should_not_see("The same part is on different footprints: 0603WAF")


async def test_footprint_that_differs_from_its_library_asks_which_is_right(user: User) -> None:
    import copy

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["issues"].append({
        "check": "P-FP-12", "severity": "warning", "target": "U2",
        "message": "differs from its copy in library 'Parts': pad 1 width: board 0.75, ...",
        "fixers": ["F-REFRESH"],
        "evidence": {"decision": "P-FP-12|U2|Parts:LGA-8", "library_copy": "Parts:LGA-8",
                     "differences": ["pad 1 width: board 0.75, library 0.45"]},
    })  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("pro:" + data["projects"][0]["path"])
    await user.open("/")
    await user.should_see("U2 differs from its copy in the library")
    await user.should_see("pad 1 width: board 0.75, library 0.45")
    await user.should_see("Use the library's version")
    await user.should_see("Keep the board's version")


async def test_adding_a_3d_model_shows_checks_candidates_and_a_preview(user: User, tmp_path):
    from kicadsanity import ui_parts
    from kicadsanity.parts import addmodel
    from test_parts_model import FOOTPRINT, _module, _step

    fp = tmp_path / "MODULE.kicad_mod"
    fp.write_text(FOOTPRINT, encoding="utf-8")
    step = tmp_path / "module.step"
    step.write_bytes(_step(_module()))
    found = addmodel.look(fp, step, limit=2)

    state = _mount()
    state.open_tabs.append("lib:/libs/PartsLib")
    state.parts["/libs/PartsLib"] = ui_parts.ModelJob(
        footprint="GONE_SINCE", step_file=step, look=found, choice=1,  # (must not crash)
        plan=addmodel.plan(found, 1, tmp_path),
    )  # fmt: skip
    await user.open("/")
    await user.should_see("Add a 3D model to a footprint")
    await user.should_see("M-FIT: outline match 1.00")
    await user.should_see("Which picture is right?")
    await user.should_see("Pad 1 is at the top left of each picture.")
    await user.should_see("1. Y up")
    await user.should_see("Use this one")  # picking the picture writes it: no second step
    await user.should_not_see("Apply: write it into the library")


async def test_adding_a_downloaded_part_shows_what_was_found_and_checked(user: User, tmp_path):
    import zipfile

    from kicadsanity import kicadenv, ui_parts
    from kicadsanity.parts import intake
    from test_parts_intake import CSE_FOOTPRINT, CSE_SYMBOL, LICENCE
    from test_parts_model import _module, _step

    download = tmp_path / "LIB_SW-123.zip"
    with zipfile.ZipFile(download, "w") as z:
        z.writestr("SW-123/part_info.txt", "Manufacturer=Acme\nPartNumber=SW-123\n")
        z.writestr("license.txt", LICENCE)
        z.writestr("SW-123/KiCad/SW-123.kicad_sym", CSE_SYMBOL)
        z.writestr("SW-123/KiCad/SW123.kicad_mod", CSE_FOOTPRINT)
        z.writestr("SW-123/3D/SW123.stp", _step(_module()))
    library = tmp_path / "PartsLib"
    library.mkdir()
    found = intake.look(download, library, kicadenv.discover())

    state = _mount()
    state.open_tabs.append("lib:/libs/PartsLib")
    from kicadsanity.parts import search

    hits = [
        search.Hit(search.STOCK, "LM358", "Dual Operational Amplifiers", "Amplifier_Operational",
                   "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
        search.Hit(search.LCSC, "LM358DR2G", "dual op amp", manufacturer="onsemi",
                   package="SOIC-8", lcsc="C7950", stock=848908, basic=True),
    ]  # fmt: skip
    state.parts["part:/libs/PartsLib"] = ui_parts.PartJob(
        download=download, look=found, query="LM358", hits=hits, searched=True
    )
    await user.open("/")
    await user.should_see("Find or add a part")
    await user.should_see("Already here - nothing to add, use it from KiCad")
    await user.should_see("Add…")  # on the LCSC result
    await user.should_see("LM358DR2G")
    await user.should_see("stock 848908")
    await user.should_see("basic part")
    await user.should_see("SW-123 - from Component Search Engine (SamacSys)")
    await user.should_see("X-PINPAD: every pin of 'SW-123' has its pad")
    await user.should_see("except within your own company")  # the vendor's licence, shown
    await user.should_see("1. as placed by Component Search Engine (SamacSys)")
    await user.should_see("symbol added to PartsLib.kicad_symdir")
    await user.should_see("Add it to the library")


async def test_retry_plans_only_that_part(user: User, monkeypatch) -> None:
    import asyncio

    _with_decision(BLOCKED)
    asked = []

    async def fake_plan(self, key, pro, targets, title, allow_drc=frozenset()):
        asked.append(targets)

    monkeypatch.setattr(sanity_ui.Dashboard, "plan_decision", fake_plan)
    await user.open("/")
    user.find("Check again").click()
    for _ in range(50):
        if asked:
            break
        await asyncio.sleep(0.05)
    assert asked == [{"R5": "Resistor_SMD:R_0603_1608Metric"}]


async def test_updating_a_board_from_its_library_is_one_press(tmp_path, monkeypatch) -> None:
    """Seen for real: 'Update U1…' only made a preview on another tab, the board was never
    written, and nothing said so. The press is the decision: a clean change is written; a board
    open in KiCad is said at once; a change KiCad refuses stays a preview."""
    import copy

    from kicadsanity import fixes, wizard

    board = tmp_path / "BlinkyBoard.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")
    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["board"] = str(board)
    pro = data["projects"][0]["path"]
    dashboard = sanity_ui.Dashboard(sanity_ui.State(data=data))
    planned, applied = [], []
    clean = fixes.FixPlan(project="BlinkyBoard", actions=[fixes.Action("F-REFRESH", "R1", "x")])

    async def fake_plan(self, key, pro_path, targets, title, allow_drc=frozenset()):
        planned.append(targets)
        self.state.plans[pro_path] = wizard.ImportPlan(plan=clean)

    async def fake_apply(self, pro_path, chosen, confirmed):
        applied.append(chosen)

    monkeypatch.setattr(sanity_ui.Dashboard, "plan_decision", fake_plan)
    monkeypatch.setattr(sanity_ui.Dashboard, "apply_fixes", fake_apply)

    lock = fixes.lock_file(board)
    lock.write_text("{}")
    blockers = await dashboard.change_now("pro:" + pro, pro, {"R1": "Parts:WIDGET_FP"}, "R1")
    assert "open in KiCad" in blockers[0] and not planned  # said before any work is done
    lock.unlink()

    assert await dashboard.change_now("pro:" + pro, pro, {"R1": "Parts:WIDGET_FP"}, "R1") == []
    assert planned == [{"R1": "Parts:WIDGET_FP"}] and applied == [["F-REFRESH"]]

    clean.skipped.append(fixes.Action("F-SWAP", "R1", "refused - clearance"))
    await dashboard.change_now("pro:" + pro, pro, {"R1": "Parts:WIDGET_FP"}, "R1")
    assert len(applied) == 1  # refused by KiCad: left as a preview that says why


async def test_leaving_it_is_remembered(user: User, monkeypatch) -> None:
    from kicadsanity import state as kcs_state

    _, pro = _with_decision()
    rescanned = []

    async def fake_rescan(self, path):
        rescanned.append(path)

    monkeypatch.setattr(sanity_ui.Dashboard, "rescan_project", fake_rescan)
    await user.open("/")
    user.find("Leave as it is").click()
    import asyncio
    from pathlib import Path

    for _ in range(50):  # the click is handled asynchronously
        if rescanned:
            break
        await asyncio.sleep(0.05)

    assert DECISION["evidence"]["decision"] in kcs_state.accepted_decisions(Path(pro))
    assert rescanned == [pro]


async def test_refused_choice_explains_the_ways_out(user: User) -> None:
    from kicadsanity import fixes, wizard

    state, pro = _with_decision()
    plan = fixes.FixPlan(
        project="BlinkyBoard",
        skipped=[fixes.Action("F-SWAP", "R5", "with the new footprint KiCad's design-rule "
                              "would cause: Clearance violation - Track [PDM_D]")],
        refusal_types={"R5": ["clearance"]},
    )  # fmt: skip
    state.plans[pro] = wizard.ImportPlan(plan=plan)
    state.plan_args[pro] = {"title": "0603WAF: R5 -> stock", "library": None,
                            "swap_targets": {"R5": "Resistor_SMD:R_0603_1608Metric"},
                            "allow_drc": frozenset()}  # fmt: skip
    await user.open("/")
    await user.should_see("Cannot be made yet: R5")
    await user.should_see("would report a new error")
    await user.should_see("Track [PDM_D]")
    await user.should_see("Make room")
    await user.should_see("Go ahead anyway, accepting: clearance")


async def test_a_short_circuit_can_never_be_accepted(user: User) -> None:
    from kicadsanity import fixes, wizard

    state, pro = _with_decision()
    plan = fixes.FixPlan(
        project="BlinkyBoard",
        skipped=[fixes.Action("F-SWAP", "Q1", "refused - Items shorting two nets")],
        refusal_types={"Q1": ["shorting_items", "solder_mask_bridge"]},
    )
    state.plans[pro] = wizard.ImportPlan(plan=plan)
    state.plan_args[pro] = {"title": "Q1 -> stock", "library": None,
                            "swap_targets": {"Q1": "Package_TO_SOT_SMD:SOT-23"},
                            "allow_drc": frozenset()}  # fmt: skip
    await user.open("/")
    await user.should_see("Going ahead anyway is not offered")
    await user.should_not_see("Go ahead anyway, accepting")


async def test_result_card_explains_itself_and_follows_git(user: User, tmp_path) -> None:
    """The card about the last Apply says what was done and how it was checked, and asks git
    NOW whether anything is still uncommitted (it used to claim so for ever)."""
    from conftest import commit_all

    board = tmp_path / "BlinkyBoard.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")
    commit_all(tmp_path)
    board.write_text("(kicad_pcb (changed))", encoding="utf-8")

    state = _mount()
    pro = "/boards/blinky/BlinkyBoard.kicad_pro"
    state.open_tabs.append("pro:" + pro)
    state.fix_results[pro] = {
        "ok": True, "cleared": {"P-LINK-01": {"before": 23, "after": 0}}, "regressions": {},
        "title": "Fixes", "at": "14:32", "files": [str(board)], "changes": 23,
    }  # fmt: skip
    await user.open("/")
    await user.should_see("Done at 14:32: 23 change(s) written to")
    await user.should_see("Next: look at it in KiCad.")
    await user.should_see("what these improvements were aimed at is gone from the Issues tab")
    await user.should_see("P-LINK-01: 23 → 0 finding(s)")
    await user.should_see("this is a good moment to commit - not committed yet:")

    commit_all(tmp_path, "keep it")
    await user.open("/")
    await user.should_see("These changes have since been committed")
    await user.should_not_see("good moment to commit")

    user.find("Dismiss").click()
    await user.should_not_see("Done at 14:32")


async def test_changes_on_disk_are_picked_up_without_asking(
    user: User, tmp_path, monkeypatch
) -> None:
    """Edit in KiCad, or commit in git, and the dashboard must not go on showing the old state
    until someone finds the Rescan button."""
    import asyncio
    import copy

    board = tmp_path / "BlinkyBoard.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")
    data = copy.deepcopy(SAMPLE)
    project = data["projects"][0]
    project.update(path=str(tmp_path / "BlinkyBoard.kicad_pro"), dir=str(tmp_path),
                   board=str(board), erc={"ok": True, "total": 7, "by_type": {"x": 7}})  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    state.open_tabs.append("pro:" + project["path"])
    from kicadsanity import fixes, wizard

    # a preview worked out for the old files
    state.plans[project["path"]] = wizard.ImportPlan(plan=fixes.FixPlan(project="BlinkyBoard"))

    def fake_scan(path, env=None, rules=False, detail=True, cat=None, stock=None):
        fresh = copy.deepcopy(project) | {"part_count": 99}
        del fresh["erc"]  # a quick scan runs no ERC
        return fresh

    import kicadsanity.scan as scan_module

    monkeypatch.setattr(scan_module, "scan_project", fake_scan)  # reached through scancache
    monkeypatch.setattr(sanity_ui, "WATCH_SECONDS", 0.1)
    await user.open("/")
    await user.should_see("1 parts")
    await asyncio.sleep(0.4)  # the watcher has taken its baseline; nothing changed: no re-read
    await user.should_see("1 parts")

    board.write_text("(kicad_pcb (edited in KiCad))", encoding="utf-8")
    for _ in range(40):
        if state.data["projects"][0]["part_count"] == 99:
            break
        await asyncio.sleep(0.1)
    await user.should_see("99 parts")
    await user.should_see("BlinkyBoard re-read at")
    assert "erc" not in state.data["projects"][0]  # ERC results were for the old files
    assert project["path"] not in state.plans  # and so was the preview


async def test_the_colours_are_explained(user: User) -> None:
    _mount()
    await user.open("/")
    await user.should_see("What the colours mean")
    await user.should_see("notes (blue) - for your information, nothing needs doing")
    await user.should_see("works, but worth tidying")


def test_from_a_part_to_where_its_3d_model_gets_added() -> None:
    """Clicking a part with no 3D model leads into the library that holds its footprint, at
    'Add a 3D model', with that footprint already chosen."""
    import copy

    data = copy.deepcopy(SAMPLE)
    state = sanity_ui.State(data=data)
    dash = sanity_ui.Dashboard(state)
    opened = []
    dash.open_tab = opened.append

    assert dash.library_holding("Parts:WIDGET_FP")["library"] == "PartsLib"
    assert dash.library_holding("Resistor_SMD:R_0603_1608Metric") is None  # KiCad's own
    assert dash.library_holding("Parts:NOT_THERE") is None

    dash.go_add_model(data["libraries"][0], "Parts:WIDGET_FP")
    assert opened == ["lib:/libs/PartsLib"]
    assert dash.sub_tab["lib:/libs/PartsLib"] == "footprints"
    assert state.parts["/libs/PartsLib"].footprint == "WIDGET_FP"


async def test_a_model_on_its_own_asks_for_its_footprint_and_panels_stay_open(
    user: User, tmp_path, monkeypatch
) -> None:
    """Seen for real: a STEP file dropped into 'Find or add a part' - the panel snapped shut,
    and the result pointed at a panel the user could not find."""
    import asyncio

    from nicegui import ui as nicegui_ui

    from kicadsanity import kicadenv, ui_parts
    from kicadsanity.parts import intake
    from test_parts_model import _module, _step

    step = tmp_path / "module.step"
    step.write_bytes(_step(_module()))
    library = tmp_path / "PartsLib"
    library.mkdir()
    found = intake.look(step, library, kicadenv.discover())

    state = _mount()
    lib_path = "/libs/PartsLib"
    state.open_tabs.append("lib:" + lib_path)
    state.parts["part:" + lib_path] = ui_parts.PartJob(download=step, look=found)
    looked = []

    async def fake_look(self, lib):
        looked.append(self.job(lib["path"]))

    monkeypatch.setattr(ui_parts.ModelAdder, "look", fake_look)
    await user.open("/")
    await user.should_see("module.step is a 3D model on its own. Which footprint is it for?")
    # the panel is OPEN (not just present): NiceGUI's own value, which survives a redraw
    panels = {e.text: e for e in user.find(nicegui_ui.expansion).elements}
    assert panels["Find or add a part"].value is True

    user.find("Place it on this footprint").click()  # the only footprint without ... none here
    await asyncio.sleep(0.2)
    assert looked == []  # no footprint chosen yet: asked, nothing started

    body = type("B", (), {"refresh": lambda s: None})()
    adder = ui_parts.PartAdder(type("D", (), {"state": state, "sub_tab": {}, "body": body})())
    await adder.place_model({"path": lib_path, "footprints": []}, "WIDGET_FP")
    job = looked[0]
    assert (job.footprint, job.step_file.name) == ("WIDGET_FP", "module.step")
    assert adder.dashboard.sub_tab == {"lib:" + lib_path: "footprints"}  # taken to the right tab
    assert state.parts["part:" + lib_path].look is None  # the first panel has done its part


def test_after_a_library_change_the_boards_that_use_the_footprint_are_named() -> None:
    import copy

    from kicadsanity import ui_parts

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["parts"][0]["footprint"] = "Parts:WIDGET_FP"
    dash = type("D", (), {"state": sanity_ui.State(data=data)})()
    users = ui_parts.ModelAdder(dash).users_of("Parts:WIDGET_FP")
    assert [(p["project"], refs) for p, refs in users] == [("BlinkyBoard", ["R1"])]
    assert ui_parts.ModelAdder(dash).users_of("Parts:UNUSED") == []


def test_only_fixers_that_exist_are_promised() -> None:
    """The catalogue names fixers that are planned but not built (embedding a loose 3D model,
    removing duplicate embedded symbols): the dashboard must not count or offer those."""
    assert sanity_ui.built_fixers(["F-MODEL-EMBED", "F-LINK", "F-DEDUPE", "F-PROMOTE"]) == [
        "F-LINK", "F-PROMOTE"
    ]  # fmt: skip
    assert sanity_ui.built_fixers(["F-MODEL-EMBED"]) == []
    assert "Add a 3D model" in sanity_ui._BY_HAND["P-3D-02"]  # ... and says where a person can


def test_disk_stamp_follows_files_and_git(tmp_path) -> None:
    from conftest import commit_all

    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)", encoding="utf-8")
    commit_all(tmp_path)
    block = {"path": str(tmp_path / "b.kicad_pro"), "dir": str(tmp_path),
             "git": {"root": str(tmp_path)}}  # fmt: skip
    first = sanity_ui.disk_stamp(block)
    assert first == sanity_ui.disk_stamp(block)
    (tmp_path / "notes.txt").write_text("not a KiCad file", encoding="utf-8")
    assert first == sanity_ui.disk_stamp(block)
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb (x))", encoding="utf-8")
    edited = sanity_ui.disk_stamp(block)
    assert edited != first
    commit_all(tmp_path, "keep")
    assert sanity_ui.disk_stamp(block) != edited  # a commit shows too (git status, the gate)


async def test_real_scan_renders(user: User, imported_boards) -> None:
    """A real scan of a real imported board flows through the dashboard unchanged."""
    from kicadsanity.scan import overview

    pro = next(imported_boards["main"].glob("*.kicad_pro"))
    data = overview([], [pro])
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="now"))
    state.open_tabs.append("pro:" + data["projects"][0]["path"])
    await user.open("/")
    await user.should_see("Sound Sensor Main Board V1.1")
    await user.should_see("Parts (23)")  # 19 schematic parts + 4 symbol-less mounting pads


def test_row_builders_colour_by_health() -> None:
    (lib,) = sanity_ui.library_rows(SAMPLE)
    assert (lib["registered"], lib["registered_color"]) == ("1/2", sanity_ui.WARN)
    assert (lib["sym_pct"], lib["sym_pct_color"]) == ("50%", sanity_ui.BAD)
    assert (lib["fp_pct"], lib["fp_pct_color"]) == ("100%", sanity_ui.GOOD)

    blinky, old, broken = sanity_ui.project_rows(SAMPLE)
    assert (blinky["status"], blinky["models_color"]) == ("problems", sanity_ui.BAD)
    assert blinky["symbols"] == "local 1" and blinky["symbols_color"] == sanity_ui.WARN
    assert old["status"] == "needs KiCad upgrade"
    assert broken["status"].startswith("SexprError")


async def test_a_part_whose_library_footprint_gained_a_model_can_be_updated(
    user: User, monkeypatch
) -> None:
    """Seen for real: the model went into the library, the board kept its old copy of the
    footprint, and after a restart nothing on the board's page offered to bring it over."""
    import asyncio
    import copy

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["parts"][0] |= {"footprint": "Parts:WIDGET_FP", "model_kind": "none",
                                        "model": "none"}  # fmt: skip
    state = sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    pro = data["projects"][0]["path"]
    state.open_tabs.append("pro:" + pro)
    asked = []

    async def fake_change(self, key, pro_path, targets, title):
        asked.append(targets)
        return ["BlinkyBoard.kicad_pcb is open in KiCad (lock file present)"]

    monkeypatch.setattr(sanity_ui.Dashboard, "change_now", fake_change)
    await user.open("/")
    user.find(marker="parts").trigger("rowClick", [None, data["projects"][0]["parts"][0], 0])
    await user.should_see("The library's footprint HAS a 3D model")
    user.find("Update R1 from the library now").click()
    for _ in range(50):
        if asked:
            break
        await asyncio.sleep(0.05)
    assert asked == [{"R1": "Parts:WIDGET_FP"}]
    await user.should_see("Not done - nothing was written")
    await user.should_see("close the board in KiCad's PCB editor")


async def test_tables_show_100_rows_with_bigger_choices_and_remember_the_choice(user: User):
    from nicegui import ui

    state = _mount()
    state.open_tabs.append("pro:/boards/blinky/BlinkyBoard.kicad_pro")
    sanity_ui._rows["shown"] = 100
    try:
        await user.open("/")
        # (a table that does not page at all already shows every row)
        tables = [t for t in user.find(ui.table).elements if ":rows-per-page-options" in t.props]
        assert len(tables) >= 3  # projects, and the open tabs' parts and issues
        for table in tables:
            assert table.props["pagination"]["rowsPerPage"] == 100
            assert table.props[":rows-per-page-options"] == "[100, 200, 500, 0]"  # 0: "All"
        user.find(marker="projects").trigger("update:pagination", {"rowsPerPage": 0, "page": 1})
        assert sanity_ui.rows_shown() == 0  # holds for every table, and across redraws
    finally:
        sanity_ui._rows["shown"] = 100


async def test_a_preview_with_nothing_to_apply_says_so_once_and_plainly(user: User) -> None:
    """Seen for real: 'Nothing has been written yet.' + 'skipped F-SWAP CN5: refused earlier,
    not retried: ...' + 'Nothing to change.' - three amber lines, no telling what was done."""
    from kicadsanity import fixes, wizard

    state = _mount()
    pro = "/boards/blinky/BlinkyBoard.kicad_pro"
    state.open_tabs.append("pro:" + pro)
    plan = fixes.FixPlan(
        project="BlinkyBoard",
        skipped=[fixes.Action("F-SWAP", "CN5", "the pads do not line up")],
    )
    state.plans[pro] = wizard.ImportPlan(plan=plan)
    state.plan_args[pro] = {"title": "fixes"}
    await user.open("/")
    await user.should_see("No improvement can be made to this board right now - and nothing")
    await user.should_see("CN5 - change to KiCad's standard footprint: cannot be made yet. the")
    await user.should_not_see("skipped F-SWAP")
    await user.should_not_see("Make the chosen improvements")
    user.find("Close").click()
    await user.should_not_see("No improvement can be made")


async def test_settings_adds_a_library_folder_and_rescans_on_close(
    user: User, tmp_path, monkeypatch
) -> None:
    """The user asked (2026-09-27) to add library / project folders from the dashboard, with a
    rescan afterwards - before this only `kcs config` could."""
    from kicadsanity import config

    _mount()
    rescans: list[bool] = []

    async def fake_rescan(self, rules=None):
        rescans.append(True)

    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", fake_rescan)
    lib = tmp_path / "MyParts"
    (lib / "Parts.pretty").mkdir(parents=True)
    (lib / "Parts.kicad_sym").write_text("(kicad_symbol_lib)")
    await user.open("/")
    user.find("Settings").click()
    await user.should_see("Library folders (0)")
    await user.should_see("None yet.")
    user.find(marker="add-libraries").type(f'"{lib}"')  # quoted, as Explorer's Copy as path
    user.find(marker="add-libraries-button").click()
    await user.should_see("Library folders (1)")
    await user.should_see(str(lib.resolve()))
    await user.should_see("1 symbol library, 1 footprint folder")
    assert config.load().libraries == [lib.resolve()]
    assert rescans == []  # not until the dialog closes
    user.find("Close").click()
    await asyncio.sleep(0.1)  # closing resolves the awaited dialog, then the rescan runs
    assert rescans == [True]


async def test_settings_refuses_a_missing_path_and_removes_an_entry(
    user: User, tmp_path, monkeypatch
) -> None:
    from kicadsanity import config

    _mount()
    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", lambda self, rules=None: _noop())
    cfg = config.load()
    root = tmp_path / "boards"
    (root / "one").mkdir(parents=True)
    (root / "one" / "One.kicad_pro").write_text("{}")
    cfg.add("roots", root)
    config.save(cfg)
    await user.open("/")
    user.find("Settings").click()
    await user.should_see("Projects (1)")
    user.find(marker="add-projects").type(str(tmp_path / "nowhere"))
    user.find(marker="add-projects-button").click()
    await user.should_see("Not found:")
    assert config.load().roots == [root.resolve()]
    user.find(marker="remove-roots").click()
    await user.should_see("Projects (0)")
    assert config.load().roots == []
    # one list for both: a .kicad_pro file becomes an individual project, a folder a root
    user.find(marker="add-projects").type(str(root / "one" / "One.kicad_pro"))
    user.find(marker="add-projects-button").click()
    await user.should_see("Projects (1)")
    assert config.load().projects == [(root / "one" / "One.kicad_pro").resolve()]
    user.find(marker="add-projects").type(str(root))
    user.find(marker="add-projects-button").click()
    await user.should_see("Projects (2)")
    await user.should_see("1 KiCad project found under it")
    assert config.load().roots == [root.resolve()]


async def _noop() -> None:
    return None


async def test_settings_suggests_folders_from_kicad_and_checks_the_setup(
    user: User, tmp_path, monkeypatch
) -> None:
    """First run: Settings offers the folders KiCad knows, in one go; the setup check
    (kcs doctor) shows what to fix and the fingerprint."""
    from kicadsanity import config, doctor

    _mount()
    monkeypatch.setattr(sanity_ui.Dashboard, "rescan", lambda self, rules=None: _noop())
    lib, boards = tmp_path / "MyParts", tmp_path / "boards"
    (lib / "Parts.pretty").mkdir(parents=True)
    boards.mkdir()
    monkeypatch.setattr(doctor, "proposals", lambda env, cfg: doctor.Proposal(
        libraries=[lib], roots=[boards], homes={boards: lib}))  # fmt: skip
    report = doctor.Report()
    report.add("D-VAR-03", doctor.WARN, "Several variables for one folder: ${A}, ${B}",
               "x", "Keep one")  # fmt: skip
    monkeypatch.setattr(doctor, "check", lambda *args, **kwargs: report)
    await user.open("/")
    await asyncio.sleep(1.0)  # the quick check runs once the page is up
    await user.should_see("Setup: 1 to look at")  # ... and says so in the header
    user.find("Settings").click()
    await user.should_see("New here?")
    user.find(marker="suggest").click()
    await user.should_see("Found through KiCad")
    await user.should_see(f"library folder: {lib}")
    user.find(marker="take-suggestion").click()
    await user.should_see("Library folders (1)")
    cfg = config.load()
    assert cfg.libraries == [lib.resolve()] and cfg.roots == [boards.resolve()]
    assert cfg.homes == {boards.resolve(): lib.resolve()}
    user.find(marker="doctor").click()
    await user.should_see("Several variables for one folder: ${A}, ${B}")
    await user.should_see(f"fingerprint {report.fingerprint}")


async def test_feeders_column_and_boards_ticked_together(user: User) -> None:
    """PLAN-STANDARDS S5: distinct part numbers per board, state chips, the union of ticked
    boards."""
    import copy

    data = copy.deepcopy(SAMPLE)
    rec = lambda ref, lcsc, state: {  # noqa: E731
        "ref": ref, "value": "10k", "symbol": None, "footprint": None, "models": [],
        "fields": {"lcsc": lcsc, "mpn": "", "in_bom": "True", "dnp": "False"},
        "standard": {"state": state, "standard": "RC0603FR-0710KL", "lcsc": "C98220",
                     "message": "", "footprint_differs": False, "spelling_differs": False},
    }  # fmt: skip
    blinky = data["projects"][0]
    blinky["components"] = [rec("R1", "C25804", "non-standard"), rec("R2", "C98220", "standard")]
    blinky["standards"] = {"listed": True, "states": {"non-standard": 1, "standard": 1},
                           "feeders": 2, "numbers": ["C25804", "C98220"]}  # fmt: skip
    second = copy.deepcopy(blinky)
    second.update(project="Second", path="/boards/second/Second.kicad_pro", dir="/boards/second")
    second["components"] = [rec("R1", "C98220", "standard"), rec("C1", "C1591", "standard")]
    second["standards"] = {"listed": True, "states": {"standard": 2}, "feeders": 2,
                           "numbers": ["C1591", "C98220"]}  # fmt: skip
    data["projects"].append(second)
    sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    await user.open("/")
    table = user.find(marker="projects").elements.pop()
    rows = {r["name"]: r for r in table.props["rows"]}
    assert rows["BlinkyBoard"]["feeders"] == 2
    assert [c["text"] for c in rows["BlinkyBoard"]["feeders_chips"]] == ["non-standard 1",
                                                                         "standard 1"]  # fmt: skip
    assert rows["OldBoard"]["feeders"] == "–"
    await user.should_see("Tick two or more boards")
    blocks = {"pro:" + p["path"]: (p["project"], p.get("standards") or {})
              for p in data["projects"]}  # fmt: skip
    line = sanity_ui.feeders_line(blocks, [rows["BlinkyBoard"], rows["Second"]])
    assert line.startswith("BlinkyBoard, Second together: 3 feeders (1 shared by all; ")
    assert "BlinkyBoard adds 1; Second adds 1" in line
    with_machine = sanity_ui.feeders_line(blocks, [rows["BlinkyBoard"], rows["Second"]], slots=48)
    assert "The machine holds 48:" in with_machine and "enough for the run" in with_machine
    assert sanity_ui.feeders_line(blocks, [rows["BlinkyBoard"], rows["OldBoard"]]).startswith(
        "Tick"
    )


async def test_the_standard_parts_section_lists_and_proposes(user: User, tmp_path, monkeypatch):
    """PLAN-STANDARDS S6 (read-only): the merged list with usage, and the candidates."""
    import copy

    from kicadsanity import config, standards

    lib = tmp_path / "Lib"
    lib.mkdir()
    toml = ('[[standard]]\nkind = "R"\npackage = "0603"\nvalue = "10k"\n'
            'mpn = "RC0603FR-0710KL"\nlcsc = "C98220"\n'
            'footprint = "Resistor_SMD:R_0603_1608Metric"\n')  # fmt: skip
    (lib / standards.FILE).write_text(toml, encoding="utf-8")
    monkeypatch.setattr(
        config, "load", lambda path=None: config.LocalConfig(path=tmp_path, libraries=[lib])
    )
    data = copy.deepcopy(SAMPLE)
    fp = "Resistor_SMD:R_0603_1608Metric"
    rec = lambda ref, value, mpn, lcsc, state: {  # noqa: E731
        "ref": ref, "value": value, "symbol": None, "models": [],
        "footprint": {"link": {"lib_id": fp, "state": "resolves", "nickname": "Resistor_SMD",
                               "library": "", "stock": True}, "side": "front",
                      "vs_library": {"state": "identical", "differences": []}, "elsewhere": []},
        "fields": {"lcsc": lcsc, "mpn": mpn, "in_bom": "True", "dnp": "False",
                   "footprint_field": fp},
        "standard": {"state": state, "standard": "RC0603FR-0710KL" if state != "other" else "",
                     "lcsc": "", "message": "", "footprint_differs": False,
                     "spelling_differs": False},
    }  # fmt: skip
    blinky = data["projects"][0]
    blinky["components"] = [rec("R1", "10k", "RC0603FR-0710KL", "C98220", "standard"),
                            rec("R2", "47k", "0603WAF4702T5E", "C25819", "other")]  # fmt: skip
    blinky["standards"] = {"listed": True, "states": {"standard": 1, "other": 1}, "feeders": 2,
                           "numbers": ["C25819", "C98220"]}  # fmt: skip
    second = copy.deepcopy(blinky)
    second.update(project="Second", path="/boards/second/Second.kicad_pro", dir="/boards/second")
    second["components"] = [rec("R1", "47K", "RC0603FR-0747KL", "C105579", "other")]
    data["projects"].append(second)
    sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    await user.open("/")
    await user.should_see("Standard parts")
    listed = user.find(marker="standards").elements.pop().props["rows"]
    assert listed[0]["mpn"] == "RC0603FR-0710KL" and listed[0]["boards"] == 1
    assert listed[0]["value"] == "10kΩ" and listed[0]["symbol"] == "NO SYMBOL"
    found = user.find(marker="candidates").elements.pop().props["rows"]
    assert [r["label"] for r in found] == ["R 47k 0603"]
    assert found[0]["boards"] == 2 and found[0]["proposed"].startswith("0603WAF4702T5E C25819")


async def test_sync_column_says_whether_every_part_is_from_a_shared_library(user: User) -> None:
    """PLAN-SYNC Y1: the Projects table's Sync column."""
    import copy

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["sync"] = {"state": "board library", "unsynced": 3,
                                   "libraries": [{"nickname": "Library"}], "project_models": 0}  # fmt: skip  # noqa: E501
    sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    await user.open("/")
    rows = {r["name"]: r for r in user.find(marker="projects").elements.pop().props["rows"]}
    assert rows["BlinkyBoard"]["sync"] == "3 part(s) not from a shared library"
    assert rows["OldBoard"]["sync"] == "–"
    assert sanity_ui.sync_label({"state": "no board library"})[0] == "synced"
    assert sanity_ui.sync_label({"state": "no board library",
                                 "parts": {"in sync": 30, "library moved on": 2}})[0] == "2 behind the library"  # fmt: skip  # noqa: E501
    assert sanity_ui.sync_label({"state": "no board library",
                                 "parts": {"board copy edited": 1}})[0] == "1 board copy(ies) changed since taken"  # fmt: skip  # noqa: E501
    assert sanity_ui.sync_label({"state": "archived"})[0] == "archived"
    assert sanity_ui.sync_label({"state": "board library", "unsynced": 0,
                                 "libraries": [{"nickname": "X"}]})[0] == "unused board library"  # fmt: skip  # noqa: E501


async def test_kicad_updates_column_says_what_kicads_updates_would_change(user: User) -> None:
    """2026-10-19: KiCad lists every symbol and marks the files modified either way."""
    import copy

    data = copy.deepcopy(SAMPLE)
    data["projects"][0]["kicad_updates"] = {
        "symbols": [], "label": "1 board change(s); 1 footprint note(s)",
        "board": [{"update": "board", "ref": "TP1", "what": "now into the position files",
                   "notes": False},
                  {"update": "board", "ref": "J2", "what": "footprint filters", "notes": True}],
    }  # fmt: skip
    sanity_ui.register(sanity_ui.State(data=data, scanned_at="12:00:00"))
    await user.open("/")
    rows = {r["name"]: r for r in user.find(marker="projects").elements.pop().props["rows"]}
    assert rows["BlinkyBoard"]["updates"] == "1 board change(s); 1 footprint note(s)"
    assert rows["BlinkyBoard"]["updates_color"] == sanity_ui.WARN
    assert sanity_ui.updates_label({"symbols": [], "board": [], "label": "nothing to change"}) == (
        "nothing to change", sanity_ui.GOOD)
    only_notes = {"symbols": [], "label": "1 footprint note(s)",
                  "board": [{"ref": "J2", "what": "x", "notes": True}]}  # fmt: skip
    assert sanity_ui.updates_label(only_notes)[1] == sanity_ui.MUTED


async def test_the_model_workspace_says_which_part_and_where_to_find_a_model(user: User) -> None:
    """2026-10-19: from SK6812Side on a board to the library, where the list did not move
    to the footprint and nothing said which part it was for."""
    import copy

    from nicegui import ui as nicegui_ui

    from kicadsanity import ui_parts

    data = copy.deepcopy(SAMPLE)
    lib = data["libraries"][0]
    data["projects"][0]["components"] = [{
        "ref": "U1", "value": "W", "footprint": {"link": {"lib_id": "Parts:WIDGET_FP"}},
        "fields": {"mpn": "WIDGET-1", "manufacturer": "Acme", "lcsc": "C123456"}}]  # fmt: skip
    state = sanity_ui.State(data=data)
    dash = sanity_ui.Dashboard(state)
    dash.open_tab = lambda key: None
    dash.go_add_model(lib, "Parts:WIDGET_FP", "BlinkyBoard U1")
    job = state.parts[lib["path"]]
    assert job.fpid == "Parts:WIDGET_FP" and job.origin == "BlinkyBoard U1"
    assert state.filters["footprints:" + lib["path"]] == "WIDGET_FP"  # the list, filtered to it

    @nicegui_ui.page("/workspace")
    def page() -> None:
        ui_parts.ModelAdder(dash).panel(lib)

    await user.open("/workspace")
    await user.should_see("3D model for WIDGET_FP")
    await user.should_see("(from BlinkyBoard U1)")
    await user.should_see("WIDGET-1, Acme, LCSC C123456")
    await user.should_see("Get LCSC's model for C123456")
    await user.should_see("SnapMagic")
    await user.should_see("Use what I just downloaded")


async def test_a_scan_goes_on_when_the_tab_that_started_it_closes(user: User, monkeypatch) -> None:
    """2026-10-21: a second tab opened while the first one's full scan ran, the first one
    was closed, NiceGUI cancelled its task - and the dashboard's data became None
    ("TypeError: 'NoneType' object is not subscriptable"; nothing scanned again)."""
    import asyncio
    import time

    def slow_overview(*args, **kwargs):
        time.sleep(0.3)
        return {"libraries": [], "projects": []}

    monkeypatch.setattr(sanity_ui, "overview", slow_overview)
    monkeypatch.setattr(sanity_ui.config, "discover_projects", lambda cfg: [])
    state = sanity_ui.State()
    first_tab = asyncio.create_task(sanity_ui.Dashboard(state).rescan())
    await asyncio.sleep(0.05)
    assert state.busy
    first_tab.cancel()  # the tab that started it closes
    for _ in range(100):
        if not state.busy:
            break
        await asyncio.sleep(0.05)
    assert state.data == {"libraries": [], "projects": []} and state.error == ""
    assert state.version >= 2  # the other tabs see it and redraw


async def test_work_for_a_closed_tab_stops_instead_of_giving_none(user: User) -> None:
    import asyncio
    import time

    import pytest

    from kicadsanity import uitask

    assert await uitask.io_bound(lambda: None) is None  # the work's own None is passed on
    work = asyncio.create_task(uitask.io_bound(time.sleep, 0.3))
    await asyncio.sleep(0.05)
    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work


async def test_an_updated_kicadsanity_says_restart(user: User, monkeypatch) -> None:
    """2026-10-21: the Library tab's new Standard column was missing - 'kcs ui' had been
    started an hour before it was added."""
    state = sanity_ui.register(sanity_ui.State(data=SAMPLE))
    monkeypatch.setattr(sanity_ui, "CODE_STARTED", "what was running")
    await user.open("/")
    dashboard = sanity_ui.Dashboard(state)
    await dashboard.check_disk()
    assert state.code_changed
    await user.open("/")
    await user.should_see("KiCadSanity has been updated since this window was started")
