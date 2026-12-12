"""Standard parts (PLAN-STANDARDS S1): the list read and merged, values compared, a placed
part judged."""

from pathlib import Path
from types import SimpleNamespace

from kicadsanity import fixes, sexpr, standards
from kicadsanity.standards import NON_STANDARD, OTHER, RETIRED, SPECIAL, STANDARD

LIB_A = """
[[standard]]
kind = "C"
package = "0603"
value = "100nF"
mpn = "CL10B104KB8NNNC"
lcsc = "C1591"
footprint = "Capacitor_SMD:C_0603_1608Metric"
since = 2026-10-07
previous = [{ mpn = "CL10B104KO8NNNC", lcsc = "C66501", until = 2026-10-07 }]

[[standard]]
kind = "R"
package = "0603"
value = "10k"
mpn = "RC0603FR-0710KL"
lcsc = "C98220"
footprint = "Resistor_SMD:R_0603_1608Metric"

[[standard]]
kind = "R"
package = "0603"
value = "2.2k"
mpn = "RC0603FR-072K2L"
lcsc = "C114662"

[[standard]]
kind = "U"
role = "LDO 3.3V"
mpn = "AP2112K-3.3TRG1"
aliases = ["AP2112K-3.3"]
lcsc = "C51118"

[[retired]]
kind = "R"
package = "0603"
value = "10k"
mpn = "0603WAF1002T5E"
lcsc = "C25804"
retired = 2026-10-07
retired_reason = "no RoHS certificate"
successor = "RC0603FR-0710KL"

[values]
same = [["10nF", "0.01uF"], ["10k", "10K", "10kΩ"]]
"""

LIB_B = """
[[standard]]
kind = "R"
package = "0603"
value = "22k"
mpn = "RC0603FR-0722KL"
lcsc = "C114065"

[[standard]]
kind = "R"
package = "0603"
value = "10K"
mpn = "0603WAF1002T5E"
lcsc = "C25804"
"""


def _library_symbol(
    name: str, footprint: str, marked: bool = False, pin_x: float = 3.81, mpn: str = ""
) -> str:
    """A one-symbol library file as KiCad writes it, with the mark on or off."""
    std = (
        '\t\t(property "Standard" "yes" (at 0 0 0))\n\t\t(property "ki_keywords" "standard")\n'
        if marked
        else ""
    )
    desc = ("[STD] " if marked else "") + "a part"
    return (
        '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "test")\n'
        f'\t(symbol "{name}"\n'
        '\t\t(property "Reference" "R" (at 0 0 0))\n'
        f'\t\t(property "Value" "{name}" (at 0 0 0))\n'
        f'\t\t(property "Footprint" "{footprint}" (at 0 0 0))\n'
        '\t\t(property "Datasheet" "" (at 0 0 0))\n'
        f'\t\t(property "Description" "{desc}" (at 0 0 0))\n'
        f'\t\t(property "Manufacturer Part" "{mpn or name}" (at 0 0 0))\n'
        + std
        + f'\t\t(symbol "{name}_0_1"\n'
        f'\t\t\t(pin passive line (at -{pin_x} 0 0) (length 1.27) (name "~") (number "1"))\n'
        f'\t\t\t(pin passive line (at {pin_x} 0 180) (length 1.27) (name "~") (number "2"))\n'
        "\t\t)\n\t)\n)\n"
    )


def test_library_checks_on_the_list_and_its_symbols(tmp_path: Path):
    """L-STD-01..07: every standard is a sound library part before any board is moved to it."""
    from kicadsanity.kicadenv import LibRow, LibTables

    a, b = _libs(tmp_path)
    symdir = a / "A.kicad_symdir"
    for stub in symdir.glob("*.kicad_sym"):  # the fixture's empty placeholders
        stub.unlink()
    stock = tmp_path / "stock" / "Resistor_SMD.pretty"
    stock.mkdir(parents=True)
    (stock / "R_0603_1608Metric.kicad_mod").write_text('(footprint "R_0603_1608Metric")')
    mine = a / "A.pretty"
    mine.mkdir()
    (mine / "NoModel.kicad_mod").write_text('(footprint "NoModel" (pad "1" smd rect))')
    # the 10k standard: marked and right, but drawn with its pins closer together than the
    # part it replaced (the retired 0603WAF1002T5E names it as successor)
    (symdir / "RC0603FR-0710KL.kicad_sym").write_text(
        _library_symbol("RC0603FR-0710KL", "Resistor_SMD:R_0603_1608Metric", marked=True)
    )
    (symdir / "0603WAF1002T5E.kicad_sym").write_text(
        _library_symbol("0603WAF1002T5E", "Resistor_SMD:R_0603_1608Metric", pin_x=5.08)
    )
    # the 2.2k standard: unmarked, on a footprint KiCad does not have
    (symdir / "RC0603FR-072K2L.kicad_sym").write_text(
        _library_symbol("RC0603FR-072K2L", "Nope:Gone")
    )
    # the LDO standard: marked, on this library's own footprint, which has no model
    (symdir / "AP2112K-3.3TRG1.kicad_sym").write_text(
        _library_symbol("AP2112K-3.3TRG1", "A:NoModel", marked=True)
    )
    # a symbol wearing the mark that no list names
    (symdir / "OLDPART.kicad_sym").write_text(_library_symbol("OLDPART", "A:NoModel", marked=True))
    stock_uri = "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty"
    tables = LibTables(
        {},
        {
            "Resistor_SMD": LibRow("Resistor_SMD", "KiCad", stock_uri, stock, tmp_path, "global"),
            "A": LibRow("A", "KiCad", "${X}/A.pretty", mine, tmp_path, "global"),
        },
    )
    merged = standards.merge([a, b])
    found = standards.library_issues(a, merged, [a, b], tables)
    got = {(i.check, i.target) for i in found}
    assert ("L-STD-01", "CL10B104KB8NNNC") in got  # no symbol anywhere
    assert ("L-STD-02", "A.kicad_symdir:RC0603FR-072K2L") in got  # not marked
    assert ("L-STD-03", "A.kicad_symdir:RC0603FR-072K2L") in got  # Nope:Gone
    assert ("L-STD-04", "A.kicad_symdir:RC0603FR-0710KL") in got  # pins moved vs predecessor
    assert ("L-STD-05", "A.kicad_symdir:OLDPART") in got  # marked, on no list
    assert ("L-STD-06", "A.kicad_symdir:AP2112K-3.3TRG1") in got  # own footprint, no model
    assert not any(c == "L-STD-02" and t.endswith("RC0603FR-0710KL") for c, t in got)
    assert not any(c in ("L-STD-03", "L-STD-06") and t.endswith("RC0603FR-0710KL") for c, t in got)
    assert not any(t.endswith("AP2112K-3.3TRG1") and c in ("L-STD-02", "L-STD-05") for c, t in got)
    # B's 10K disagrees with A's: the conflict is both lists' business, reported on each
    assert ("L-STD-07", "A") in got
    on_b = standards.library_issues(b, merged, [a, b], tables)
    assert [i.check for i in on_b] == ["L-STD-01", "L-STD-07"]  # 22k has no symbol; 10K conflict


def _libs(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir()
    b.mkdir()
    (a / standards.FILE).write_text(LIB_A, encoding="utf-8")
    (b / standards.FILE).write_text(LIB_B, encoding="utf-8")
    (a / "A.kicad_symdir").mkdir()
    (a / "A.kicad_symdir" / "RC0603FR-0710KL.kicad_sym").write_text("(kicad_symbol_lib)")
    (a / "A.kicad_symdir" / "AP2112K-3.3 TRG1.kicad_sym").write_text("(kicad_symbol_lib)")
    return a, b


def test_values_compare_by_meaning_not_spelling():
    same = standards.same_value
    assert same("10nF", "0.01uF") and same("4.7uF", "4u7") and same("3k3", "3.3k")
    assert same("10k", "10kΩ") and same("0R", "0") and same("33R", "33 ohm")
    assert same("100", "100R") and same("10uF", "10 uF")
    assert not same("2.2k", "22k") and not same("10k", "10nF") and not same("1uF", "1k")
    assert same("RP2354A", "RP2354A ") and not same("RP2354A", "RP2350A")  # text otherwise
    assert standards.parse_value("DNP") is None and standards.parse_value("0R1") == (0.1, "R")
    # a `same` group joins spellings the parser cannot
    assert same("600R", "600R @ 100MHz", [["600R", "600R @ 100MHz"]])
    assert not same("600R", "600R @ 100MHz")


def test_package_and_kind_from_names():
    assert standards.package_of("Capacitor_SMD:C_0603_1608Metric") == "0603"
    assert standards.package_of("Shared:R0603") == "0603"
    assert standards.package_of("Resistor_SMD:R_0402_1005Metric") == "0402"
    assert standards.package_of("Package_TO_SOT_SMD:SOT-23") == ""
    assert standards.kind_of("C12") == "C" and standards.kind_of("SW2") == "SW"


def test_lists_merge_and_a_disagreement_is_a_conflict(tmp_path):
    a, b = _libs(tmp_path)
    m = standards.merge([a, b])
    assert [s.value for s in m.standards if s.kind == "R"] == ["10k", "2.2k", "22k"]
    # B says a different 10k: reported, A's (read first) stands
    assert len(m.conflicts) == 1 and "0603WAF1002T5E" in m.conflicts[0]
    assert m.find("R", "0603", "10K").mpn == "RC0603FR-0710KL"
    assert m.find("R", "0603", "22k").mpn == "RC0603FR-0722KL"
    assert m.find("R", "0603", "2.2k").mpn == "RC0603FR-072K2L"
    assert m.find_mpn("ap2112k-3.3").mpn == "AP2112K-3.3TRG1"
    assert m.find_retired("0603WAF1002T5E", "").reason == "no RoHS certificate"
    assert standards.canonical("0.01uF", m) == "10nF" and standards.canonical("10kΩ", m) == "10k"
    assert standards.canonical("47k", m) == "47k"
    assert m.sources == [a / standards.FILE, b / standards.FILE] and not m.problems
    # the symbol for a standard is found by part number, spaces and punctuation aside
    assert standards.symbol_file(m.find("R", "0603", "10k"), [a, b]).name.startswith("RC0603")
    assert standards.symbol_file(m.find_mpn("AP2112K-3.3"), [a, b]).name.startswith("AP2112K")
    assert standards.symbol_file(m.find("R", "0603", "22k"), [a, b]) is None
    assert standards.merge([tmp_path / "none"]).sources == []


def test_a_placed_part_is_judged_against_the_list(tmp_path):
    a, b = _libs(tmp_path)
    m = standards.merge([a, b])
    judge = standards.judge
    fp = "Capacitor_SMD:C_0603_1608Metric"
    # the standard part on the standard footprint, however the value is spelt
    v = judge(m, "C1", "0.1uF", "CL10B104KB8NNNC", "C1591", fp)
    assert v.state == STANDARD and not v.footprint_differs and v.spelling_differs
    # the standard part known only by its LCSC number, on another footprint
    v = judge(m, "C2", "100nF", "", "C1591", "Shared:C0603")
    assert v.state == STANDARD and v.footprint_differs and not v.spelling_differs
    # another part for a standard value: non-standard, and told what replaced what
    v = judge(m, "C3", "100nF", "CL10B104KO8NNNC", "C66501", fp)
    assert v.state == NON_STANDARD and v.standard.mpn == "CL10B104KB8NNNC"
    assert "was used until 2026-10-07" in v.message
    # ... unless the instance says why
    v = judge(m, "C4", "100nF", "CL10B104KO8NNNC", "C66501", fp, special="16V is enough here")
    assert v.state == SPECIAL and v.message == "special: 16V is enough here"
    # a retired part with a reason beats everything
    v = judge(m, "R1", "10k", "0603WAF1002T5E", "C25804", "Resistor_SMD:R_0603_1608Metric")
    assert v.state == RETIRED and "move to RC0603FR-0710KL" in v.message
    # non-value kinds match on part number and aliases
    assert judge(m, "U3", "AP2112K-3.3", "AP2112K-3.3", "", "x:SOT-23-5").state == STANDARD
    assert judge(m, "U4", "ME6211C33M5G-N", "ME6211C33M5G-N", "C82942", "").state == OTHER
    # an inductor with a role and no value: matched by part number, never by package + value
    lm = standards.Merged(standards=[standards.Standard(
        "SRP4020TA-1R0M", "C913245", kind="L", role="Boost inductor 1uH")])  # fmt: skip
    ind = "Inductor_SMD:L_Sunlord_MWSA0402S"
    assert judge(lm, "L1", "L", "SRP4020TA-1R0M", "", ind).state == STANDARD
    assert judge(lm, "L1", "1uH", "TMPC0402HP-1R0MG-Z02", "C357131", ind).state == OTHER
    assert judge(lm, "L2", "1uH", "", "", "Inductor_SMD:L_0402_1005Metric").state == OTHER
    # no part number and a value no spelling rule knows, but the standard's LCSC number
    v = judge(m, "U5", "LDO 3V3", "", "c51118", "x:SOT-23-5")
    assert v.state == STANDARD and v.standard.mpn == "AP2112K-3.3TRG1"
    # a value with no standard, or a package with none, has nothing to say
    assert (
        judge(m, "R9", "47k", "RC0603FR-0747KL", "", "Resistor_SMD:R_0603_1608Metric").state
        == OTHER
    )
    assert (
        judge(m, "R8", "10k", "0402WGF1002TCE", "", "Resistor_SMD:R_0402_1005Metric").state == OTHER
    )


def test_a_bad_file_is_a_problem_not_a_crash(tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / standards.FILE).write_text("[[standard]\nkind = ", encoding="utf-8")
    good = tmp_path / "good"
    good.mkdir()
    (good / standards.FILE).write_text(
        '[[standard]]\nkind = "C"\nmpn = "X"\n[[standard]]\nkind = "D"\nrole = "led"\nmpn = "Y"\n',
        encoding="utf-8",
    )
    m = standards.merge([bad, good])
    assert len(m.problems) == 2  # the unreadable file, and the C standard without package/value
    assert [s.mpn for s in m.standards] == ["Y"]


SYMBOL_FILE = """(kicad_symbol_lib
	(version 20251024)
	(generator "kicad_symbol_editor")
	(symbol "{name}"
		(exclude_from_sim no)
		(in_bom yes)
		(on_board yes)
		(property "Reference" "{ref}"
			(at 0 0 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Value" "{name}"
			(at 0 0 0)
			(effects (font (size 1.27 1.27)))
		)
		(property "Footprint" "{fp}"
			(at 0 0 0)
			(hide yes)
			(effects (font (size 1.27 1.27)))
		)
		(property "Datasheet" ""
			(at 0 0 0)
			(hide yes)
			(effects (font (size 1.27 1.27)))
		)
		(property "Description" "{desc}"
			(at 0 0 0)
			(hide yes)
			(effects (font (size 1.27 1.27)))
		)
		(property "Manufacturer Part" "{name}"
			(at 0 0 0)
			(hide yes)
			(effects (font (size 1.27 1.27)))
		)
		(property "LCSC Part #" "C1"
			(at 0 0 0)
			(hide yes)
			(effects (font (size 1.27 1.27)))
		)
		(symbol "{name}_0_0"
			(pin passive line (at -5.08 0 0) (length 2.54) (name "1") (number "1"))
			(pin passive line (at 5.08 0 180) (length 2.54) (name "2") (number "2"))
		)
	)
)
"""


def _symdir(tmp_path: Path) -> tuple[Path, Path]:
    a, _ = _libs(tmp_path)
    symdir = a / "A.kicad_symdir"
    for f in symdir.iterdir():
        f.unlink()
    (symdir / "0603WAF1002T5E.kicad_sym").write_text(
        SYMBOL_FILE.format(name="0603WAF1002T5E", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                           desc="10k UNI-ROYAL"), encoding="utf-8")  # fmt: skip
    (symdir / "RC0603FR-072K2L.kicad_sym").write_text(
        SYMBOL_FILE.format(name="RC0603FR-072K2L", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                           desc="[STD] 2.2k"), encoding="utf-8")  # fmt: skip
    return a, symdir


def test_the_mark_goes_on_listed_symbols_and_off_the_rest(tmp_path):
    a, symdir = _symdir(tmp_path)
    m = standards.merge([a])
    # a listed symbol gets field, keyword and prefix; one already prefixed only the rest
    plan = standards.plan_mark(sorted(symdir.glob("*.kicad_sym")), m)
    by = {x.target: x.description for x in plan.actions}
    assert "Standard field added" in by["RC0603FR-072K2L"] and "keyword" in by["RC0603FR-072K2L"]
    assert "Description" not in by["RC0603FR-072K2L"]  # the prefix was already there
    assert "0603WAF1002T5E" not in by  # not a standard, never marked: nothing to take off
    assert set(plan.edits) == {symdir / "RC0603FR-072K2L.kicad_sym"}
    after = sexpr.parse(plan.edits[symdir / "RC0603FR-072K2L.kicad_sym"][1]).root
    sym = after.find_all("symbol")[0]
    assert sym.prop("Standard") == "yes" and sym.prop("ki_keywords") == "standard"
    # applied, the plan is empty next time; a delisted symbol loses the mark
    fixes.apply(plan)
    assert standards.plan_mark(sorted(symdir.glob("*.kicad_sym")), m).empty
    (a / standards.FILE).write_text(
        LIB_A.replace('mpn = "RC0603FR-072K2L"', 'mpn = "RC0603FR-072K7L"'), "utf-8"
    )  # the 2.2k standard is now another part: this symbol is delisted
    plan = standards.plan_mark(sorted(symdir.glob("*.kicad_sym")), standards.merge([a]))
    assert "removed" in plan.actions[0].description
    sym = sexpr.parse(plan.edits[symdir / "RC0603FR-072K2L.kicad_sym"][1]).root.find_all("symbol")[
        0
    ]
    assert sym.prop("Standard") is None and sym.prop("Description") == "2.2k"


def test_a_missing_standard_gets_a_symbol_cloned_from_a_sibling(tmp_path):
    a, symdir = _symdir(tmp_path)
    m = standards.merge([a])
    plan = standards.plan_symbols(m, a, symdir, lookup=lambda code: ("YAGEO", ""))
    made = {x.target for x in plan.actions}
    assert made == {"RC0603FR-0710KL"}  # 2.2k exists; the LDO is skipped, not cloned
    assert any("kcs part add" in x.description for x in plan.skipped)
    text = plan.edits[symdir / "RC0603FR-0710KL.kicad_sym"][1]
    sym = sexpr.parse(text).root.find_all("symbol")[0]
    assert sym.arg(0) == "RC0603FR-0710KL" and sym.prop("Value") == "10kΩ"  # its value
    assert sym.prop("Footprint") == "Resistor_SMD:R_0603_1608Metric"
    assert (
        sym.prop("Manufacturer Part") == "RC0603FR-0710KL" and sym.prop("Manufacturer") == "YAGEO"
    )
    assert sym.prop("LCSC Part #") == "C98220" and sym.prop("Standard") == "yes"
    assert sym.prop("Description") == "[STD] 10kΩ"  # the ohm sign is display only
    assert [u.arg(0) for u in sym.find_all("symbol")] == ["RC0603FR-0710KL_0_0"]
    fixes.apply(plan)
    assert standards.symbol_file(m.find("R", "0603", "10k"), [a]) is not None
    assert standards.plan_symbols(m, a, symdir).actions == []


def test_display_and_spelling_ignore_the_ohm_sign():
    r = standards.Standard(mpn="x", kind="R", package="0603", value="100k")
    assert standards.display_value(r) == "100kΩ"
    assert standards.display_value(standards.Standard(mpn="x", kind="R", value="0R")) == "0Ω"
    assert standards.display_value(standards.Standard(mpn="x", kind="C", value="10nF")) == "10nF"
    m = standards.Merged(standards=[r])
    for spelt in ("100k", "100kΩ", "100K", "100 k"):
        assert not standards.judge(m, "R1", spelt, "x", "", "R_0603_1608Metric").spelling_differs
    assert standards.judge(m, "R1", "100000", "x", "", "R_0603_1608Metric").spelling_differs


def _record(ref, value, mpn, lcsc, fp, special="", dnp=False):
    return {
        "ref": ref, "value": value, "symbol": None, "models": [],
        "footprint": {
            "link": {"lib_id": fp, "state": "resolves", "nickname": fp.split(":")[0],
                     "library": "", "stock": True},
            "side": "front", "vs_library": {"state": "identical", "differences": []},
            "elsewhere": [],
        } if fp else None,  # fmt: skip
        "fields": {"mpn": mpn, "lcsc": lcsc, "special": special, "in_bom": "True",
                   "dnp": str(dnp), "footprint_field": fp},
    }  # fmt: skip


def test_a_boards_records_become_findings_and_a_feeder_count(tmp_path):
    a, b = _libs(tmp_path)
    m = standards.merge([a, b])
    fp = "Resistor_SMD:R_0603_1608Metric"
    records = [
        _record("R1", "10k", "0603WAF1002T5E", "C25804", fp),  # retired, with a reason
        _record("R2", "10K", "RC0603FR-0710KL", "C98220", fp),  # standard, spelt "10K": fine
        _record("R4", "10k", "RC0603FR-0710KL", "", fp),  # the same part, by its MPN alone
        _record("R3", "100k", "RC0603FR-07100KL", "C14675", fp),  # no standard: other
        _record("C1", "100nF", "CL10B104KO8NNNC", "C66501", "Capacitor_SMD:C_0603_1608Metric"),
        _record("C2", "0.1uF", "CL10B104KO8NNNC", "C66501", "Capacitor_SMD:C_0603_1608Metric"),
        _record("C3", "100nF", "CL10B104KB8NNNC", "C1591", "Shared:C0603"),  # other footprint
        _record("C4", "100nF", "CL10B104KB8NNNC", "C66501", "Capacitor_SMD:C_0603_1608Metric"),
        _record(
            "C5",
            "100nF",
            "CL10B104KO8NNNC",
            "C66501",
            "Capacitor_SMD:C_0603_1608Metric",
            special="16V is enough",
        ),
        _record(
            "C6", "100nF", "CL10B104KO8NNNC", "C66501", "Capacitor_SMD:C_0603_1608Metric", dnp=True
        ),
        _record("U3", "AP2112K-3.3", "AP2112K-3.3", "C51118", "Package_TO_SOT_SMD:SOT-23-5"),
    ]
    issues, block = standards.issues_for(records, m)
    by = {(i.check, i.target): i for i in issues}
    one = by[("P-STD-01", "C1, C2")]
    assert one.severity == "warning" and "CL10B104KB8NNNC (C1591)" in one.message
    assert "was used until 2026-10-07" in one.message and one.fixers == ["F-STD"]
    assert by[("P-STD-02", "C3")].message.startswith("standard part on another footprint")
    assert ("P-STD-03", "C4") in by  # MPN says the standard, LCSC Part # says the old part
    assert "move to RC0603FR-0710KL" in by[("P-STD-06", "R1")].message
    assert not [
        i for i in issues if i.check == "P-STD-04"
    ]  # 0.1uF vs 100nF is a real swap, not spelling
    assert block["listed"] and block["feeders"] == 6  # C6 is not placed; R2 and R4 share one
    assert block["states"] == {"retired": 1, "standard": 5, "other": 1, "non-standard": 2,
                               "special": 1}  # fmt: skip
    assert standards.issues_for(records, standards.Merged()) == (
        [],
        {"listed": False, "states": {}, "feeders": 0, "numbers": [], "placed": 0,
         "on_loaded": 0, "extra": 0, "extra_numbers": []},
    )


def test_a_standard_part_on_its_own_symbol_copy_is_reported(tmp_path):
    """photogate 2026-10-17: R2 and R10 carried the standard 100R's numbers, on an
    embedded-only symbol named after a 0402 part. Nothing said so; nothing offered the list's
    symbol."""
    a, symdir = _symdir(tmp_path)
    (symdir / "RC0603FR-0710KL.kicad_sym").write_text(
        SYMBOL_FILE.format(name="RC0603FR-0710KL", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                           desc="[STD] 10k"), encoding="utf-8")  # fmt: skip
    m = standards.merge([a])
    fp = "Resistor_SMD:R_0603_1608Metric"
    own = _record("R2", "10k", "RC0603FR-0710KL", "C98220", fp)
    own["symbol"] = {"link": {"lib_id": "0603WAF1002T5E"}, "own_copy": True}
    linked = _record("R3", "10k", "RC0603FR-0710KL", "C98220", fp)
    linked["symbol"] = {"link": {"lib_id": "A:RC0603FR-0710KL"}, "own_copy": False}
    stock = _record("R4", "10k", "RC0603FR-0710KL", "C98220", fp)
    stock["symbol"] = {"link": {"lib_id": "Device:R"}, "own_copy": False}  # KiCad's: accepted
    nicks = {symdir.resolve(): "A", Path("Device.kicad_sym"): "Device"}
    issues, _ = standards.issues_for([own, linked, stock], m, [a], nicks)
    seven = [i for i in issues if i.check == "P-STD-07"]
    assert len(seven) == 1 and seven[0].target == "R2" and seven[0].fixers == ["F-STD"]
    assert "(0603WAF1002T5E)" in seven[0].message and "A:RC0603FR-0710KL" in seven[0].message
    # without the library folders (the command line's quick listing) nothing is said
    assert not [i for i in standards.issues_for([own], m)[0] if i.check == "P-STD-07"]


def test_feeders_for_boards_built_together():
    a = ("A", {"listed": True, "numbers": ["C1", "C2", "C3"]})
    b = ("B", {"listed": True, "numbers": ["C2", "C3", "C4", "C5"]})
    c = ("C", {"listed": True, "numbers": ["C3"]})
    together = standards.feeders_together([a, b, c])
    assert together["feeders"] == 5 and together["shared"] == 1
    assert together["only"] == {"A": ["C1"], "B": ["C4", "C5"], "C": []}
    assert standards.feeders_together([]) == {"feeders": 0, "shared": 0, "only": {},
                                              "beyond_loaded": 0}


def test_records_carry_their_state_for_the_dashboard(tmp_path):
    from kicadsanity import ui_components

    a, b = _libs(tmp_path)
    m = standards.merge([a, b])
    fp = "Resistor_SMD:R_0603_1608Metric"
    records = [_record("R1", "10k", "0603WAF1002T5E", "C25804", fp),
               _record("R2", "10k", "RC0603FR-0710KL", "C98220", "Shared:R0603"),
               _record("R3", "100k", "RC0603FR-07100KL", "C14675", fp)]  # fmt: skip
    standards.issues_for(records, m)
    assert records[0]["standard"]["state"] == "retired"
    assert records[1]["standard"] == {"state": "standard", "standard": "RC0603FR-0710KL",
                                      "lcsc": "C98220", "message": "", "footprint_differs": True,
                                      "spelling_differs": False}  # fmt: skip
    rows = ui_components.rows_of(records, [])
    assert [r["standard"] for r in rows] == [
        "retired part: RC0603FR-0710KL",
        "standard (other footprint)",
        "no standard exists",
    ]
    found = {text: (what, n) for _g, text, what, n, _c in ui_components.chips(rows)}
    assert found["retired part"] == (("_std", "retired"), 1)
    assert found["standard"] == (("_std", "standard"), 1)
    cells = ui_components.project_cells({"components": records})
    assert [c["text"] for c in cells["feeders"]] == ["retired part 1", "standard 1"]


def test_candidates_come_from_what_boards_share(tmp_path):
    a, b = _libs(tmp_path)
    m = standards.merge([a, b])
    fp = "Resistor_SMD:R_0603_1608Metric"
    boards = {
        "one": [_record("R1", "47k", "0603WAF4702T5E", "C25819", fp),
                _record("R2", "10k", "0603WAF1002T5E", "C25804", fp),  # retired: not a candidate
                _record("R3", "2.2k", "0603WAF2201T5E", "C4190", fp),  # non-standard: disagree
                _record("U1", "AP2112K-3.3", "AP2112K-3.3", "C51118", "x:SOT-23-5"),
                _record("U2", "ME6211C33M5G-N", "ME6211C33M5G-N", "C82942", "x:SOT-23-5")],
        "two": [_record("R1", "47K", "RC0603FR-0747KL", "C105579", fp),  # same value, spelt so
                _record("R2", "2.2k", "0603WAF2201T5E", "C4190", fp),
                _record("U2", "ME6211C33M5G-N", "ME6211C33M5G-N", "C82942", "x:SOT-23-5")],
        "three": [_record("C1", "1nF", "X", "C9", "Capacitor_SMD:C_0603_1608Metric")] * 10
                 + [_record("U2", "ME6211C33M5G", "ME6211C33M5G", "C82942", "x:SOT-23-5")],
    }  # fmt: skip
    found = {c.label: c for c in standards.candidates(boards, m)}
    shared = found["R 47k 0603"]
    assert shared.why == "shared" and shared.boards == ["one", "two"] and shared.pieces == 2
    assert [p["mpn"] for p in shared.parts] == ["0603WAF4702T5E", "RC0603FR-0747KL"]
    assert found["C 1nF 0603"].why == "quantity" and found["C 1nF 0603"].pieces == 10
    disagree = found["R 2.2k 0603"]
    assert disagree.why == "disagree" and disagree.standard == "RC0603FR-072K2L"
    assert disagree.parts[0]["boards"] == ["one", "two"]
    aliases = found["U ME6211C33M5G"]
    assert aliases.why == "aliases" and sorted(p["mpn"] for p in aliases.parts) == [
        "ME6211C33M5G",
        "ME6211C33M5G-N",
    ]
    assert "R 10k 0603" not in found and "U AP2112K-3.3" not in found
    assert [c.label for c in standards.candidates(boards, m)][0] == "U ME6211C33M5G"  # 3 boards


def test_a_board_can_be_exempt_from_the_standardisation(tmp_path):
    board = tmp_path / "robot-main"
    board.mkdir()
    assert standards.exemption(board) is None
    plan = standards.plan_exemption(board, True, "made in volume")
    assert plan.actions[0].description.startswith("standards.exempt = true: made in volume")
    fixes.apply(plan, undo_is_enough=True)
    assert standards.exemption(board) == "made in volume"
    assert standards.plan_exemption(board, True, "made in volume").empty  # already so
    plan = standards.plan_exemption(board, False)
    assert plan.deletes == [board / standards.PROJECT_FILE]
    fixes.apply(plan, undo_is_enough=True)
    assert standards.exemption(board) is None and not (board / standards.PROJECT_FILE).exists()


SHEET_WITH_OLD_PART = """(kicad_sch
\t(version 20260306)
\t(lib_symbols
\t\t(symbol "A:0603WAF1002T5E"
\t\t\t(property "Reference" "R" (at 0 0 0))
\t\t\t(property "Value" "0603WAF1002T5E" (at 0 0 0))
\t\t\t(property "Footprint" "Shared:R0603" (at 0 0 0))
\t\t\t(symbol "0603WAF1002T5E_0_0"
\t\t\t\t(pin passive line (at -5.08 0 0) (length 2.54) (name "1") (number "1"))
\t\t\t\t(pin passive line (at 5.08 0 180) (length 2.54) (name "2") (number "2"))
\t\t\t)
\t\t)
\t)
\t(symbol
\t\t(lib_id "A:0603WAF1002T5E")
\t\t(at 10 10 0)
\t\t(property "Reference" "R1" (at 0 0 0))
\t\t(property "Value" "10k" (at 0 0 0))
\t\t(property "Footprint" "Shared:R0603" (at 0 0 0) (hide yes))
\t\t(property "Datasheet" "" (at 0 0 0) (hide yes))
\t\t(property "Manufacturer Part" "0603WAF1002T5E" (at 0 0 0) (hide yes))
\t\t(property "LCSC Part #" "C25804" (at 0 0 0) (hide yes))
\t\t(pin "1" (uuid "p1"))
\t\t(pin "2" (uuid "p2"))
\t)
\t(symbol
\t\t(lib_id "A:0603WAF1002T5E")
\t\t(at 20 10 0)
\t\t(dnp yes)
\t\t(property "Reference" "R2" (at 0 0 0))
\t\t(property "Value" "10k" (at 0 0 0))
\t\t(pin "1" (uuid "p3"))
\t\t(pin "2" (uuid "p4"))
\t)
)
"""


def test_a_standardised_instance_is_relinked_to_the_standards_library_symbol(tmp_path):
    """2026-10-08: F-STD set the part numbers only; KiCad's 'Update Symbols from Library'
    then copied the OLD symbol's fields (numbers, Shared:R0603) back onto every instance.
    Relinked, that command finds nothing to change."""
    a, symdir = _symdir(tmp_path)
    (symdir / "RC0603FR-0710KL.kicad_sym").write_text(
        SYMBOL_FILE.format(name="RC0603FR-0710KL", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                           desc="[STD] 10k"), encoding="utf-8")  # fmt: skip
    m = standards.merge([a])
    s = m.find_mpn("RC0603FR-0710KL")
    library = standards._LibrarySymbol.find(s, [a], {symdir.resolve(): "A"})
    assert library is not None and library.lib_id == "A:RC0603FR-0710KL"
    assert library.pins == {"1", "2"}

    root = sexpr.parse(SHEET_WITH_OLD_PART).root
    r1 = next(n for n in root.find_all("symbol") if n.prop("Reference") == "R1")
    done = standards.relink_instance(r1, root.find("lib_symbols"), library, "\n")
    assert done[0] == "symbol A:0603WAF1002T5E -> A:RC0603FR-0710KL"
    assert r1.get("lib_id") == "A:RC0603FR-0710KL"
    assert r1.prop("Value") == "10k"  # the board's own spelling stays
    assert r1.prop("Footprint") == "Resistor_SMD:R_0603_1608Metric"
    assert r1.prop("Manufacturer Part") == "RC0603FR-0710KL" and r1.prop("LCSC Part #") == "C1"
    assert r1.prop("Description") == "[STD] 10k"  # a field the instance lacked: added, hidden
    desc = r1.prop_node("Description")
    assert any(c.head == "hide" for c in desc.walk())
    assert {p.arg(0) for p in r1.find_all("pin")} == {"1", "2"}  # pins (and their uuids) kept
    embedded = {x.arg(0) for x in root.find("lib_symbols").find_all("symbol")}
    assert embedded == {"A:0603WAF1002T5E", "A:RC0603FR-0710KL"}  # R2 still uses the old one
    inner = next(x for x in root.find("lib_symbols").find_all("symbol")
                 if x.arg(0) == "A:RC0603FR-0710KL")  # fmt: skip
    assert inner.find("symbol").arg(0) == "RC0603FR-0710KL_0_0"  # units keep the bare name
    standards.prune_embedded(root, {"A:0603WAF1002T5E"})
    assert {x.arg(0) for x in root.find("lib_symbols").find_all("symbol")} == embedded
    # a second call changes nothing more: what KiCad's update would leave is what it finds
    assert standards.relink_instance(r1, root.find("lib_symbols"), library, "\n") == []
    sexpr.parse(root.dumps())  # and it is still a well-formed file


def test_a_symbol_with_its_pins_the_other_way_round_is_relinked_turned_half_round():
    """photogate R2/R10, 2026-10-17: the standard 100R's symbol has pin 1 on the right,
    the board's own copy on the left. Turned 180 degrees, every pin is where it was."""
    def sym(p1, p2):
        return sexpr.parse(
            f'(symbol "X" (symbol "X_0_1" (pin passive line (at {p1}) (length 2.54) (number "1"))'
            f' (pin passive line (at {p2}) (length 2.54) (number "2"))))'
        ).root
    own = sym("-5.08 0 0", "5.08 0 180")
    reversed_ = sym("5.08 0 180", "-5.08 0 0")
    assert not standards.same_drawing(own, reversed_)
    assert standards.same_drawing_turned(own, reversed_)
    assert not standards.same_drawing_turned(own, own)  # the same drawing is not "turned"
    assert not standards.same_drawing_turned(own, sym("0 3.81 270", "0 -3.81 90"))  # quarter turn
    node = sexpr.parse('(symbol (lib_id "x") (at 10 20 270))').root
    standards.turn_half(node)
    assert node.find("at").atoms() == ["10", "20", "90"]
    node = sexpr.parse('(symbol (lib_id "x") (at 10 20))').root
    standards.turn_half(node)
    assert node.find("at").atoms() == ["10", "20", "180"]


def test_a_symbol_drawn_a_quarter_turn_round_is_relinked_turned():
    """robot-proto-a, 2026-11-15: EasyEDA's 0603 resistors stand upright where the standards
    lie flat, pins as far apart: turned a quarter, every pin is where it was. Checked there
    with kicad-cli: the same netlist, and the fields read as before."""
    def sym(p1, p2):
        return sexpr.parse(
            f'(symbol "X" (symbol "X_0_1" (pin passive line (at {p1}) (length 2.54) (number "1"))'
            f' (pin passive line (at {p2}) (length 2.54) (number "2"))))'
        ).root
    upright = sym("0 -5.08 90", "0 5.08 270")  # pin 1 at the bottom (y up)
    assert standards.turn_to_fit(upright, sym("5.08 0 180", "-5.08 0 0")) == 270
    assert standards.turn_to_fit(upright, sym("-5.08 0 0", "5.08 0 180")) == 90
    assert standards.turn_to_fit(upright, sym("0 5.08 270", "0 -5.08 90")) == 180
    assert standards.turn_to_fit(upright, upright) is None  # nothing to turn
    assert standards.turn_to_fit(upright, sym("0 -3.81 90", "0 3.81 270")) is None  # shorter
    assert not standards.same_drawing_turned(upright, sym("5.08 0 180", "-5.08 0 0"))


def test_a_library_symbol_named_for_another_part_is_off_the_list(tmp_path):
    """robot-proto-a, 2026-11-15: 10k standards on Shared:0603WAF1002T5E_1, the import's
    symbol adopted into the library - not the list's, though a library's. KiCad's own
    Device:R stays accepted."""
    a, symdir = _symdir(tmp_path)
    s = standards.merge([a]).find_mpn("RC0603FR-0710KL")
    nicks = {symdir.resolve(): "Shared", (tmp_path / "kicad" / "Device").resolve(): "Device"}
    assert standards.off_list_symbol("Shared:0603WAF1002T5E_1", s, [a], nicks)
    assert not standards.off_list_symbol("Shared:RC0603FR-0710KL", s, [a], nicks)
    assert not standards.off_list_symbol("Device:R", s, [a], nicks)  # KiCad's own
    assert standards.off_list_symbol("0603WAF1002T5E", s, [a], nicks)  # the board's own


def test_turning_keeps_the_fields_reading_as_they_did():
    """Measured with kicad-cli (2026-11-15): turned by q, a field at angle a reads the same at
    a - q; KiCad writes 0 / 90 only, so 180 / 270 become 0 / 90 with the justification
    mirrored."""
    def node(rot):
        return sexpr.parse(
            f'(symbol (lib_id "x") (at 10 20 {rot})'
            ' (property "Reference" "R1" (at 13 16 0) (effects (font (size 1.27 1.27)) (justify left)))'  # noqa: E501
            ' (property "Value" "1k" (at 13 24 90) (effects (font (size 1.27 1.27)))))'
        ).root

    def fields(n):
        return [(p.find("at").atoms()[2],
                 (p.find("effects").find("justify").atoms() if p.find("effects").find("justify")
                  else []))
                for p in n.find_all("property")]  # fmt: skip

    n = node(0)
    standards.turn_by(n, 90)
    assert n.find("at").atoms() == ["10", "20", "90"]
    assert fields(n) == [("90", ["right"]), ("0", [])]  # 0 - 90 = 270: 90, mirrored
    n = node(0)
    standards.turn_by(n, 270)
    assert fields(n) == [("90", ["left"]), ("0", [])]  # 0 - 270 = 90 (and 90 - 270 = 180: 0)
    n = node(90)
    standards.turn_half(n)
    assert n.find("at").atoms() == ["10", "20", "270"]
    assert fields(n) == [("0", ["right"]), ("90", [])]
    assert n.find_all("property")[0].find("at").atoms()[:2] == ["13", "16"]  # places kept


def test_a_symbol_drawn_differently_is_not_relinked_and_is_redrawn_from_its_predecessor(tmp_path):
    """2026-10-11: the standards' new symbols had pins 10.16 mm apart where the parts they
    replaced had 7.62 (or lay the other way, or had pins 1 and 2 swapped); relinked, 39 pins
    came off their wires and KiCad's clean-up then merged the wires and dropped the junctions."""
    a, symdir = _symdir(tmp_path)
    taller = SYMBOL_FILE.replace("-5.08 0 0", "-6.35 0 0").replace("5.08 0 180", "6.35 0 180")
    (symdir / "RC0603FR-0710KL.kicad_sym").write_text(
        taller.format(name="RC0603FR-0710KL", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                      desc="[STD] 10k"), encoding="utf-8")  # fmt: skip
    m = standards.merge([a])
    s = m.find_mpn("RC0603FR-0710KL")
    library = standards._LibrarySymbol.find(s, [a], {symdir.resolve(): "A"})
    root = sexpr.parse(SHEET_WITH_OLD_PART).root
    old = next(x for x in root.find("lib_symbols").find_all("symbol")
               if x.arg(0) == "A:0603WAF1002T5E")  # fmt: skip
    assert not standards.same_drawing(old, library.node)  # the wires would not reach
    swapped = sexpr.parse(SYMBOL_FILE.format(name="X", ref="R", fp="", desc="").replace(
        '(number "1")', '(number "9")').replace('(number "2")', '(number "1")').replace(
        '(number "9")', '(number "2")')).root.find("symbol")
    assert not standards.same_drawing(old, swapped)  # same places, pins 1 and 2 the other way
    assert standards.same_drawing(old, old)
    # the retired 0603WAF1002T5E names RC0603FR-0710KL as successor: it is the predecessor
    assert standards.predecessors(s, m) == {standards._key("0603WAF1002T5E")}
    assert standards.template_for(s, symdir, m) == symdir / "0603WAF1002T5E.kicad_sym"
    plan = standards.plan_redraw(m, a, symdir)
    assert [x.target for x in plan.actions] == ["RC0603FR-0710KL"]
    fixes.apply(plan, label="redraw")
    redrawn = sexpr.load(symdir / "RC0603FR-0710KL.kicad_sym").root.find("symbol")
    assert standards.pin_geometry(redrawn) == standards.pin_geometry(old)
    assert redrawn.arg(0) == "RC0603FR-0710KL" and redrawn.prop("Standard") == "yes"
    assert redrawn.prop("Description") == "[STD] 10k" and redrawn.prop("LCSC Part #") == "C98220"
    assert standards.plan_redraw(m, a, symdir).empty


def test_relinking_keeps_the_boards_footprint_in_the_schematic(tmp_path):
    """The user, robot-proto-a R8/R47, 2026-11-15: relinked to the standard's symbol, the
    schematic took its stock footprint while the board kept the imported one (F-SWAP's DRC
    refused the swap); Update PCB from Schematic then made the swap, unchecked."""
    a, symdir = _symdir(tmp_path)
    (symdir / "RC0603FR-0710KL.kicad_sym").write_text(
        SYMBOL_FILE.format(name="RC0603FR-0710KL", ref="R", fp="Resistor_SMD:R_0603_1608Metric",
                           desc="[STD] 10k"), encoding="utf-8")  # fmt: skip
    m = standards.merge([a])
    board = tmp_path / "board"
    board.mkdir()
    (board / "b.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "b.kicad_sch").write_text(SHEET_WITH_OLD_PART, encoding="utf-8")
    (board / "b.kicad_pcb").write_text(
        '(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n'
        '\t(footprint "Shared:R0603"\n\t\t(layer "F.Cu")\n\t\t(at 0 0)\n'
        '\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))\n'
        '\t\t(property "Value" "10k" (at 0 0 0) (layer "F.Fab"))\n\t)\n)\n', encoding="utf-8")
    from kicadsanity import project as kproject

    p = kproject.read_project(board / "b.kicad_pro")
    plan = fixes.FixPlan(project=p.name)
    docs = fixes._Docs()
    standards.plan_in_project(plan, p, docs, m, [a], nicknames={symdir.resolve(): "A"})
    sch = docs.get(p.schematic.root_file).root
    r1 = next(n for n in sch.find_all("symbol") if n.prop("Reference") == "R1")
    assert r1.get("lib_id") == "A:RC0603FR-0710KL"  # relinked
    assert r1.prop("Footprint") == "Shared:R0603"  # but on the board's footprint
    words = " ".join(x.description for x in plan.actions if x.target == "R1")
    assert "Footprint stays Shared:R0603, the board's" in words and "F-SWAP" in words


def test_f_std_leaves_the_board_agreeing_with_the_schematic(tmp_path):
    """current-voltage-power, 2026-10-18: F-STD wrote '10kΩ' on the board where the
    schematic kept its own '10k', and filled in the maker's number of a part known only by its
    LCSC number on the board but not in the schematic - schematic parity got worse."""
    a = tmp_path / "lib"
    a.mkdir()
    (a / standards.FILE).write_text(LIB_A, encoding="utf-8")
    m = standards.merge([a])
    board = tmp_path / "b"
    board.mkdir()
    (board / "b.kicad_pro").write_text("{}", encoding="utf-8")

    def symbol(ref, value, fields, x):
        props = "".join(f'\t\t(property "{k}" "{v}" (at 0 0 0) (hide yes))\n'
                        for k, v in fields.items())  # fmt: skip
        return (f'\t(symbol\n\t\t(lib_id "Device:{ref[0]}")\n\t\t(at {x} 10 0)\n'
                f'\t\t(property "Reference" "{ref}" (at 0 0 0))\n'
                f'\t\t(property "Value" "{value}" (at 0 0 0))\n{props}'
                f'\t\t(pin "1" (uuid "{ref}1"))\n\t\t(pin "2" (uuid "{ref}2"))\n\t)\n')

    (board / "b.kicad_sch").write_text(
        '(kicad_sch\n\t(version 20260306)\n\t(lib_symbols)\n'
        + symbol("R1", "10K", {"Manufacturer Part": "RC0603JR-0710KL",
                               "LCSC Part #": "C99198"}, 10)
        + symbol("C1", "0.1uF", {"LCSC Part #": "C1591"}, 20) + ")\n",
        encoding="utf-8")  # fmt: skip

    def footprint(ref, value, lib, fields):
        props = "".join(f'\t\t(property "{k}" "{v}" (at 0 0 0) (layer "F.Fab") (hide yes))\n'
                        for k, v in fields.items())  # fmt: skip
        return (f'\t(footprint "{lib}"\n\t\t(layer "F.Cu")\n\t\t(at 0 0)\n'
                f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
                f'\t\t(property "Value" "{value}" (at 0 0 0) (layer "F.Fab"))\n{props}\t)\n')

    (board / "b.kicad_pcb").write_text(
        '(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n'
        + footprint("R1", "10K", "Resistor_SMD:R_0603_1608Metric",
                    {"Manufacturer Part": "RC0603JR-0710KL", "LCSC Part #": "C99198"})
        + footprint("C1", "0.1uF", "Capacitor_SMD:C_0603_1608Metric", {"LCSC Part #": "C1591"})
        + ")\n", encoding="utf-8")  # fmt: skip
    from kicadsanity import project as kproject

    p = kproject.read_project(board / "b.kicad_pro")
    plan = fixes.FixPlan(project=p.name)
    docs = fixes._Docs()
    standards.plan_in_project(plan, p, docs, m, [a])
    sch = docs.get(p.schematic.root_file).root
    pcb = docs.get(p.board.file).root
    syms = {n.prop("Reference"): n for n in sch.find_all("symbol") if n.find("lib_id")}
    fps = {n.prop("Reference"): n for n in pcb.find_all("footprint")}
    assert syms["R1"].prop("LCSC Part #") == "C98220" and fps["R1"].prop("LCSC Part #") == "C98220"
    assert syms["R1"].prop("Value") == fps["R1"].prop("Value") == "10K"  # its own spelling
    from kicadsanity import partfields

    def mpn(node):
        return partfields.mpn({q.arg(0) or "": q.arg(1) or "" for q in node.find_all("property")})

    assert mpn(syms["C1"]) == mpn(fps["C1"]) == "CL10B104KB8NNNC"  # the same on both
    assert syms["C1"].prop("Value") == fps["C1"].prop("Value") == "100nF"


CONSOLIDATED = """[[standard]]
kind = "Q"
role = "N-MOSFET small signal"
mpn = "FDV301N"
lcsc = "C15310"
footprint = "Package_TO_SOT_SMD:SOT-23"

[[standard]]
kind = "D"
role = "Schottky 3A"
mpn = "DSK34"
lcsc = "C41029"
footprint = "Diode_SMD:Nexperia_CFP3_SOD-123W"

[[standard]]
kind = "L"
role = "Boost inductor 1uH"
mpn = "SRP4020TA-1R0M"
lcsc = "C2834817"

[[retired]]
kind = "Q"
mpn = "2N7002K-7"
lcsc = "C85047"
retired = "2026-10-21"
retired_reason = "one small N-MOSFET"
successor = "FDV301N"
"""


def test_the_fitted_part_is_what_the_schematic_and_the_board_say(tmp_path):
    """2026-10-21 (the first consolidation): boards ordered C15310 (FDV301N) under the
    maker's number '2N7002K-SOT23-3', C41029 (DSK34) with the maker's name as its number and
    'PMEG4030ER' as its Value, and KiCad's 'Q_NMOS_GSD' as a Value. The LCSC number is what is
    fitted: the maker's number follows it, and a Value that only named the old part or the
    symbol names the part. An inductor's Value stays a value."""
    a = tmp_path / "lib"
    a.mkdir()
    (a / standards.FILE).write_text(CONSOLIDATED, encoding="utf-8")
    m = standards.merge([a])
    board = tmp_path / "b"
    board.mkdir()
    (board / "b.kicad_pro").write_text("{}", encoding="utf-8")
    parts = [  # ref, lib_id, value, maker's number, LCSC number
        ("Q1", "Transistor_FET:Q_NMOS_GSD", "Q_NMOS_GSD", "2N7002K-SOT23-3", "C15310"),
        ("Q2", "Transistor_FET:2N7002K", "2N7002K", "2N7002K-7", "C85047"),
        ("D1", "Diode:PMEG4030ER", "PMEG4030ER", "MDD(Microdiode Semiconductor)", "C41029"),
        ("L1", "Device:L", "L", "SRP4020TA-1R0M", "C2834817"),
    ]

    def symbol(ref, lib_id, value, mpn, lcsc, x):
        return (f'\t(symbol\n\t\t(lib_id "{lib_id}")\n\t\t(at {x} 10 0)\n'
                f'\t\t(property "Reference" "{ref}" (at 0 0 0))\n'
                f'\t\t(property "Value" "{value}" (at 0 0 0))\n'
                f'\t\t(property "MPN" "{mpn}" (at 0 0 0) (hide yes))\n'
                f'\t\t(property "LCSC Part #" "{lcsc}" (at 0 0 0) (hide yes))\n'
                f'\t\t(pin "1" (uuid "{ref}1"))\n\t\t(pin "2" (uuid "{ref}2"))\n\t)\n')

    def footprint(ref, value, mpn, lcsc):
        return (f'\t(footprint "Package_TO_SOT_SMD:SOT-23"\n\t\t(layer "F.Cu")\n\t\t(at 0 0)\n'
                f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
                f'\t\t(property "Value" "{value}" (at 0 0 0) (layer "F.Fab"))\n'
                f'\t\t(property "MPN" "{mpn}" (at 0 0 0) (layer "F.Fab") (hide yes))\n'
                f'\t\t(property "LCSC Part #" "{lcsc}" (at 0 0 0) (layer "F.Fab") '
                '(hide yes))\n\t)\n')

    (board / "b.kicad_sch").write_text(
        "(kicad_sch\n\t(version 20260306)\n\t(lib_symbols)\n"
        + "".join(symbol(*p, 10 * i) for i, p in enumerate(parts)) + ")\n", encoding="utf-8")
    (board / "b.kicad_pcb").write_text(
        '(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n'
        + "".join(footprint(r, v, n, c) for r, _, v, n, c in parts) + ")\n", encoding="utf-8")
    from kicadsanity import partfields
    from kicadsanity import project as kproject

    p = kproject.read_project(board / "b.kicad_pro")
    plan = fixes.FixPlan(project=p.name)
    docs = fixes._Docs()
    standards.plan_in_project(plan, p, docs, m, [a])
    sch = docs.get(p.schematic.root_file).root
    pcb = docs.get(p.board.file).root
    syms = {n.prop("Reference"): n for n in sch.find_all("symbol") if n.find("lib_id")}
    fps = {n.prop("Reference"): n for n in pcb.find_all("footprint")}

    def said(node):
        fields = {q.arg(0) or "": q.arg(1) or "" for q in node.find_all("property")}
        return fields["Value"], partfields.mpn(fields), partfields.lcsc(fields)

    for node in (syms, fps):
        assert said(node["Q1"]) == ("FDV301N", "FDV301N", "C15310")  # the maker's number follows
        assert said(node["Q2"]) == ("FDV301N", "FDV301N", "C15310")  # retired: its successor
        assert said(node["D1"]) == ("DSK34", "DSK34", "C41029")
        assert said(node["L1"]) == ("L", "SRP4020TA-1R0M", "C2834817")  # a value kind's Value
    words = [a.description for a in plan.actions]
    assert "value Q_NMOS_GSD -> FDV301N: it named the old part" in words
    assert "value PMEG4030ER -> DSK34: it named the old part" in words


def test_relinking_renames_a_number_field_rather_than_doubling_it():
    """mini-board, 2026-10-21: relinked to the standard's symbol, a part got the library's
    'LCSC Part #' beside its own 'LCSC #' - two numbers for one distributor."""
    from kicadsanity import sexpr as sx

    library_node = sx.parse(SYMBOL_FILE.format(name="RC0603FR-0710KL", ref="R",
                                               fp="Resistor_SMD:R_0603_1608Metric",
                                               desc="[STD] 10k")).root.find("symbol")  # fmt: skip
    library = standards._LibrarySymbol(Path("RC0603FR-0710KL.kicad_sym"), "A", library_node)
    root = sx.parse(SHEET_WITH_OLD_PART.replace('"LCSC Part #"', '"LCSC #"')).root
    r1 = next(n for n in root.find_all("symbol") if n.prop("Reference") == "R1")
    done = standards.relink_instance(r1, root.find("lib_symbols"), library, "\n")
    names = [q.arg(0) for q in r1.find_all("property")]
    assert "LCSC #" not in names and names.count("LCSC Part #") == 1
    assert r1.prop("LCSC Part #") == "C1"
    assert "'LCSC #' named 'LCSC Part #', as the library has it" in done


def test_every_unit_of_a_part_becomes_the_standard(tmp_path):
    """mini-board, 2026-10-21: a dual MOSFET is two symbols (Q2A, Q2B); only the first became
    AO4805, and Update PCB from Schematic would have put the IRF7324 back from the second."""
    a = tmp_path / "lib"
    a.mkdir()
    (a / standards.FILE).write_text(CONSOLIDATED, encoding="utf-8")
    m = standards.merge([a])
    board = tmp_path / "b"
    board.mkdir()
    (board / "b.kicad_pro").write_text("{}", encoding="utf-8")
    units = "".join(
        f'\t(symbol\n\t\t(lib_id "Transistor_FET:2N7002K")\n\t\t(at {10 * u} 10 0)\n'
        f'\t\t(unit {u})\n\t\t(property "Reference" "Q2" (at 0 0 0))\n'
        '\t\t(property "Value" "2N7002K" (at 0 0 0))\n'
        '\t\t(property "MPN" "2N7002K-7" (at 0 0 0) (hide yes))\n'
        '\t\t(property "LCSC Part #" "C85047" (at 0 0 0) (hide yes))\n'
        f'\t\t(pin "{u}" (uuid "q2{u}"))\n\t)\n'
        for u in (1, 2)
    )
    (board / "b.kicad_sch").write_text(
        f"(kicad_sch\n\t(version 20260306)\n\t(lib_symbols)\n{units})\n", encoding="utf-8")
    from kicadsanity import project as kproject

    p = kproject.read_project(board / "b.kicad_pro")
    plan = fixes.FixPlan(project=p.name)
    docs = fixes._Docs()
    standards.plan_in_project(plan, p, docs, m, [a])
    sch = docs.get(p.schematic.root_file).root
    q2 = [n for n in sch.find_all("symbol") if n.find("lib_id")]
    assert [(n.prop("LCSC Part #"), n.prop("Value")) for n in q2] == [("C15310", "FDV301N")] * 2
    assert [a.target for a in plan.actions if a.fixer == "F-STD"] == ["Q2", "Q2"]  # said once each


def test_an_exempt_board_gets_no_standard_parts_from_fix(tmp_path, monkeypatch):
    """robot-main, 2026-11-11: the scan raised no P-STD for the exempt board, but `kcs fix` still
    planned F-STD on it - five parts would have become the standard ones."""
    board = tmp_path / "b"
    board.mkdir()
    (board / "b.kicad_pro").write_text("{}", encoding="utf-8")
    (board / "b.kicad_sch").write_text("(kicad_sch\n\t(version 20260306)\n\t(lib_symbols)\n)\n",
                                       encoding="utf-8")  # fmt: skip
    from kicadsanity import project as kproject

    p = kproject.read_project(board / "b.kicad_pro")
    called = []
    monkeypatch.setattr(standards, "plan_in_project", lambda *a, **k: called.append(1))
    monkeypatch.setattr(standards, "merge", lambda roots: None)
    tables = SimpleNamespace(symbols={})
    fixes._plan_schematic_fixers(fixes.FixPlan(project=p.name), p, fixes._Docs(), None, tables,
                                 ["F-STD"])  # fmt: skip
    assert called == [1]  # not exempt: planned
    fixes.apply(standards.plan_exemption(board, True, "made in volume"), False, "exempt")
    fixes._plan_schematic_fixers(fixes.FixPlan(project=p.name), p, fixes._Docs(), None, tables,
                                 ["F-STD"])  # fmt: skip
    assert called == [1]  # exempt: not planned
