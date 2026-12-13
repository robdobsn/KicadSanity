"""Fixers, exercised on the real EasyEDA-imported boards (temp copies, never the originals)."""

import subprocess
from pathlib import Path

import pytest

from kicadsanity import embed, fixes, kicadcli, kicadenv, sexpr
from kicadsanity.scan import scan_project

FAKE_STEP = b"ISO-10303-21;\nHEADER;\n" + bytes(range(256)) * 300 + b"END-ISO-10303-21;\n"


def fake_fetch(model_id: str) -> bytes:
    return FAKE_STEP + model_id.encode()  # distinct data per model id, no network


# the fake models have no geometry, so alignment is tested separately with the real ones;
# footprint swaps (slow: they run KiCad several times) have their own tests in test_swap.py
BASIC = [f for f in fixes.DEFAULT_FIXERS if f not in ("F-MODEL-ALIGN", "F-SWAP")]


def _git(path: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def _commit_all(path: Path) -> None:
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "T")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "as imported")


@pytest.fixture
def env():
    return kicadenv.discover()


def test_planning_writes_nothing(imported_boards, env):
    project = imported_boards["main"]
    before = {f.name: f.read_bytes() for f in project.iterdir()}
    plan = fixes.plan_project(project, env, BASIC, fetch=fake_fetch)
    assert {f.name: f.read_bytes() for f in project.iterdir()} == before
    assert plan.counts() == {
        "F-LINK": 17, "F-FPFIELD": 17, "F-ATTR": 17, "F-BOARDONLY": 4,
        "F-PASTE": 6,  # R1-R6: paste-layer zone removed, pads get paste again
        "F-PINTYPES": 14, "F-PWRFLAG": 3,  # no pin types at all; +3V3, VCC, GND
        "F-FIELDNAMES": 1,  # EasyEDA's 'Supplier Part' + 'Supplier' -> 'LCSC Part #'
        "F-HIDEVALUE": 1,  # U1's value printed on the silkscreen
    }  # fmt: skip
    assert sorted(p.suffix for p in plan.edits) == [".kicad_pcb", ".kicad_sch"]
    diff = plan.diff()
    assert '+\t\t(path "/' in diff
    assert len(diff) < 60_000  # the diff stays readable


def test_what_stops_a_write_and_what_does_not(imported_boards, env):
    """Only what would lose work stops a write. Whether files are committed does NOT (it used
    to: one change per commit, and changes could not build on each other) - every write keeps
    an undo copy instead."""
    from kicadsanity import undo

    project = imported_boards["main"]
    board = next(project.glob("*.kicad_pcb"))
    original = board.read_bytes()
    plan = fixes.plan_project(project, env, fixers=["F-LINK"])
    assert fixes.git_notes([board]) == [f"{board.name} is not in a git repository"]  # a note

    lock = fixes.lock_file(board)
    lock.write_text("{}")
    with pytest.raises(fixes.GateError, match="open in KiCad"):
        fixes.apply(plan)  # KiCad would write its own copy over the change
    lock.unlink()

    board.write_text(board.read_text(encoding="utf-8") + "\n(edited)", encoding="utf-8")
    with pytest.raises(fixes.GateError, match="has changed since this was worked out"):
        fixes.apply(plan)  # a stale preview must not overwrite newer work
    board.write_bytes(original)

    # not in git, never committed: written all the same - and a second change on top of it
    assert fixes.apply(plan, label="link the footprints") == [board]
    second = fixes.plan_project(project, env, fixers=["F-ATTR"])
    assert second.actions
    fixes.apply(second, label="set the footprint types")
    assert [c.label for c in undo.history()] == ["set the footprint types", "link the footprints"]

    # ... and taken back one at a time, newest first
    after_first = None
    change, problems = undo.undo_last()
    assert not problems and change.label == "set the footprint types"
    after_first = board.read_bytes()
    assert b'(path "/' in after_first  # the first change is still there
    change, problems = undo.undo_last()
    assert not problems and board.read_bytes() == original  # byte for byte as it was
    assert undo.undo_last() == (None, ["there is nothing to undo"])


def test_undo_will_not_wipe_out_work_done_since(imported_boards, env):
    from kicadsanity import undo

    project = imported_boards["main"]
    board = next(project.glob("*.kicad_pcb"))
    fixes.apply(fixes.plan_project(project, env, fixers=["F-LINK"]), label="links")
    board.write_text(board.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # KiCad saved
    kept = board.read_bytes()
    change, problems = undo.undo_last()
    assert "has been changed since" in problems[0] and board.read_bytes() == kept
    assert [c.label for c in undo.history()] == ["links"]  # still there, nothing half-done


def test_line_endings_are_not_a_change(tmp_path):
    """Seen for real: git on Windows turned a committed file's LF into CRLF, and the write was
    refused as 'changed on disk since the plan was made'."""
    target = tmp_path / "parts-provenance.toml"
    target.write_bytes(b'["a"]\r\nsource = "file"\r\n')
    plan = fixes.FixPlan(
        project="x", edits={target: ('["a"]\nsource = "file"\n', '["a"]\nsource = "new"\n')}
    )
    assert fixes.apply(plan) == [target]
    assert b"new" in target.read_bytes()


def test_fixing_the_main_board(imported_boards, env):
    project = imported_boards["main"]
    _commit_all(project)
    before = scan_project(project, env)
    plan = fixes.plan_project(project, env, BASIC, fetch=fake_fetch)
    assert plan.counts() == {
        "F-LINK": 17, "F-FPFIELD": 17, "F-BOARDONLY": 4, "F-ATTR": 17,
        "F-PASTE": 6,  # R1-R6: paste-layer zone removed, pads get paste again
        "F-PINTYPES": 14, "F-PWRFLAG": 3,
        "F-FIELDNAMES": 1,  # 'Supplier Part' + 'Supplier' -> 'LCSC Part #'
        "F-HIDEVALUE": 1,
        "F-GITIGNORE": 1,  # this copy is a git repository: KiCad's working files ignored
    }  # fmt: skip
    # a model belongs with its footprint in a library, never in the board (GUIDELINES section
    # 2): straight after the import the footprints are in no library, so the 17 wait
    assert [a.fixer for a in plan.skipped] == ["F-MODEL-FETCH"] * 17
    assert all("not in one of your libraries" in a.description for a in plan.skipped)

    fixes.apply(plan)
    after = scan_project(project, env)
    result = fixes.verify(before, after, plan)
    assert result["regressions"] == {}
    assert all(v["after"] == 0 for v in result["cleared"].values()), result["cleared"]
    assert result["ok"]
    assert after["sources"]["models"] == {"missing": 17, "exempt": 4}

    # a second plan finds nothing left to do (the models still wait for a library)
    again = fixes.plan_project(project, env, BASIC, fetch=fake_fetch)
    assert not again.actions and not again.edits
    assert [a.fixer for a in again.skipped] == ["F-MODEL-FETCH"] * 17

    # only the two project files changed (plus the repository's .gitignore, now carrying
    # KiCad's working files), and git can show / undo it
    changed = subprocess.run(["git", "-C", str(project), "status", "--porcelain"],
                             capture_output=True, text=True).stdout.split("\n")  # fmt: skip
    assert sorted(line[3:].strip('"')[-10:] for line in changed if line) == [
        ".gitignore", ".kicad_pcb", ".kicad_sch"
    ]  # fmt: skip


def test_kicad_agrees_the_board_is_fixed(imported_boards, env):
    """KiCad's own DRC schematic-parity check is the referee."""
    project = imported_boards["main"]
    _commit_all(project)
    board = next(project.glob("*.kicad_pcb"))
    parity_before = kicadcli.run_drc(env, board).parity_by_type
    assert parity_before["footprint_symbol_mismatch"] == 17

    fixes.apply(fixes.plan_project(project, env, BASIC, fetch=fake_fetch))
    parity_after = kicadcli.run_drc(env, board).parity_by_type
    assert "footprint_symbol_mismatch" not in parity_after  # every footprint matches its symbol
    assert "extra_footprint" not in parity_after
    assert "missing_footprint" not in parity_after


def _in_a_library(imported_boards, sandbox) -> tuple[Path, Path, kicadenv.KiCadEnv]:
    """The main board fixed and its parts promoted into the sandbox library, which links its
    models through its own path variable. The models are still missing."""
    from conftest import commit_all
    from kicadsanity import promote, register

    env, library = sandbox
    (library / "kicad-library.toml").write_text(
        'variable = "PARTS_LIB"\n[layout]\nsymbols = "PartsLib.kicad_symdir"\n'
        'footprints = "PartsLib.pretty"\n', encoding="utf-8")  # fmt: skip
    commit_all(library)
    project = imported_boards["main"]
    commit_all(project, "as imported")
    fixes.apply(fixes.plan_project(project, env, BASIC, fetch=fake_fetch))
    dest = promote.default_destination(library)
    register.apply_registration(register.plan_registration(env, dest))  # defines PARTS_LIB
    fixes.apply(promote.plan_promotion(project, env, dest))
    env = kicadenv.discover()
    return project, library, env


def test_models_are_fetched_into_the_library(imported_boards, sandbox, tmp_path):
    """The model goes into the footprint's library as a file, never into the board: the board
    and the library's footprint both link to it through the library's variable."""
    project, library, env = _in_a_library(imported_boards, sandbox)
    plan = fixes.plan_project(project, env, ["F-MODEL-FETCH"], fetch=fake_fetch)
    assert plan.counts() == {"F-MODEL-FETCH": 17} and not plan.skipped
    shapes = library / "PartsLib.3dshapes"
    assert {p.parent for p in plan.files} == {shapes}
    assert len(plan.files) == 6  # 17 placements, 6 different models: each stored once
    fixes.apply(plan)
    assert all(p.is_file() and p.read_bytes().startswith(FAKE_STEP) for p in plan.files)
    assert scan_project(project, env)["sources"]["models"] == {"library": 17, "exempt": 4}
    resistor = sexpr.load(library / "PartsLib.pretty" / "R0603.kicad_mod").root
    assert resistor.find("model").arg(0) == "${PARTS_LIB}/PartsLib.3dshapes/R0603.step"

    # KiCad loads the board and saves it again: the links survive and nothing is embedded
    board = next(project.glob("*.kicad_pcb"))
    resaved = tmp_path / "resaved.kicad_pcb"
    script = (
        "import wx; wx.Log.EnableLogging(False)\n"  # never let KiCad pop a blocking dialog
        "import pcbnew,sys; pcbnew.SaveBoard(sys.argv[2], pcbnew.LoadBoard(sys.argv[1]))"
    )
    subprocess.run([str(env.install.python), "-c", script, str(board), str(resaved)],
                   check=True, capture_output=True, timeout=300)  # fmt: skip
    root = sexpr.load(resaved).root
    assert not embed.read_embedded(root)
    models = [m.arg(0) for fp in root.find_all("footprint") for m in fp.find_all("model")]
    assert len(models) == 17
    assert all(m.startswith("${PARTS_LIB}/PartsLib.3dshapes/") for m in models)


def test_models_are_aligned_with_real_geometry(imported_boards, sandbox):
    """Real JLC models (from the local cache, else downloaded). Skipped when unavailable."""
    from kicadsanity import modelfetch

    project, _, env = _in_a_library(imported_boards, sandbox)
    try:
        fetched = fixes.plan_project(project, env, ["F-MODEL-FETCH"])
    except modelfetch.FetchError as e:  # pragma: no cover - offline and nothing cached
        pytest.skip(str(e))
    if fetched.skipped:
        pytest.skip("models could not be downloaded")
    fixes.apply(fetched)

    plan = fixes.plan_project(project, env, ["F-MODEL-ALIGN"])
    moved = {a.target: a.description for a in plan.actions if a.fixer == "F-MODEL-ALIGN"}
    assert set(moved) == {"CN1", "CN2", "CN3", "C1", "C2", "Q1", "Q2", "U2", "U3", "U4"}
    assert "(-1.5, -0.3574, 0.01)" in moved["CN1"]  # the connector's 1.5 mm error, corrected
    assert "(0, 0, 0.4)" in moved["C2"]  # capacitor lifted out of the board
    assert not plan.skipped

    fixes.apply(plan)
    again = fixes.plan_project(project, env, ["F-MODEL-ALIGN"])
    assert again.empty, [a.__dict__ for a in again.actions]  # aligning twice changes nothing
def test_what_a_preview_found_out_is_not_called_damage():
    """Seen for real: after a courtyard fix the card said 'GOT WORSE - P-FP-10: 0 -> 2'. The
    two findings were refusals the PREVIEW had remembered (it tried the standard footprint for
    two parts); the change had not touched them."""

    def scan(**counts):
        return {"summary": {"by_check": counts}}

    plan = fixes.FixPlan(project="x", actions=[fixes.Action("F-COURTYARD", "C2", "done")])
    result = fixes.verify(scan(**{"P-FP-13": 6}), scan(**{"P-FP-10": 2}), plan)
    assert result["ok"] and result["regressions"] == {}
    assert result["learned"] == {"P-FP-10": {"before": 0, "after": 2}}
    worse, learned = fixes.verify_lines(result)
    assert not worse and "not caused by this change" in learned[0]
    assert "Decisions tab" in learned[0]

    # a real rise is still called out - in words that say what it means and what to do
    result = fixes.verify(scan(**{"P-FP-13": 6}), scan(**{"P-FP-03": 4}), plan)
    assert not result["ok"]
    worse, _ = fixes.verify_lines(result)
    assert "4 new P-FP-03 finding(s) (0 before, 4 now)" in worse[0]
    assert "undo the change" in worse[0]

    # photogate 2026-10-17: F-STD changed a part number, and 'the parts changed since
    # RoHS was checked' appeared - that note follows from any change of parts and is not damage
    result = fixes.verify(scan(**{"P-STD-01": 1}), scan(**{"P-ROHS-04": 1}), plan)
    assert result["ok"] and result["regressions"] == {} and result["learned"] == {}


def test_only_a_new_error_holds_a_footprint_change_back_unless_asked():
    """What is an error is the project's own choice in KiCad (Violation Severity). Seen for
    real: a connector's standard footprint added silkscreen WARNINGS - that is shown to the
    person, and does not stop the change, unless they ask for warnings to count too."""
    board = sexpr.parse(
        '(kicad_pcb (footprint "X" (uuid "u-cn5") (property "Reference" "CN5")))'
    ).root

    def violation(severity: str) -> dict:
        return {
            "type": "silk_over_copper", "severity": severity,
            "description": "Silkscreen clipped by solder mask",
            "items": [{"uuid": "u-cn5", "description": "Arc of CN5 on B.Silkscreen"},
                      {"uuid": "u-tp4", "description": "Pad 1 of TP4"}],
        }  # fmt: skip

    warning, error = [violation("warning")], [violation("error")]
    assert fixes._blame_swaps([], warning, board, board, {"CN5"}) == {}
    assert "Silkscreen clipped" in fixes._blame_swaps([], error, board, board, {"CN5"})["CN5"]
    held = fixes._blame_swaps([], warning, board, board, {"CN5"}, warnings_too=True)
    assert "Silkscreen clipped" in held["CN5"]
    assert fixes._blame_swaps(warning, warning, board, board, {"CN5"}, warnings_too=True) == {}


def test_a_swap_that_tightens_a_known_clearance_is_blamed():
    """A clearance the board already broke counts against a swap that makes it tighter
    (seen: 0.154 -> 0.086 mm on R18, passed as 'no new violation')."""
    board = sexpr.parse(
        '(kicad_pcb (footprint "X" (uuid "u-r18") (property "Reference" "R18")))'
    ).root

    def clearance(actual: str) -> dict:
        return {
            "type": "clearance", "severity": "error",
            "description": f"Clearance violation (clearance 0.2000 mm; actual {actual} mm)",
            "items": [{"uuid": "u-r18", "description": "Pad 2 [+3V3] of R18 on F.Cu"},
                      {"uuid": "u-trk", "description": "Track [VBAT] on F.Cu"}],
        }  # fmt: skip

    was = [clearance("0.1538")]
    blamed = fixes._blame_swaps(was, [clearance("0.0855")], board, board, {"R18"})
    assert "actual 0.0855 mm" in blamed["R18"]
    assert fixes._blame_swaps(was, [clearance("0.1540")], board, board, {"R18"}) == {}
    assert fixes._blame_swaps(was, [clearance("0.1520")], board, board, {"R18"}) == {}  # rounding


def test_every_improvement_has_a_plain_name_and_a_reason():
    from kicadsanity import promote

    for fixer in set(fixes.DESCRIPTIONS) | set(promote.DESCRIPTIONS):
        title, why = fixes.improvement(fixer)
        assert title and why and not title.startswith("F-"), fixer
