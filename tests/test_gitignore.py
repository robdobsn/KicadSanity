"""KiCad's working files (.history/, <project>-backups/, .kicad_prl, fp-info-cache) belong
in every project repository's .gitignore: the check and the improvement."""

from pathlib import Path

from conftest import commit_all
from kicadsanity import fixes, gitops

ALL = [".history/", "*-backups/", "*.kicad_prl", "fp-info-cache"]


def test_missing_lines_are_found_and_added(tmp_path: Path):
    repo = tmp_path / "board"
    repo.mkdir()
    (repo / "board.kicad_pro").write_text("{}")
    commit_all(repo)
    assert gitops.kicad_ignore_missing(repo) == ALL

    plan = fixes.plan_gitignore(repo)
    assert [a.description for a in plan.actions] == ["added " + ", ".join(ALL)]
    fixes.apply(plan, undo_is_enough=True)
    text = (repo / ".gitignore").read_text(encoding="utf-8")
    assert text == "# KiCad's own working files (KiCadSanity)\n" + "\n".join(ALL) + "\n"
    assert gitops.kicad_ignore_missing(repo) == []
    assert fixes.plan_gitignore(repo).empty  # nothing left to add


def test_existing_lines_are_kept_and_counted_however_they_are_spelt(tmp_path: Path):
    repo = tmp_path / "board"
    repo.mkdir()
    (repo / ".gitignore").write_text("*.bak\n.history\n*.kicad_prl\n", encoding="utf-8")
    assert gitops.kicad_ignore_missing(repo) == ["*-backups/", "fp-info-cache"]
    fixes.apply(fixes.plan_gitignore(repo), undo_is_enough=True)
    assert (repo / ".gitignore").read_text(encoding="utf-8") == (
        "*.bak\n.history\n*.kicad_prl\n\n# KiCad's own working files (KiCadSanity)\n"
        "*-backups/\nfp-info-cache\n"
    )


def test_committed_working_files_are_seen(tmp_path: Path):
    repo = tmp_path / "board"
    (repo / "board-backups").mkdir(parents=True)
    (repo / "board-backups" / "board-2026-10-17.zip").write_bytes(b"PK")
    (repo / "board.kicad_prl").write_text("{}")
    commit_all(repo)
    assert gitops.tracked_paths(repo, ".history", "*-backups/*", "*.kicad_prl") == [
        "board-backups/board-2026-10-17.zip",
        "board.kicad_prl",
    ]
