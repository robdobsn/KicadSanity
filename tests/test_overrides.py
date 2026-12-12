"""A project's own version of a base-library part: override, keep the drift visible, fold
back or drop."""
# ruff: noqa: E501  (KiCad file literals are long)

import subprocess
from pathlib import Path

from kicadsanity import fixes, kicadenv, overrides, sexpr
from kicadsanity.kicadenv import LibRow, LibTables
from kicadsanity.project import read_project
from test_catalogue import footprint, symbol


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    env = kicadenv.discover()
    base = tmp_path / "Base"
    (base / "Base.pretty").mkdir(parents=True)
    (base / "Base.pretty" / "C_0603.kicad_mod").write_text(footprint(), encoding="utf-8")
    (base / "Base.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20251024) (generator "x") '
        + symbol("CAP", footprint="Base:C_0603")
        + ")",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(base), "init", "-q"], check=True)
    rows = (
        LibRow(
            "Base",
            "KiCad",
            str(base / "Base.kicad_sym"),
            base / "Base.kicad_sym",
            Path("t"),
            "global",
        ),
        LibRow(
            "Base", "KiCad", str(base / "Base.pretty"), base / "Base.pretty", Path("t"), "global"
        ),
    )
    real = env.global_tables()
    tables = LibTables(real.symbols | {"Base": rows[0]}, real.footprints | {"Base": rows[1]})
    monkeypatch.setattr(env, "global_tables", lambda: tables)

    def for_project(project_dir):
        # global rows (faked) overlaid by the project's own tables, as KiCad does
        from kicadsanity.kicadenv import load_lib_table

        merged = LibTables(dict(tables.symbols), dict(tables.footprints))
        for name, target in (
            ("sym-lib-table", merged.symbols),
            ("fp-lib-table", merged.footprints),
        ):
            for row in load_lib_table(
                project_dir / name, env.variables.with_project(project_dir), "project"
            ):
                target[row.nickname] = row
        return env.variables.with_project(project_dir), merged

    monkeypatch.setattr(env, "for_project", for_project)
    pro = tmp_path / "P" / "P.kicad_pro"
    pro.parent.mkdir()
    pro.write_text("{}", encoding="utf-8")
    pro.with_suffix(".kicad_sch").write_text(
        '(kicad_sch (version 20260306) (generator "x") (uuid "s") (lib_symbols '
        + symbol("Base:CAP", footprint="Base:C_0603")
        + ") "
        '(symbol (lib_id "Base:CAP") (at 0 0 0) (unit 1) (uuid "a") (property "Reference" "C1") (property "Value" "1u") (property "Footprint" "Base:C_0603"))'
        '(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    pro.with_suffix(".kicad_pcb").write_text(
        '(kicad_pcb (version 20260306) (generator "x") '
        '(footprint "Base:C_0603" (layer "F.Cu") (uuid "f1") (at 1 1) (property "Reference" "C1" (at 0 0 0)) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))))',
        encoding="utf-8",
    )
    return env, base, pro


def test_override_then_drift_then_fold_back(tmp_path, monkeypatch):
    env, base, pro = _setup(tmp_path, monkeypatch)
    plan = overrides.plan_override(env, pro, "symbol", "Base:CAP", why="needs a wider body")
    texts = [f"{a.target}: {a.description}" for a in plan.actions]
    assert "Base:CAP: copied from Base.kicad_sym into the project's P.kicad_sym" in texts
    assert "sym-lib-table: project library 'Local' registered in the project's own table" in texts
    assert "P: C1: now Local:CAP" in texts
    fixes.apply(plan, label="override CAP")
    project = read_project(pro)
    assert overrides.read_ledger(project)["Local:CAP"]["from"] == "Base:CAP"
    assert "${KIPRJMOD}/lib/P.kicad_sym" in (pro.parent / "sym-lib-table").read_text(
        encoding="utf-8"
    )
    sch = sexpr.load(pro.with_suffix(".kicad_sch")).root
    assert [s.get("lib_id") for s in sch.find_all("symbol") if s.prop("Reference") == "C1"] == [
        "Local:CAP"
    ]
    assert [s.arg(0) for s in sch.find("lib_symbols").find_all("symbol")] == ["Local:CAP"]

    # identical so far: the check says the override could be dropped
    issue = overrides.check_overrides(env, project)[0]
    assert (
        issue.check == "P-OVR-01"
        and "identical to it now" in issue.message
        and "(needs a wider body)" in issue.message
    )

    # the project edits its copy (a pin type); the base moves on too (a redraw) -> drift, WARNING
    local = pro.parent / "lib" / "P.kicad_sym"
    local.write_text(
        local.read_text(encoding="utf-8").replace(
            "(pin passive line (at 0 0 0)", "(pin input line (at 0 0 0)"
        ),
        encoding="utf-8",
    )
    (base / "Base.kicad_sym").write_text(
        (base / "Base.kicad_sym").read_text(encoding="utf-8").replace('(text "x"', '(text "y"'),
        encoding="utf-8",
    )
    issue = overrides.check_overrides(env, project)[0]
    assert (
        issue.severity == "warning"
        and "logical difference - pin 1: A passive here, A input there" in issue.message
    )
    assert "The BASE has changed since" in issue.message

    # fold back: the base takes the project's version, the project returns to the base
    plan = overrides.plan_fold_back(env, pro, "Local:CAP")
    texts = [f"{a.target}: {a.description}" for a in plan.actions]
    assert any(
        "Base.kicad_sym now holds this project's version (logical difference" in t for t in texts
    )
    assert "P: C1: back to Base:CAP" in texts
    fixes.apply(plan, label="fold back CAP")
    base_root = sexpr.load(base / "Base.kicad_sym").root
    cap = next(s for s in base_root.find_all("symbol") if s.arg(0) == "CAP")
    assert "(pin input line" in cap.dumps()
    assert overrides.read_ledger(read_project(pro)) == {}
    assert not [s for s in sexpr.load(local).root.find_all("symbol") if s.arg(0) == "CAP"]
    assert not overrides.check_overrides(env, read_project(pro))


def test_a_footprint_override_and_drop(tmp_path, monkeypatch):
    env, base, pro = _setup(tmp_path, monkeypatch)
    plan = overrides.plan_override(env, pro, "footprint", "Base:C_0603")
    assert (pro.parent / "lib" / "P.pretty" / "C_0603.kicad_mod") in plan.edits
    fixes.apply(plan, label="override C_0603")
    board = sexpr.load(pro.with_suffix(".kicad_pcb")).root
    assert board.find("footprint").arg(0) == "Local:C_0603"
    sch = sexpr.load(pro.with_suffix(".kicad_sch")).root
    assert all(
        s.prop("Footprint") == "Local:C_0603"
        for s in sch.walk()
        if s.head == "symbol" and s.prop("Footprint")
    )
    assert "${KIPRJMOD}/lib/P.pretty" in (pro.parent / "fp-lib-table").read_text(encoding="utf-8")
    plan = overrides.plan_drop(env, pro, "Local:C_0603")
    assert plan.deletes == [pro.parent / "lib" / "P.pretty" / "C_0603.kicad_mod"]
    assert "P: C1: back to Base:C_0603" in [f"{a.target}: {a.description}" for a in plan.actions]
    assert overrides.plan_override(env, pro, "footprint", "Local:C_0603").skipped
