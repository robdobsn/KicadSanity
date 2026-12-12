"""Real boards of your own, read at a pinned commit (tests/fixtures.local.toml; skipped without
it). What must hold for any board: the scan runs and is repeatable, KiCad's rules leave the
project untouched, and every file is written back byte for byte. Exact numbers per board are
optional and live in the same local file ([real_boards.expect.<name>]).
"""

from collections import Counter

import pytest

from conftest import _real_boards_config
from kicadsanity import sexpr
from kicadsanity.scan import scan_project


def _snapshot(project):
    return {f.name: (f.stat().st_size, f.read_bytes()) for f in project.iterdir() if f.is_file()}


def test_every_board_scans_the_same_twice(imported_boards):
    for name, project in imported_boards.items():
        first = scan_project(project)
        assert not first["needs_upgrade"], f"{name}: not a KiCad 10 project"
        for issue in first["issues"]:
            assert issue["check"][:2] in ("P-", "L-"), (name, issue["check"])
            assert issue["severity"] in ("error", "warning", "info", "waived"), (name, issue)
            assert issue["target"] and issue["message"], (name, issue)
        second = scan_project(project)
        assert second["issues"] == first["issues"], f"{name}: a second scan differs"


def test_kicad_rules_run_and_leave_the_project_untouched(imported_boards):
    for name, project in imported_boards.items():
        before = _snapshot(project)
        result = scan_project(project, rules=True)
        assert _snapshot(project) == before, f"{name}: kicad-cli created or changed a file"
        assert result["erc"]["ok"], (name, result["erc"]["error"])
        if "drc" in result:  # a schematic-only project has no board
            assert result["drc"]["ok"], (name, result["drc"]["error"])


def test_every_file_is_written_back_byte_for_byte(imported_boards):
    for project in imported_boards.values():
        for f in project.glob("*.kicad_*"):
            if f.suffix in (".kicad_sch", ".kicad_pcb"):
                with open(f, encoding="utf-8", newline="") as fh:
                    text = fh.read()
                assert sexpr.parse(text).dumps() == text, f.name


def test_the_findings_you_expect(imported_boards):
    expected = (_real_boards_config() or {}).get("expect", {})
    if not expected:
        pytest.skip("no [real_boards.expect.<name>] in tests/fixtures.local.toml")
    for name, counts in expected.items():
        found = Counter(i["check"] for i in scan_project(imported_boards[name])["issues"])
        assert {check: found[check] for check in counts} == counts, name
