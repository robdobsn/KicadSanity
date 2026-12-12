"""Renaming a project: its files, its folder, the name inside them, KiCadSanity's records -
and undo puts every byte back."""

import json
from pathlib import Path

import pytest

from kicadsanity import config, outputs, rename_project, state, undo
from kicadsanity.fixes import GateError

OLD = "BackupProjects_someone_0_20261001"
SCH = f"""(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(uuid "6f0d4a2c-0000-4000-8000-000000000001")
	(paper "A4")
	(title_block
		(title "{OLD}")
	)
	(lib_symbols)
	(symbol
		(lib_id "Device:R")
		(at 10 10 0)
		(uuid "6f0d4a2c-0000-4000-8000-000000000002")
		(property "Reference" "R1"
			(at 10 10 0)
		)
		(instances
			(project "{OLD}"
				(path "/6f0d4a2c-0000-4000-8000-000000000001"
					(reference "R1")
					(unit 1)
				)
			)
		)
	)
	(sheet_instances
		(path "/"
			(page "1")
		)
	)
)
"""
PCB = f"""(kicad_pcb
	(version 20250114)
	(generator "pcbnew")
	(footprint "R_0603"
		(layer "F.Cu")
		(property "Reference" "R1"
			(at 0 0 0)
			(layer "F.SilkS")
		)
		(sheetname "/")
		(sheetfile "{OLD}.kicad_sch")
	)
)
"""


def _project(root: Path) -> Path:
    folder = root / "Downloads" / OLD
    backups = folder / f"{OLD}-backups"
    backups.mkdir(parents=True)
    (backups / f"{OLD}-2026-10-01_141707.zip").write_bytes(b"PK\x05\x06" + bytes(18))
    pro = folder / f"{OLD}.kicad_pro"
    meta = {"meta": {"filename": f"{OLD}.kicad_pro"}, "sheets": [["6f0d4a2c", "Root"]]}
    pro.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (folder / f"{OLD}.kicad_prl").write_text(
        json.dumps({"meta": {"filename": f"{OLD}.kicad_prl"}}), encoding="utf-8"
    )
    (folder / f"{OLD}.kicad_sch").write_bytes(SCH.replace("\n", "\r\n").encode())  # CRLF stays
    (folder / f"{OLD}.kicad_pcb").write_text(PCB, encoding="utf-8")
    return pro


def _snapshot(*folders: Path) -> dict[str, bytes]:
    return {str(f): f.read_bytes() for d in folders if d.exists() for f in d.rglob("*")
            if f.is_file()}  # fmt: skip


def test_rename_and_move_then_undo(tmp_path):
    pro = _project(tmp_path)
    cfg = config.load()
    cfg.projects = [pro]
    config.save(cfg)
    state.accept_decision(pro, "U1|footprint", "fine as it is")
    record = outputs.project_home(pro)
    (record / "r1").mkdir(parents=True)
    (record / "r1" / "outputs.json").write_text("{}", encoding="utf-8")
    boards = tmp_path / "boards"
    boards.mkdir()
    before = _snapshot(pro.parent, config.config_dir(), outputs.outputs_home())

    plan = rename_project.plan_rename(pro, "power-test", boards)
    assert plan.problems == []
    assert plan.new_pro == (boards / "power-test" / "power-test.kicad_pro").resolve()
    assert any("1 more time" in x and x.startswith(f"{OLD}.kicad_sch") for x in plan.left)
    assert (pro.is_file(), (boards / "power-test").exists()) == (True, False)  # nothing yet

    new = rename_project.apply_rename(plan)
    folder = new.parent
    assert not pro.parent.exists()
    assert sorted(f.name for f in folder.iterdir()) == [
        "power-test-backups", "power-test.kicad_pcb", "power-test.kicad_prl",
        "power-test.kicad_pro", "power-test.kicad_sch",
    ]  # fmt: skip
    assert (folder / "power-test-backups" / "power-test-2026-10-01_141707.zip").is_file()
    sch = (folder / "power-test.kicad_sch").read_bytes().decode()
    assert '(project "power-test"' in sch and "\r\n" in sch
    assert sch.count(OLD) == 1  # the title block: listed, not changed
    assert '(sheetfile "power-test.kicad_sch")' in (folder / "power-test.kicad_pcb").read_text()
    meta = json.loads((folder / "power-test.kicad_pro").read_text(encoding="utf-8"))["meta"]
    assert meta["filename"] == "power-test.kicad_pro"
    assert config.load().projects == [new]
    assert state.accepted_decisions(new) == {"U1|footprint": "fine as it is"}
    assert outputs.project_home(new).joinpath("r1", "outputs.json").is_file()

    assert undo.history()[0].label == f"rename project {OLD} -> power-test"
    change, problems = undo.undo_last()
    assert problems == []
    assert not folder.exists()
    assert _snapshot(pro.parent, config.config_dir(), outputs.outputs_home()) == before


def test_what_stands_in_the_way(tmp_path):
    pro = _project(tmp_path)
    plan = rename_project.plan_rename
    assert "cannot contain" in plan(pro, "a/b").problems[0]
    assert "Windows keeps" in plan(pro, "con").problems[0]
    assert "nothing would change" in plan(pro, OLD).problems[0]
    (tmp_path / "Downloads" / "taken").mkdir()
    assert "already exists" in plan(pro, "taken").problems[0]
    (pro.parent / "other.kicad_pro").write_text("{}", encoding="utf-8")
    assert "other projects too" in plan(pro, "fine").problems[0]
    assert plan(pro, "fine", rename_folder=False).problems == []  # its files only: no clash
    (pro.parent / "other.kicad_pro").unlink()
    (pro.parent / f"~{OLD}.kicad_sch.lck").write_text("", encoding="utf-8")
    assert "open in KiCad" in plan(pro, "fine").problems[0]


def test_files_only_and_a_change_of_case(tmp_path):
    pro = _project(tmp_path)
    plan = rename_project.plan_rename(pro, OLD.lower())
    assert plan.problems == []
    new = rename_project.apply_rename(plan)
    assert new.parent.name == OLD.lower() and new.name == f"{OLD.lower()}.kicad_pro"
    assert new.is_file()
    assert undo.undo_last()[1] == []
    assert sorted(p.name for p in (tmp_path / "Downloads").iterdir()) == [OLD]


def test_the_plan_is_refused_if_a_file_changed_since(tmp_path):
    pro = _project(tmp_path)
    plan = rename_project.plan_rename(pro, "power-test")
    sch = pro.with_suffix(".kicad_sch")
    sch.write_text(sch.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(GateError, match="changed since"):
        rename_project.apply_rename(plan)
    assert pro.is_file()
