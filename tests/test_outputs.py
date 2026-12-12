"""Fabrication outputs recorded and compared (PLAN-OUTPUTS G1). Needs kicad-cli and a real
board: the first one named in tests/fixtures.local.toml (skipped without it)."""

from pathlib import Path

import pytest

from conftest import commit_all
from kicadsanity import kicadenv, outputs, sexpr


@pytest.fixture
def board(imported_boards) -> Path:
    return next(next(iter(imported_boards.values())).glob("*.kicad_pro"))


@pytest.fixture(scope="module")
def env() -> kicadenv.KiCadEnv:
    return kicadenv.discover()


def _nudge_first_footprint(board: Path, dx: float = 0.1) -> str:
    doc = sexpr.load(board)
    fp = doc.root.find_all("footprint")[0]
    at = fp.find("at")
    at.set_arg(0, f"{float(at.arg(0)) + dx:.4f}".rstrip("0").rstrip("."))
    board.write_text(doc.dumps(), encoding="utf-8")
    return fp.find("property").arg(1) if fp.find("property") else "?"


def test_recording_twice_compares_as_all_the_same(board, env):
    """The normalisation must cover every dated / path line KiCad writes; if a KiCad version
    adds another, this is the test that says so."""
    a = outputs.record(board, env, "first", "test")
    b = outputs.record(board, env, "second", "test")
    assert not a.problems, a.problems
    assert len(a.files) > 15 and a.seconds > 0 and a.kicad and a.when
    kinds = {outputs.kind_of(f) for f in a.files}
    assert {"gerber", "gbrjob", "drill", "position", "bom", "netlist", "ipcd356", "stats",
            "svg"} <= kinds  # fmt: skip
    report = outputs.compare(a, b)
    assert report.all_same, [f.path for f in report.changed]
    assert report.summary.endswith("all the same")
    # no .kicad_prl left behind, and the project untouched
    assert not board.with_suffix(".kicad_prl").exists()
    assert [r.stamp for r in outputs.recordings(board)] == [b.stamp, a.stamp]


def test_a_moved_footprint_changes_exactly_the_layers_it_is_on(board, env):
    before = outputs.record(board, env, "before", "test")
    _nudge_first_footprint(board.with_suffix(".kicad_pcb"))
    after = outputs.record(board, env, "after", "test")
    report = outputs.compare(before, after)
    changed = {f.path for f in report.changed}
    assert "pos.csv" in changed
    assert any(outputs.kind_of(p) == "gerber" for p in changed)
    untouched = {f.path for f in report.outputs if f.status == "same"}
    assert "bom.csv" in untouched and "netlist.kicad_net" in untouched
    assert all(outputs.kind_of(p) != "drill" for p in changed)  # SMD part: no holes moved
    assert "changed" in report.summary and "pos.csv" in report.summary
    # and each changed file says what changed, in its own terms (G2)
    by_path = {f.path: f for f in report.changed}
    assert any("moved 0.1 mm" in d for d in by_path["pos.csv"].details), by_path["pos.csv"].details
    gerber_details = [d for p, f in by_path.items() if f.kind == "gerber" for d in f.details]
    assert any("moved 0.1 mm" in d for d in gerber_details), gerber_details
    assert "moved 0.1 mm" in report.markdown()
    assert "CHANGED" in report.markdown()
    # pictures are shown, not counted
    assert all(f.kind != "svg" for f in report.outputs)


def test_find_prune_and_pin(board, env):
    first = outputs.record(board, env, "keep-me", "test")
    outputs.pin(first)
    outputs.record(board, env, "", "test")
    third = outputs.record(board, env, "third", "test")
    assert outputs.find(board, "latest").stamp == third.stamp
    assert outputs.find(board, "previous").label == ""
    assert outputs.find(board, "keep-me").stamp == first.stamp
    assert outputs.find(board, third.stamp[:15]).stamp == third.stamp
    dropped = outputs.prune(board, keep=1)
    left = outputs.recordings(board)
    assert [r.label for r in dropped] == [""]  # oldest unpinned goes, pinned stays
    assert {r.label for r in left} == {"keep-me", "third"}
    outputs.forget(third)
    assert [r.label for r in outputs.recordings(board)] == ["keep-me"]


def test_recording_from_a_git_commit_matches_the_working_tree_at_that_commit(board, env):
    commit_all(board.parent, "as committed")
    committed = outputs.record(board, env, "tree", "test")
    _nudge_first_footprint(board.with_suffix(".kicad_pcb"))
    from_git = outputs.record_from_git(board, env, "HEAD")
    assert from_git.why == "git HEAD" and from_git.pro == str(board)
    assert from_git.folder.parent == committed.folder.parent
    assert outputs.compare(committed, from_git).all_same
    now = outputs.record(board, env, "moved", "test")
    assert not outputs.compare(from_git, now).all_same
    assert now.dirty and now.commit == committed.commit
