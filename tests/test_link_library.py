"""3D models as files in the library, linked through its path variable - never embedded
(GUIDELINES section 2; L-STR-04 / L-FP-02 / F-MODEL-LINK, P-3D-09 / P-3D-10 / F-EMBED-PRUNE)."""
# ruff: noqa: E501

import json

from kicadsanity import (
    embed,
    fixes,
    kicadenv,
    library,
    manifest,
    project,
    register,
    sexpr,
    structure,
)
from kicadsanity.kicadenv import KiCadEnv, KiCadInstall, PathVars, resolve_model
from test_catalogue import footprint

STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
MODEL = '(model "{ref}" (offset (xyz 1 2 0.5)) (scale (xyz 1 1 1)) (rotate (xyz -90 0 0)))'


def _env_with(root, name="LIB_TEST"):
    env = kicadenv.discover()
    env.variables.values[name] = str(root)
    env.variables.sources[name] = "user"
    return env


def _write(path, name, ref=None, embedded=None):
    text = footprint(name=name, extra=MODEL.format(ref=ref) if ref else "")
    path.write_text(text, encoding="utf-8")
    if embedded is not None:
        doc = sexpr.load(path)
        embed.embed_model(doc.root, embedded[0], embedded[1])
        sexpr.save(doc, path)


def _library(tmp_path, variable="LIB_TEST"):
    root = tmp_path / "Lib"
    pretty, shapes = root / "P.pretty", root / "P.3dshapes"
    pretty.mkdir(parents=True)
    shapes.mkdir()
    m = manifest.Manifest(footprint_target="P.pretty", variable=variable)
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    (shapes / "cap.step").write_bytes(STEP)
    (shapes / "old.step").write_bytes(STEP + b"x")
    (pretty / "inside.step").write_bytes(STEP + b"y")  # left behind by a move
    _write(pretty / "C.kicad_mod", "C", (shapes / "cap.step").as_posix())  # absolute path
    _write(pretty / "D.kicad_mod", "D", "${KISYS3DMOD}/Old.3dshapes/old.wrl")  # dead, loose twin
    _write(pretty / "E.kicad_mod", "E", "${KISYS3DMOD}/Old.3dshapes/gone.wrl")  # nowhere
    _write(pretty / "F.kicad_mod", "F", "../Gone.pretty/inside.step")
    _write(pretty / "G.kicad_mod", "G", embedded=("emb.step", STEP + b"emb"))
    _write(pretty / "H.kicad_mod", "H", embedded=("cap.step", STEP + b"other"))  # same name
    _write(pretty / "K.kicad_mod", "K", "${LIB_TEST}/P.3dshapes/cap.step")  # already right
    return root


def test_every_model_becomes_a_linked_library_file(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = _library(tmp_path)
    env = _env_with(root)
    before = {(i.check, i.target): i for i in structure.check_structure(library.scan_library(root, env), env=env)}
    # E's model is nowhere (a missing model, L-FP-01): listing it would keep the step open for
    # ever (2026-10-01); K is linked already
    assert before[("L-STR-04", "P.pretty")].evidence["footprints"] == ["C", "D", "F", "G", "H"]
    assert "2 embedded" in before[("L-STR-04", "P.pretty")].message
    assert not {"L-STR-10", "L-STR-11"} & {c for c, _ in before}

    plan = fixes.plan_library_link(sorted((root / "P.pretty").glob("*.kicad_mod")), root, env)
    done = {a.target: a.description for a in plan.actions}
    link = "${LIB_TEST}/P.3dshapes/"
    assert done["C"].startswith(f"linked {link}cap.step")  # the same bytes: no new file
    assert done["D"].startswith(f"linked {link}old.step") and "a loose file of that name" in done["D"]
    assert done["F"].startswith(f"linked {link}inside.step")
    assert done["G"].startswith(f"linked {link}emb.step") and "(was embedded)" in done["G"]
    assert done["H"].startswith(f"linked {link}cap_2.step")  # another model of a taken name
    assert "K" not in done
    assert [s.target for s in plan.skipped] == ["E"] and "not there" in plan.skipped[0].description
    assert sorted(p.name for p in plan.files) == ["cap_2.step", "emb.step", "inside.step"]
    assert not plan.deletes  # loose files are never removed here

    fixes.apply(plan, label="link")
    shapes = root / "P.3dshapes"
    assert (shapes / "emb.step").read_bytes() == STEP + b"emb"
    assert (shapes / "cap_2.step").read_bytes() == STEP + b"other"
    assert (shapes / "cap.step").read_bytes() == STEP  # untouched
    c = sexpr.load(root / "P.pretty" / "C.kicad_mod").root
    assert c.find("model").arg(0) == f"{link}cap.step"
    assert c.find("model").find("offset").find("xyz").atoms() == ["1", "2", "0.5"]  # placement kept
    g = sexpr.load(root / "P.pretty" / "G.kicad_mod").root
    assert g.find("model").arg(0) == f"{link}emb.step"
    assert g.find("embedded_files") is None  # the data is gone from the footprint

    issues = {(i.check, i.target) for i in structure.check_structure(library.scan_library(root, env), env=env)}
    assert ("L-STR-04", "P.pretty") not in issues  # only E is left, and its model is nowhere


def test_a_model_keeps_its_own_name_when_a_copy_has_another(tmp_path, monkeypatch):
    """Shared.3dshapes held PCA9535CPW,112.STEP and PCA9535CPW_118.step, the same bytes:
    the footprint embedding PCA9535CPW_118.step was linked to the other name, and boards then
    saw a different model name from their copy (U18 on plant-growth, 2026-10-27)."""
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = tmp_path / "Lib"
    (root / "P.pretty").mkdir(parents=True)
    (root / "P.3dshapes").mkdir()
    m = manifest.Manifest(footprint_target="P.pretty", variable="LIB_TEST")
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    (root / "P.3dshapes" / "PCA,112.STEP").write_bytes(STEP)
    (root / "P.3dshapes" / "PCA_118.step").write_bytes(STEP)
    _write(root / "P.pretty" / "U.kicad_mod", "U", embedded=("PCA_118.step", STEP))
    env = _env_with(root)
    plan = fixes.plan_library_link([root / "P.pretty" / "U.kicad_mod"], root, env)
    assert plan.actions[0].description.startswith("linked ${LIB_TEST}/P.3dshapes/PCA_118.step")
    assert not plan.files


def test_no_variable_no_link(tmp_path, monkeypatch):
    """A library whose manifest names no variable, or one this computer has not defined:
    said once, and nothing is linked (a path would work on one computer only)."""
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    root = _library(tmp_path, variable="")
    env = kicadenv.discover()
    found = {i.check for i in structure.check_structure(library.scan_library(root, env), env=env)}
    assert "L-STR-10" in found
    plan = fixes.plan_library_link(sorted((root / "P.pretty").glob("*.kicad_mod")), root, env)
    assert plan.empty and "names no path variable" in plan.skipped[0].description

    m = manifest.read(root)
    m.variable = "LIB_NOT_DEFINED_HERE"
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    issues = structure.check_structure(library.scan_library(root, env), env=env)
    undefined = next(i for i in issues if i.check == "L-STR-11")
    assert "not defined" in undefined.message and undefined.fixers == ["F-LIBVAR"]
    plan = fixes.plan_library_link(sorted((root / "P.pretty").glob("*.kicad_mod")), root, env)
    assert plan.empty and "LIB_NOT_DEFINED_HERE" in plan.skipped[0].description


def test_a_model_reached_through_a_variable_classifies_by_how_it_is_reached(tmp_path):
    (tmp_path / "a.step").write_bytes(STEP)
    variables = PathVars({"MYLIB": str(tmp_path), "KICAD10_3DMODEL_DIR": str(tmp_path)},
                         {"MYLIB": "user", "KICAD10_3DMODEL_DIR": "builtin"}).with_project(tmp_path)  # fmt: skip
    kind = {ref: resolve_model(ref, variables, None, set()).kind for ref in (
        "${MYLIB}/a.step", "${KIPRJMOD}/a.step", (tmp_path / "a.step").as_posix(),
        "${KICAD10_3DMODEL_DIR}/a.step")}  # fmt: skip
    assert kind == {
        "${MYLIB}/a.step": "library",
        "${KIPRJMOD}/a.step": "external",  # works for this project's folder only
        (tmp_path / "a.step").as_posix(): "external",  # works on this computer only
        "${KICAD10_3DMODEL_DIR}/a.step": "stock",
    }


BOARD = '(kicad_pcb (version 20241229) (generator "x") {fps})'
FP = '(footprint "L:{n}" (layer "F.Cu") (uuid "{n}") (property "Reference" "{n}"))'


def test_a_board_keeps_no_model_data_nothing_uses(tmp_path):
    """KiCad keeps an embedded model on a board after the footprints stop using it, and saves
    it again every time (2026-10-27: a relinked board stayed 13.8 MB). P-3D-10 says so;
    F-EMBED-PRUNE drops it - and only it."""
    doc = sexpr.parse(BOARD.format(fps=FP.format(n="U1") + " " + FP.format(n="U2")))
    u1, u2 = doc.root.find_all("footprint")
    embed.embed_model(u1, "used.step", STEP + b"1", board=doc.root)
    embed.embed_model(u2, "gone.step", STEP + b"2", board=doc.root)
    u2.find("model").set_arg(0, "${LIB_TEST}/P.3dshapes/gone.step", quoted=True)  # refreshed
    board = project.board_from_root(doc.root, tmp_path / "b.kicad_pcb")
    assert board.unused_models == ["gone.step"]

    assert embed.prune_unused_models(doc.root) == ["gone.step"]
    assert [f.name for f in embed.read_embedded(doc.root)] == ["used.step"]
    assert u2.find("embedded_files") is None  # its stub went too
    assert [f.name for f in embed.read_embedded(u1)] == ["used.step"]  # still used: kept
    assert project.board_from_root(doc.root, tmp_path / "b.kicad_pcb").unused_models == []


def test_the_library_variable_is_defined_from_the_manifest(tmp_path):
    root = tmp_path / "shared-kicad-library"
    root.mkdir()
    assert manifest.variable_name(root) == "SHARED_LIB"
    m = manifest.Manifest(footprint_target="Shared.pretty", variable="SHARED_LIB")
    (root / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    assert manifest.read(root).variable == "SHARED_LIB"
    assert manifest.read(root).model_folder == "Shared.3dshapes"
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "kicad_common.json").write_text('{"environment": {"vars": {"KICAD_LIB_1": "x"}}}')
    env = KiCadEnv(KiCadInstall("10.0", tmp_path / "nokicad"),
                   cfg, PathVars({"KICAD_LIB_1": "x"}, {"KICAD_LIB_1": "user"}))  # fmt: skip
    plan = register.plan_variable(env, root)
    assert plan.variable == "SHARED_LIB" and not plan.problems
    after = json.loads(plan.edits[cfg / "kicad_common.json"][1])
    assert after["environment"]["vars"] == {"KICAD_LIB_1": "x", "SHARED_LIB": str(root)}

    # set in the computer's environment to somewhere else: KiCad takes that - said, not written
    env.variables.values["SHARED_LIB"], env.variables.sources["SHARED_LIB"] = "/else", "env"
    plan = register.plan_variable(env, root)
    assert not plan.edits and "environment" in plan.problems[0]
