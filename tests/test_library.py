"""Library scanning and checks against a small synthetic library and a fake KiCad config."""

import subprocess

import pytest

from kicadsanity import config, embed, gitops, libchecks, sexpr
from kicadsanity.kicadenv import KiCadEnv, KiCadInstall, PathVars
from kicadsanity.library import scan_library


def _symbol(name: str, footprint: str, pins: int = 2, power: bool = False) -> str:
    pin_text = "".join(
        f'\t\t\t(pin passive line (at 0 {i} 0) (length 2.54) (name "{i}") (number "{i}"))\n'
        for i in range(1, pins + 1)
    )
    return (
        f'\t(symbol "{name}"\n'
        + ("\t\t(power)\n" if power else "")
        + f'\t\t(property "Reference" "U")\n\t\t(property "Value" "{name}")\n'
        f'\t\t(property "Footprint" "{footprint}")\n'
        f'\t\t(symbol "{name}_0_1"\n{pin_text}\t\t)\n\t)\n'
    )


def _footprint(name: str, model: str | None, pads: int = 2, attr: str = "smd") -> str:
    pad_text = "".join(f'\t(pad "{i}" smd rect (at {i} 0) (size 1 1))\n'
                       for i in range(1, pads + 1))  # fmt: skip
    model_text = f'\t(model "{model}")\n' if model else ""
    attr_text = f"\t(attr {attr})\n" if attr else ""
    return f'(footprint "{name}"\n\t(layer "F.Cu")\n{attr_text}{pad_text}{model_text})\n'


@pytest.fixture
def world(tmp_path):
    """A library folder plus a KiCad config that registers part of it."""
    lib = tmp_path / "mylib"
    (lib / "Parts.pretty").mkdir(parents=True)
    (lib / "Loose.pretty").mkdir()
    (lib / "models").mkdir()
    (lib / "models" / "used.step").write_text("x")
    (lib / "models" / "orphan.step").write_text("x")
    (lib / "Old.lib").write_text("EESchema-LIBRARY")

    (lib / "Parts.kicad_sym").write_text(
        "(kicad_symbol_lib\n\t(version 20251024)\n"
        + _symbol("GOOD", "Parts:FP_MODEL")
        + _symbol("UNREGISTERED_FP", "Loose:FP_LOOSE")
        + _symbol("NO_FP", "")
        + _symbol("FP_NO_MODEL", "")  # empty field, but a footprint of its own name is here
        + _symbol("BAD_FP", "Parts:DOES_NOT_EXIST")
        + _symbol("PWR", "", pins=1, power=True)
        + _symbol("STOCK_FP", "Resistor_SMD:R_0603")  # one of KiCad's own
        + _symbol("BARE_FP", "FP_MODEL")  # this library's, without its nickname
        + _symbol("OLD_NICK_FP", "Parts_Old:FP_MODEL")  # under a nickname KiCad lost
        + ")\n",
        encoding="utf-8",
    )
    stock = tmp_path / "stock" / "Resistor_SMD.pretty"
    stock.mkdir(parents=True)
    (stock / "R_0603.kicad_mod").write_text(_footprint("R_0603", None))
    (lib / "Parts.pretty" / "FP_MODEL.kicad_mod").write_text(
        _footprint("FP_MODEL", "${MYLIB}/models/used.step"), encoding="utf-8"
    )
    (lib / "Parts.pretty" / "FP_NO_MODEL.kicad_mod").write_text(_footprint("FP_NO_MODEL", None))
    (lib / "Parts.pretty" / "TestPoint_1mm.kicad_mod").write_text(
        _footprint("TestPoint_1mm", None, pads=1)
    )
    (lib / "Loose.pretty" / "FP_LOOSE.kicad_mod").write_text(
        _footprint("FP_LOOSE", "${UNDEFINED}/nowhere.step")
    )
    (lib / "Parts.pretty" / "FP_NO_TYPE.kicad_mod").write_text(
        _footprint("FP_NO_TYPE", "${MYLIB}/models/used.step", attr="")  # SMD / through-hole?
    )
    doc = sexpr.load(lib / "Parts.pretty" / "FP_NO_MODEL.kicad_mod")  # give one an embedded model
    embedded = lib / "Parts.pretty" / "FP_EMBEDDED.kicad_mod"
    doc.root.set_arg(0, "FP_EMBEDDED")
    embed.embed_model(doc.root, "fp_embedded.step", b"solid" * 50)
    sexpr.save(doc, embedded)

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "sym-lib-table").write_text(
        f'(sym_lib_table\n\t(lib (name "Parts") (type "KiCad") '
        f'(uri "{(lib / "Parts.kicad_sym").as_posix()}") (options "") (descr ""))\n)\n'
    )
    (cfg / "fp-lib-table").write_text(
        '(fp_lib_table\n\t(lib (name "Parts") (type "KiCad") '
        '(uri "${MYLIB}/Parts.pretty") (options "") (descr ""))\n'
        '\t(lib (name "Resistor_SMD") (type "KiCad") '
        '(uri "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty") (options "") (descr ""))\n)\n'
    )
    variables = PathVars(
        {"MYLIB": str(lib), "KICAD10_FOOTPRINT_DIR": str(stock.parent)},
        {"MYLIB": "user", "KICAD10_FOOTPRINT_DIR": "builtin"},
    )
    env = KiCadEnv(KiCadInstall("10.0", tmp_path / "nokicad"), cfg, variables)
    return lib, env


def test_scan_finds_sub_libraries_and_registration(world):
    lib_path, env = world
    lib = scan_library(lib_path, env)
    assert lib.present and not lib.has_manifest
    assert {s.path.name: s.nicknames for s in lib.symbol_libs} == {"Parts.kicad_sym": ["Parts"]}
    assert {f.path.name: f.nicknames for f in lib.footprint_libs} == {
        "Parts.pretty": ["Parts"],
        "Loose.pretty": [],
    }
    assert [p.name for p in lib.legacy_files] == ["Old.lib"]
    assert sorted(p.name for p in lib.model_files) == ["orphan.step", "used.step"]


def test_a_pin_with_no_pad_of_its_number(world):
    """robot-proto-a, 2026-11-15: EasyEDA's TF PUSH numbered its card-detect pin 9 where the
    footprint's pad is "CD"; KiCad's Update PCB from Schematic left the pad with no net."""
    lib_path, env = world
    file = lib_path / "Parts.kicad_sym"
    text = file.read_text(encoding="utf-8")
    file.write_text(text[: text.rindex(")")] + _symbol("MISNUMBERED", "Parts:FP_MODEL", pins=3)
                    + ")\n", encoding="utf-8")  # fmt: skip
    issues, _ = libchecks.check_library(scan_library(lib_path, env), env, gitops.status(lib_path))
    wrong = [i for i in issues if i.check == "L-SYM-09"]
    assert [i.target for i in wrong] == ["Parts:MISNUMBERED"]  # GOOD's two pins have pads
    assert wrong[0].message.startswith("pin 3 has no pad of that number on Parts:FP_MODEL")
    assert wrong[0].evidence == {"pins": ["3"]}


def test_checks_and_completeness(world):
    lib_path, env = world
    lib = scan_library(lib_path, env)
    issues, score = libchecks.check_library(lib, env, gitops.status(lib_path))
    found = {(i.check, i.target) for i in issues}

    assert ("L-SYM-02", "Parts:NO_FP") in found
    no_fp = next(i for i in issues if i.target == "Parts:NO_FP" and i.check == "L-SYM-02")
    assert no_fp.fixers == [] and "same name" not in no_fp.message
    # Kicad-Libs SK6812Side (2026-10-17): the field was never filled in, the footprint is there
    same = next(i for i in issues if i.target == "Parts:FP_NO_MODEL" and i.check == "L-SYM-02")
    assert same.fixers == ["F-FPFIELD"] and "'Parts:FP_NO_MODEL' is in this library" in same.message
    assert ("L-SYM-01", "Parts:BAD_FP") in found
    assert ("L-SYM-01", "Parts:UNREGISTERED_FP") in found  # exists on disk, unknown to KiCad
    assert not any(t == "Parts:PWR" for _, t in found)  # power symbols need no footprint
    # one of KiCad's own footprints resolves (every stock footprint was reported as not
    # resolving until 2026-10-17: 43 false warnings on one real library)
    assert not any(t == "Parts:STOCK_FP" for c, t in found if c not in ("L-SYM-07", "L-SYM-08"))
    assert not any(c == "L-SYM-09" for c, _ in found)  # every pin has its pad
    states ={i.target: i.evidence.get("state") for i in issues if i.check == "L-SYM-01"}
    assert states["Parts:BARE_FP"] == "bare" and states["Parts:OLD_NICK_FP"] == "renamed"
    bare = next(i for i in issues if i.target == "Parts:BARE_FP" and i.check == "L-SYM-01")
    assert "write it as 'Parts:FP_MODEL'" in bare.message and bare.fixers == ["F-FPFIELD"]
    assert ("L-FP-03", "Parts:FP_NO_MODEL") in found
    # works, but is not a file in the library's <Nick>.3dshapes linked through its own variable
    # (this library has no manifest, so no variable either) - GUIDELINES section 2
    assert ("L-FP-02", "Parts:FP_MODEL") in found
    assert ("L-FP-01", "Loose:FP_LOOSE") in found  # undefined variable
    assert not any(t == "Parts:TestPoint_1mm" and c == "L-FP-03" for c, t in found)  # exempt
    # an embedded model works too, but is copied into every board: a finding since 2026-10-27
    emb = next(i for i in issues if i.target == "Parts:FP_EMBEDDED" and i.check == "L-FP-02")
    assert emb.fixers == ["F-MODEL-LINK"] and "embedded" in emb.message
    assert ("L-FP-05", "Parts:FP_NO_TYPE") in found  # a board copy given a type would mismatch
    assert not any(c == "L-FP-05" and t != "Parts:FP_NO_TYPE" for c, t in found)
    assert ("L-REG-01", "Loose.pretty") in found
    assert ("L-ORPH-02", "models/orphan.step") in found
    assert ("L-LEG-01", "Old.lib") in found
    assert ("L-GIT-03", "mylib") in found  # not a repository -> fixes unavailable

    # 8 symbols need a footprint (power exempt), 2 resolve (one of them to a stock footprint)
    assert (score.symbols_total, score.symbols_with_footprint) == (8, 2)
    # 4 footprints need a model (test point exempt): external + embedded count, 2 do not
    assert (score.footprints_total, score.footprints_with_model) == (5, 3)


def test_library_footprint_fields_get_their_nickname(world):
    """F-FPFIELD on a library: a bare name and an old nickname become 'Parts:FP_MODEL'; a
    footprint in an unregistered folder is left alone (register it first)."""
    from kicadsanity import fixes

    lib_path, env = world
    lib = scan_library(lib_path, env)
    plan = fixes.plan_library_footprint_fields([lib_path / "Parts.kicad_sym"], lib, env)
    assert {(a.target, a.description) for a in plan.actions} == {
        ("BARE_FP", "Footprint FP_MODEL -> Parts:FP_MODEL"),
        ("OLD_NICK_FP", "Footprint Parts_Old:FP_MODEL -> Parts:FP_MODEL"),
        ("FP_NO_MODEL", "Footprint  -> Parts:FP_NO_MODEL"),  # empty, same-named footprint
    }
    assert not plan.skipped
    after = plan.edits[lib_path / "Parts.kicad_sym"][1]
    assert after.count('"Footprint" "Parts:FP_MODEL"') == 3  # GOOD, BARE_FP, OLD_NICK_FP
    assert '"Footprint" "Loose:FP_LOOSE"' in after  # unregistered: not this improvement's job


def test_missing_library_folder(tmp_path, world):
    _, env = world
    lib = scan_library(tmp_path / "nope", env)
    issues, _ = libchecks.check_library(lib, env, gitops.status(tmp_path / "nope"))
    assert [i.check for i in issues] == ["L-PRES-01"]


def _git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def test_git_status_lamps(tmp_path):
    assert gitops.status(tmp_path).lamp == gitops.GREY  # not a repo

    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True,
                   capture_output=True)  # fmt: skip
    subprocess.run(["git", "clone", str(origin), str(work)], check=True, capture_output=True)
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "T")
    (work / "a.txt").write_text("1")
    st = gitops.status(work)
    assert (st.has_commits, st.lamp, st.gate_open()) == (False, gitops.GREY, False)

    _git(work, "add", ".")
    _git(work, "commit", "-m", "one")
    _git(work, "push", "-u", "origin", "HEAD:main")
    st = gitops.status(work)
    assert (st.lamp, st.gate_open(), st.summary) == (gitops.GREEN, True, "up to date")
    assert st.label == f"{st.branch} · up to date" and st.branch

    (work / "a.txt").write_text("2")
    st = gitops.status(work)
    assert (st.lamp, st.gate_open(), st.modified) == (gitops.AMBER, False, ["a.txt"])

    _git(work, "commit", "-am", "two")
    assert gitops.status(work).ahead == 1
    _git(work, "push")
    _git(work, "reset", "--hard", "HEAD~1")
    st = gitops.status(work)
    assert (st.behind, st.lamp) == (1, gitops.RED)


def test_config_roundtrip_and_project_discovery(tmp_path):
    root = tmp_path / "boards"
    for rel in ("a/a.kicad_pro", "b/deep/b.kicad_pro", "a/.history/old.kicad_pro",
                "a/a-backups/x.kicad_pro"):  # fmt: skip
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}")
    cfg = config.load(tmp_path / "cfg" / config.LOCAL_FILE)
    assert cfg.add("roots", root) and not cfg.add("roots", root)
    cfg.add("libraries", tmp_path)
    cfg.add("hidden", root / "b/deep/b.kicad_pro")
    config.save(cfg)

    again = config.load(cfg.path)
    assert again.roots == [root.resolve()] and again.libraries == [tmp_path.resolve()]
    assert [p.name for p in config.discover_projects(again)] == ["a.kicad_pro"]
