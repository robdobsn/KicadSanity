"""Split: a one-file symbol library -> .kicad_symdir, with KiCad's own converter."""
# ruff: noqa: E501

import subprocess

from kicadsanity import fixes, libops, sexpr, structure
from kicadsanity.library import scan_library
from test_libops import _setup


def test_split_converts_checks_and_repoints_the_nickname(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    # deleting the old file is git-gated: the library must be a repo with it committed
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.email=t@x", "-c", "user.name=t", "commit", "-qm", "base"],
    ):
        subprocess.run(["git", "-C", str(a), *args], check=True, capture_output=True)
    # the registered table row for "A" must be in a real table file for the repoint
    table = tmp_path / "kicad" / "sym-lib-table"
    table.write_text(
        "(sym_lib_table (version 7)\n"
        f'\t(lib (name "A") (type "KiCad") (uri "{(a / "A.kicad_sym").as_posix()}") (options "") (descr ""))\n)\n',
        encoding="utf-8",
    )
    from kicadsanity.kicadenv import LibRow

    rows = env.global_tables()
    rows.symbols["A"] = LibRow(
        "A", "KiCad", (a / "A.kicad_sym").as_posix(), a / "A.kicad_sym", table, "global"
    )
    plan, tp = libops.plan_split(cat, env, a / "A.kicad_sym", a)
    texts = [f"{x.target}: {x.description}" for x in plan.actions]
    assert any(
        "2 symbols -> 2 files in A.kicad_symdir, every one checked unchanged" in t for t in texts
    )
    assert sorted(p.name for p in plan.edits) == ["CAP.kicad_sym", "RES.kicad_sym"]
    assert plan.deletes == [a / "A.kicad_sym"]
    assert tp is not None and tp.ok and tp.notes[0].endswith("A.kicad_symdir in sym-lib-table")

    fixes.apply(plan, label="split A")
    libops.apply_table(tp)
    assert not (a / "A.kicad_sym").exists()
    assert sorted(p.name for p in (a / "A.kicad_symdir").glob("*")) == [
        "CAP.kicad_sym",
        "RES.kicad_sym",
    ]
    assert "A.kicad_symdir" in table.read_text(encoding="utf-8")
    # KiCad's converter wrote it: a one-symbol library file per symbol
    cap = sexpr.load(a / "A.kicad_symdir" / "CAP.kicad_sym").root
    assert [s.arg(0) for s in cap.find_all("symbol")] == ["CAP"]
    # the scanner now sees one folder-style library, and split is not offered again
    lib = scan_library(a, env)
    assert [(s.path.name, s.folder_style, len(s.symbols)) for s in lib.symbol_libs] == [
        ("A.kicad_symdir", True, 2)
    ]
    assert not [i for i in structure.check_structure(lib) if i.check == "L-STR-02"]
    again, _ = libops.plan_split(cat, env, a / "A.kicad_symdir", a)
    assert again.skipped


def test_a_plain_folder_is_rehomed_into_a_symdir(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    plain = a / "Plain"
    plain.mkdir()
    (plain / "ODD.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") (symbol "ODD" (property "Reference" "U") (symbol "ODD_1_1" (pin passive line (at 0 0 0) (length 2.54) (name "A") (number "1")))))',
        encoding="utf-8",
    )
    plan, tp = libops.plan_split(cat, env, plain, a)
    assert list(plan.edits) == [a / "Plain.kicad_symdir" / "ODD.kicad_sym"]
    assert plan.deletes == [plain / "ODD.kicad_sym"]
    assert tp is None and any("not registered" in s.description for s in plan.skipped)


def test_consolidate_moves_a_symbol_into_a_symdir(tmp_path, monkeypatch):
    env, cat, a, b, pro = _setup(tmp_path, monkeypatch)
    dest = b / "B.kicad_symdir"
    dest.mkdir()
    from kicadsanity.kicadenv import LibRow

    env.global_tables().symbols["B"] = LibRow(
        "B", "KiCad", str(dest), dest, tmp_path / "t", "global"
    )
    res = next(e for e in cat.entities if e.kind == "symbol" and e.name == "RES")
    plan = libops.plan_consolidate(cat, env, [res], dest)
    assert (dest / "RES.kicad_sym") in plan.edits
    assert "RES: RES.kicad_sym written in B.kicad_symdir" in [
        f"{x.target}: {x.description}" for x in plan.actions
    ]
    text = plan.edits[dest / "RES.kicad_sym"][1]
    root = sexpr.parse(text).root
    assert root.head == "kicad_symbol_lib" and [s.arg(0) for s in root.find_all("symbol")] == [
        "RES"
    ]
