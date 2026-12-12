"""kcs doctor and kcs setup: the KiCad setup check, its fingerprint, and the first-run
suggestions - all on a made-up KiCad configuration, never this computer's."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kicadsanity import config, doctor, kicadenv, outputs
from kicadsanity.kicadenv import KiCadEnv, KiCadInstall, PathVars

EXE = ".exe" if sys.platform == "win32" else ""


def _table(kind: str, rows: dict[str, str]) -> str:
    body = "".join(f'\t(lib (name "{n}") (type "KiCad") (uri "{u}") (options "") (descr ""))\n'
                   for n, u in rows.items())  # fmt: skip
    return f"({kind}_lib_table\n\t(version 7)\n{body})\n"


def _world(base: Path, *, sym_uri: str, variables: dict[str, str], manifest_var: str = "PARTS_LIB"):
    """A library 'parts-library' with a manifest, a KiCad config with one symbol and one
    footprint library row, and the given user path variables."""
    lib = base / "parts-library"
    (lib / "Parts.kicad_symdir").mkdir(parents=True)
    (lib / "Parts.pretty").mkdir()
    (lib / "kicad-library.toml").write_text(f'role = "base"\nvariable = "{manifest_var}"\n')
    cfg_dir = base / "kicad-config"
    cfg_dir.mkdir()
    (cfg_dir / "sym-lib-table").write_text(_table("sym", {"Parts": sym_uri}))
    (cfg_dir / "fp-lib-table").write_text(_table("fp", {"Parts": "${PARTS_LIB}/Parts.pretty"}))
    values = {k: v.replace("<lib>", str(lib)) for k, v in variables.items()}
    env = KiCadEnv(KiCadInstall("10.0", base / "nokicad"), cfg_dir,
                   PathVars(values, dict.fromkeys(values, "user")))  # fmt: skip
    return lib, env


def _checks(report: doctor.Report) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for f in report.findings:
        found.setdefault(f.check, []).append(f.status)
    return found


def test_a_tidy_setup_has_no_warnings(tmp_path):
    lib, env = _world(tmp_path, sym_uri="${PARTS_LIB}/Parts.kicad_symdir",
                      variables={"PARTS_LIB": "<lib>"})  # fmt: skip
    report = doctor.Report()
    doctor._check_variables(report, env, [lib])
    doctor._check_tables(report, env, [lib])
    assert report.worst == doctor.OK, [(f.check, f.title) for f in report.findings]


def test_two_names_for_one_folder_a_full_path_and_another_variable_are_found(tmp_path):
    full = (tmp_path / "parts-library" / "Parts.kicad_symdir").as_posix()
    lib, env = _world(tmp_path, sym_uri=full,
                      variables={"PARTS_LIB": "<lib>", "KICAD_LIB_1": "<lib>"})  # fmt: skip
    (env.config_dir / "fp-lib-table").write_text(
        _table("fp", {"Parts": "${KICAD_LIB_1}/Parts.pretty"}))
    report = doctor.Report()
    doctor._check_variables(report, env, [lib])
    doctor._check_tables(report, env, [lib])
    checks = _checks(report)
    assert checks["D-VAR-03"] == [doctor.WARN]  # PARTS_LIB and KICAD_LIB_1
    assert checks["D-TAB-02"] == [doctor.WARN]  # the symbol row by its full path
    assert checks["D-TAB-03"] == [doctor.WARN]  # the footprint row through KICAD_LIB_1
    fix = next(f.fix for f in report.findings if f.check == "D-TAB-02")
    assert '--to "${PARTS_LIB}/Parts.kicad_symdir"' in fix


def test_the_manifest_variable_missing_or_elsewhere_is_a_failure(tmp_path):
    lib, env = _world(tmp_path, sym_uri="${OTHER}/Parts.kicad_symdir",
                      variables={"OTHER": "<lib>"})  # fmt: skip
    report = doctor.Report()
    doctor._check_variables(report, env, [lib])
    doctor._check_tables(report, env, [lib])
    checks = _checks(report)
    assert checks["D-LIB-02"] == [doctor.FAIL]  # PARTS_LIB is not defined
    assert checks["D-TAB-01"].count(doctor.WARN) == 1  # the fp row cannot be found
    assert "kcs libvar" in next(f.fix for f in report.findings if f.check == "D-LIB-02")


def test_a_variable_to_a_missing_folder_and_a_trailing_separator(tmp_path):
    lib, env = _world(tmp_path, sym_uri="${PARTS_LIB}/Parts.kicad_symdir",
                      variables={"PARTS_LIB": "<lib>", "GONE": str(tmp_path / "gone"),
                                 "KICAD9_FOOTPRINT_DIR": str(tmp_path) + "/"})  # fmt: skip
    report = doctor.Report()
    doctor._check_variables(report, env, [lib])
    checks = _checks(report)
    assert checks["D-VAR-01"] == [doctor.WARN]
    assert checks["D-VAR-02"] == [doctor.INFO] and checks["D-VAR-05"] == [doctor.INFO]


def test_the_fingerprint_leaves_out_where_things_are(tmp_path):
    """Two computers with the same libraries, variables and rows in different folders: the
    same fingerprint. A row by full path counts by its form only."""
    reports = []
    for where in ("one", "two"):
        base = tmp_path / where
        base.mkdir()
        lib, env = _world(base, sym_uri=(base / "parts-library" / "Parts.kicad_symdir").as_posix(),
                          variables={"PARTS_LIB": "<lib>"})  # fmt: skip
        report = doctor.Report()
        doctor._check_variables(report, env, [lib])
        doctor._check_tables(report, env, [lib])
        reports.append(report)
    assert reports[0].fingerprint == reports[1].fingerprint
    assert "symbol Parts = (full path) -> lib:parts-library/Parts.kicad_symdir" in (
        reports[0].fingerprint_items)
    # ... and a different variable name is a different setup
    base = tmp_path / "three"
    base.mkdir()
    lib, env = _world(base, sym_uri="${PARTS_LIB}/Parts.kicad_symdir",
                      variables={"PARTS_LIB": "<lib>"})  # fmt: skip
    other = doctor.Report()
    doctor._check_variables(other, env, [lib])
    doctor._check_tables(other, env, [lib])
    assert other.fingerprint != reports[0].fingerprint


def test_fonts_the_boards_use_and_kicads_own_stroke_font(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text('(kicad_pcb (gr_text "x" (effects (font (face "Lato") (size 1 1))))'
                     ' (gr_text "y" (effects (font (face "KiCad Font")))))')  # fmt: skip
    assert doctor.faces_used([board]) == {"Lato": ["b.kicad_pcb"], "KiCad Font": ["b.kicad_pcb"]}
    assert doctor.font_installed("Lato", ["arial (truetype)", "lato bold (truetype)"])
    assert not doctor.font_installed("Lato", ["latoya (truetype)"])
    pro = tmp_path / "b.kicad_pro"
    pro.write_text("{}")
    report = doctor.Report()
    names = ["arial (truetype)"]
    original = doctor.installed_font_names
    try:
        doctor.installed_font_names = lambda: names
        doctor._check_fonts(report, [pro])
    finally:
        doctor.installed_font_names = original
    assert [f.title for f in report.findings] == ["Font 'Lato' is not installed"]
    assert report.fingerprint_items == ["font missing Lato"]


def _install(folder: Path) -> Path:
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / f"kicad-cli{EXE}").write_text("")
    return folder


def test_an_install_is_found_by_its_folder_its_bin_or_kicad_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(kicadenv, "build_version", lambda install: "10.0.8")
    root = _install(tmp_path / "10.0")
    for given in (root, root / "bin", root / "bin" / f"kicad-cli{EXE}"):
        install = kicadenv.install_at(given)
        assert install is not None and install.root == root and install.version == "10.0"
    assert kicadenv.install_at(tmp_path / "nothing") is None
    # a folder that does not say its version: kicad-cli is asked
    other = _install(tmp_path / "kicad-nightly")
    assert kicadenv.install_at(other).version == "10.0"


def test_a_macos_app_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(kicadenv, "build_version", lambda install: "10.0.2")
    app = tmp_path / "KiCad" / "KiCad.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "MacOS" / f"kicad-cli{EXE}").write_text("")
    for given in (app, tmp_path / "KiCad"):
        install = kicadenv.install_at(given)
        assert install.root == app and install.bin == app / "Contents" / "MacOS"
        assert install.share == app / "Contents" / "SharedSupport"
        assert install.python.name == "python3"


def test_the_kicad_to_use_can_be_named(tmp_path, monkeypatch):
    monkeypatch.setattr(kicadenv, "build_version", lambda install: "10.0.8")
    root = _install(tmp_path / "10.0")
    cfg = config.load()
    cfg.kicad_install = str(root)
    config.save(cfg)
    assert config.load().kicad_install == str(root)
    install, why = kicadenv.chosen_install()
    assert install.root == root and "settings" in why
    monkeypatch.setenv("KCS_KICAD", str(tmp_path / "nowhere"))
    install, why = kicadenv.chosen_install()
    assert install is None and "KCS_KICAD" in why


def test_setup_suggests_the_folders_kicad_knows(tmp_path):
    """Library folders from KiCad's own list (by their manifest, else their repository);
    project folders from the projects KiCad opened lately; neither KiCad's own nor what is
    listed already. With one library, it is every project folder's home."""
    lib, env = _world(tmp_path, sym_uri="${PARTS_LIB}/Parts.kicad_symdir",
                      variables={"PARTS_LIB": "<lib>"})  # fmt: skip
    boards = tmp_path / "boards"
    (boards / ".git").mkdir(parents=True)
    (boards / "a").mkdir()
    (boards / "a" / "a.kicad_pro").write_text("{}")
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "b.kicad_pro").write_text("{}")
    history = [str(boards / "a" / "a.kicad_pro"), str(loose / "b.kicad_pro"),
               str(tmp_path / "gone" / "c.kicad_pro")]  # fmt: skip
    (env.config_dir / "kicad.json").write_text(json.dumps({"system": {"file_history": history}}))
    cfg = config.LocalConfig(path=tmp_path / "kcs.toml")
    prop = doctor.proposals(env, cfg)
    assert prop.libraries == [lib.resolve()]
    assert prop.roots == [boards.resolve(), loose.resolve()]
    assert prop.homes == {boards.resolve(): lib.resolve(), loose.resolve(): lib.resolve()}
    doctor.apply_proposal(cfg, prop)
    again = config.load(cfg.path)
    assert again.libraries == [lib.resolve()] and len(again.roots) == 2
    assert doctor.proposals(env, again).empty  # nothing new the second time


def test_project_discovery_steps_over_an_entry_it_cannot_read(tmp_path, monkeypatch):
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "ok.kicad_pro").write_text("{}")
    (tmp_path / "bad").mkdir()
    real = Path.is_dir

    def is_dir(self):
        if self.name == "bad":
            raise OSError(1920, "The file cannot be accessed by the system")
        return real(self)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    found = config.discover_projects(config.LocalConfig(path=tmp_path / "x", roots=[tmp_path]))
    assert [p.name for p in found] == ["ok.kicad_pro"]


@pytest.mark.parametrize(("a", "b", "noted"), [("10.0.7", "10.0.8", True),
                                               ("10.0.8", "10.0.8", False), ("", "10.0.8", False)])
def test_outputs_from_different_kicad_releases_are_noted(tmp_path, a, b, noted):
    report = outputs.Report(outputs.Recording(tmp_path, kicad=a),
                            outputs.Recording(tmp_path, kicad=b))  # fmt: skip
    assert bool(report.kicad_note) is noted
    assert ("Note: A was exported by KiCad" in report.markdown()) is noted
