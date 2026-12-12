"""Settings to another computer (2026-10-18: moving off a remote desktop): every path
moved from the old machine's folder to the new one, decisions and RoHS answers kept, KiCad's
library rows and path variables carried, secrets left behind."""
# ruff: noqa: E501

import json
from pathlib import Path

import pytest

from kicadsanity import config, rohs, state, transfer


def test_paths_move_in_every_spelling_and_only_whole_folders():
    old, new = "C:/Users/me/Documents/rdev", "D:/work/rdev"
    text = (
        '"C:/Users/me/Documents/rdev/Kicad-Libs"\n'
        '"C:\\\\Users\\\\me\\\\Documents\\\\rdev\\\\P2\\\\x.kicad_pro"\n'
        "C:\\Users\\me\\Documents\\rdev\\Lib\n"
        '"c:/users/me/documents/RDEV/Other"\n'
        '"C:/Users/me/Documents/rdev2/NotThis"\n'
    )
    out = transfer.remap_text(text, old, new)
    assert '"D:/work/rdev/Kicad-Libs"' in out
    assert '"D:\\\\work\\\\rdev\\\\P2\\\\x.kicad_pro"' in out
    assert "D:\\work\\rdev\\Lib" in out
    assert '"D:/work/rdev/Other"' in out  # Windows paths are case-blind
    assert "rdev2/NotThis" in out and "C:/Users/me/Documents/rdev2" in out  # not a prefix match
    assert transfer.common_folder([Path("C:/a/b/c"), Path("C:/a/b/d/e")]).endswith("/a/b")
    assert transfer.common_folder([Path("C:/x"), Path("C:/y")]) == ""  # only a drive in common


def _old_machine(root: Path) -> tuple[Path, Path]:
    libs, boards = root / "Kicad-Libs", root / "Boards"
    (libs / "Lib.pretty").mkdir(parents=True)
    pro = boards / "Blinky" / "Blinky.kicad_pro"
    pro.parent.mkdir(parents=True)
    pro.write_text("{}", encoding="utf-8")
    cfg = config.load()
    cfg.libraries = [libs]
    cfg.roots = [boards]
    cfg.homes = {boards.resolve(): libs}
    config.save(cfg)
    cfg.path.write_text(cfg.path.read_text(encoding="utf-8") + '\n[mouser]\napi_key = "SECRET"\n',
                        encoding="utf-8")  # fmt: skip
    state._save({"refused_swaps": {str(pro.resolve()): {"R1|x|y": "pads do not line up"}}})
    rohs.cache_home().mkdir(parents=True, exist_ok=True)
    (rohs.cache_home() / "C1.json").write_text('{"code": "C1"}', encoding="utf-8")
    report = rohs._report_file(pro)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text('{"parts": []}', encoding="utf-8")
    return libs, pro


def test_export_then_import_on_another_root(tmp_path, monkeypatch):
    old_root = tmp_path / "old" / "rdev"
    libs, pro = _old_machine(old_root)
    bundle = transfer.export(tmp_path / "kcs-settings.zip").file
    assert bundle.is_file()
    import zipfile

    with zipfile.ZipFile(bundle) as z:
        assert "SECRET" not in z.read(transfer.CONFIG_MEMBER).decode()  # the key stays behind
        manifest = json.loads(z.read(transfer.MANIFEST))
    assert manifest["base"] == transfer._norm(old_root.resolve())

    # the new machine: empty settings, the repositories cloned under another folder
    monkeypatch.setenv("KCS_CONFIG_HOME", str(tmp_path / "new-config"))
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "new-cache"))
    new_root = tmp_path / "new" / "work"
    (new_root / "Kicad-Libs").mkdir(parents=True)
    plan = transfer.plan_import(bundle, str(new_root))
    assert any("Boards" in m for m in plan.missing)  # not cloned yet: said, not an error
    transfer.apply_import(plan)

    cfg = config.load()
    assert [transfer._norm(p) for p in cfg.libraries] == [transfer._norm(new_root / "Kicad-Libs")]
    assert [transfer._norm(p) for p in cfg.roots] == [transfer._norm(new_root / "Boards")]
    new_pro = new_root / "Boards" / "Blinky" / "Blinky.kicad_pro"
    data = json.loads(state._path().read_text(encoding="utf-8"))
    (key,) = data["refused_swaps"]
    assert transfer._norm(key).lower() == transfer._norm(new_pro.resolve()).lower()
    assert (rohs.cache_home() / "C1.json").is_file()
    assert rohs._report_file(new_pro).is_file()  # filed under the new path's hash


def test_kicad_rows_and_variables_are_added_never_changed(tmp_path, monkeypatch):
    from kicadsanity import kicadenv

    try:
        version = kicadenv.discover().install.version
    except Exception:
        pytest.skip("no KiCad installed here")
    old_root = tmp_path / "old" / "rdev"
    libs, _ = _old_machine(old_root)
    kicad_old = tmp_path / "kicad-old" / version
    kicad_old.mkdir(parents=True)
    (kicad_old / "kicad_common.json").write_text(json.dumps(
        {"environment": {"vars": {"MYLIB": str(libs)}}}), encoding="utf-8")  # fmt: skip
    (kicad_old / "sym-lib-table").write_text("(sym_lib_table\n\t(version 7)\n)\n", encoding="utf-8")
    (kicad_old / "fp-lib-table").write_text(
        '(fp_lib_table\n\t(version 7)\n\t(lib (name "Lib") (type "KiCad") (uri "${MYLIB}/Lib.pretty") '
        '(options "") (descr ""))\n)\n', encoding="utf-8")  # fmt: skip
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(kicad_old.parent))
    bundle = transfer.export(tmp_path / "b.zip").file

    kicad_new = tmp_path / "kicad-new" / version
    kicad_new.mkdir(parents=True)
    (kicad_new / "kicad_common.json").write_text('{"environment": {"vars": null}}', encoding="utf-8")
    (kicad_new / "fp-lib-table").write_text("(fp_lib_table\n\t(version 7)\n)\n", encoding="utf-8")
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(kicad_new.parent))
    monkeypatch.setenv("KCS_CONFIG_HOME", str(tmp_path / "new-config"))
    new_root = tmp_path / "new" / "work"
    plan = transfer.plan_import(bundle, str(new_root), kicad=True)
    assert plan.kicad is not None and [r[1] for r in plan.kicad.rows] == ["Lib"]
    transfer.apply_import(plan)
    table = (kicad_new / "fp-lib-table").read_text(encoding="utf-8")
    assert '(name "Lib")' in table and "${MYLIB}/Lib.pretty" in table  # the variable kept
    variables = json.loads((kicad_new / "kicad_common.json").read_text())["environment"]["vars"]
    assert transfer._norm(variables["MYLIB"]) == transfer._norm(new_root / "Kicad-Libs")
    # a second import adds nothing: the row and the variable are there
    again = transfer.plan_import(bundle, str(new_root), kicad=True)
    assert not again.kicad.rows and not again.kicad.edits
