"""The library audit (independent before/after comparison) and the shared-branch guard."""

import subprocess

import pytest

from conftest import commit_all
from kicadsanity import audit, fixes, gitops, kicadenv, tidy
from test_tidy import library  # noqa: F401  (fixture)


@pytest.fixture
def env():
    return kicadenv.discover()


def _apply_all_steps(lib, env):
    for step in tidy.STEPS:
        fixes.apply(tidy.PLANNERS[step](lib, env))
        commit_all(lib)


def test_tidy_steps_change_no_pad_or_pin(library, env):  # noqa: F811
    base = subprocess.run(["git", "-C", str(library), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()  # fmt: skip
    _apply_all_steps(library, env)
    result = audit.audit_library(library, env, base)
    assert result.ok, result.changed + result.problems
    assert not result.removed and not result.changed  # upgraded in place, pads intact


def test_audit_reports_a_dropped_variant(library, env):  # noqa: F811
    stray = library / "SHARED.kicad_sym"
    stray.write_text(stray.read_text("utf-8").replace("(at 0 0 0)", "(at -5.08 2.54 0)"), "utf-8")
    commit_all(library)
    stray.unlink()
    result = audit.audit_library(library, env, "HEAD")
    assert result.ok and result.needs_decision
    assert len(result.variants_dropped) == 1 and "DRAWN" in result.variants_dropped[0]


def test_audit_catches_a_moved_pad_and_a_lost_part(library, env):  # noqa: F811
    mod = library / "Old.pretty" / "OLD_PART.kicad_mod"
    mod.write_text(mod.read_text(encoding="utf-8").replace("(at 1 0)", "(at 1.2 0)"), "utf-8")
    (library / "EXTRA.kicad_sym").unlink()
    result = audit.audit_library(library, env, "HEAD")
    assert not result.ok
    assert len(result.changed) == 1 and "OLD_PART" in result.changed[0]
    assert any("EXTRA" in row for row in result.removed)


def test_audit_catches_a_renumbered_pin(library, env):  # noqa: F811
    sym = library / "PartsLib.kicad_sym"
    sym.write_text(sym.read_text("utf-8").replace('(number "1")', '(number "2")', 1), "utf-8")
    result = audit.audit_library(library, env, "HEAD")
    assert [row for row in result.changed if "MAIN_PART" in row]


def test_shared_default_branch_only_when_there_is_a_remote(library, tmp_path):  # noqa: F811
    def git(*args):
        subprocess.run(["git", "-C", str(library), *args], capture_output=True, check=True)

    assert gitops.shared_default_branch(library) is None  # local-only: nobody else's business
    git("branch", "-M", "master")
    git("remote", "add", "origin", str(tmp_path / "elsewhere.git"))
    assert gitops.shared_default_branch(library) == "master"
    assert gitops.shared_default_branch(library / "New.pretty" / "X.kicad_mod") == "master"
    git("switch", "-c", "work")
    assert gitops.shared_default_branch(library) is None


def test_a_library_can_say_it_needs_no_review_branches(library, tmp_path):  # noqa: F811
    """2026-10-21: "nobody is using them but me. Just commit to main"."""
    from kicadsanity import manifest

    subprocess.run(["git", "-C", str(library), "remote", "add", "origin",
                    str(tmp_path / "elsewhere.git")], capture_output=True, check=True)  # fmt: skip
    branch = gitops.shared_default_branch(library)
    assert branch is not None
    (library / manifest.FILE).write_text('role = "base"\nreview_branches = false\n', "utf-8")
    assert gitops.shared_default_branch(library) is None
    assert gitops.shared_default_branch(library / "New.pretty" / "X.kicad_mod") is None
    kept = manifest.read(library)
    assert kept.review_branches is False
    assert "review_branches = false" in manifest.text(kept)  # the dashboard's rewrite keeps it
