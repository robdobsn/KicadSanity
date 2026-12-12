"""RoHS: what the distributor lists for the parts of a board. No network - the distributor is
played by small functions."""
# ruff: noqa: E501

from datetime import date

import pytest

from kicadsanity import partfields, rohs
from kicadsanity.parts import lcsc as lcsc_source
from kicadsanity.parts.search import LCSC, Hit


def test_part_numbers_are_found_whatever_the_field_is_called():
    """Seen on the user's boards: 'JLCPCB Part #', 'LCSC Part No', 'Mfr Part #', 'MFP', 'MFN'."""
    assert partfields.lcsc({"LCSC Part No": "C25804"}) == "C25804"
    assert partfields.lcsc({"JLCPCB Part #": " c25804 "}) == "C25804"
    assert partfields.lcsc({"lcsc_part": "C1"}) == ""  # too short to be a number
    assert partfields.lcsc({"LCSC": "see BOM"}) == ""  # not a number at all
    assert partfields.lcsc({"Value": "C25804"}) == ""  # only fields that are about it
    assert partfields.mpn({"Mfr Part #": "0603WAF1002T5E"}) == "0603WAF1002T5E"
    assert partfields.mpn({"MFP": "X", "MPN": "Y"}) == "Y"  # the plain name is preferred
    assert partfields.mpn({"MPN": "~", "Manufacturer_Part_Number": "Z"}) == "Z"  # empty marks
    assert partfields.manufacturer({"MFN": "UNI-ROYAL"}) == "UNI-ROYAL"
    assert partfields.manufacturer({"JLCPCB Mfr": "Yageo"}) == "Yageo"


def _answer(code="C25804", rohs_listed=True, cert=True, package="0603", stock=100, cat=1199,
            model="0603WAF1002T5E", params=None):  # fmt: skip
    params = params or {"Resistance": "10kΩ", "Tolerance": "±1%"}
    return {"code": 200, "result": {
        "productCode": code, "productModel": model, "brandNameEn": "UNI-ROYAL",
        "catalogName": "Chip Resistor - Surface Mount", "catalogId": cat,
        "encapStandard": package, "isEnvironment": rohs_listed, "isRohsCert": cert,
        "rohsCertList": [{"fileName": "RoHS certificate"}] if cert else [],
        "stockNumber": stock, "pdfUrl": "https://example.com/x.pdf",
        "prices": ["a great deal that is not kept"],
        "paramVOList": [{"paramNameEn": k, "paramValueEn": v} for k, v in params.items()],
    }}  # fmt: skip


def test_lookup_asks_once_and_keeps_the_answer_for_a_month():
    asked = []

    def get(url, timeout):
        asked.append(url)
        return _answer()

    day = date(2026, 9, 29)
    info = rohs.lookup("c25804", get=get, today=day)
    assert (info.code, info.mpn, info.rohs, info.certified, info.package) == (
        "C25804", "0603WAF1002T5E", True, True, "0603")  # fmt: skip
    assert info.status == rohs.CERTIFIED and info.params["Tolerance"] == "±1%"
    assert info.url.endswith("/C25804.html") and info.fetched == "2026-09-29"
    assert rohs.lookup("C25804", get=get, today=date(2026, 10, 20)).mpn == info.mpn
    assert len(asked) == 1  # from disk
    kept = (rohs.cache_home() / "C25804.json").read_text(encoding="utf-8")
    assert "prices" not in kept  # only what is used
    rohs.lookup("C25804", get=get, today=date(2026, 10, 30))  # 31 days: too old
    rohs.lookup("C25804", refresh=True, get=get, today=date(2026, 10, 30))
    assert len(asked) == 3


def test_a_number_the_distributor_does_not_know_and_one_it_cannot_be_asked_about():
    nobody = {"data": {"componentPageInfo": {"list": []}}}
    assert rohs.lookup("C999999999", get=lambda u, t: {"code": 200, "result": None},
                       post=lambda *a: nobody) is None  # fmt: skip
    assert (rohs.cache_home() / "C999999999.json").is_file()  # "not known" is an answer too

    def down(url, timeout):
        raise lcsc_source.SourceError("no network")

    with pytest.raises(lcsc_source.SourceError):
        rohs.lookup("C12345", get=down)


def _part(ref, value="10k", lcsc="", mpn="", symbol="Device:R", in_bom=True, dnp=False,
          footprint="Resistor_SMD:R_0603_1608Metric"):  # fmt: skip
    return {"ref": ref, "value": value, "lcsc": lcsc, "mpn": mpn, "symbol": symbol,
            "in_bom": in_bom, "dnp": dnp, "footprint": footprint, "manufacturer": ""}  # fmt: skip


def test_a_board_is_asked_about_once_per_different_part_and_sorted_worst_first():
    known = {
        "C25804": rohs._info("C25804", _answer()["result"], "2026-09-29"),
        "C111": rohs._info("C111", _answer("C111", cert=False)["result"], "2026-09-29"),
        "C222": rohs._info("C222", _answer("C222", rohs_listed=False)["result"], "2026-09-29"),
        "C333": None,
    }
    asked, progress = [], []

    def look(code):
        asked.append(code)
        if code == "C444":
            raise lcsc_source.SourceError("timed out")
        return known[code]

    parts = [
        _part("R1", lcsc="C25804"), _part("R2", lcsc="C25804"), _part("R10", lcsc="C25804"),
        _part("C1", "100nF", lcsc="C111"),
        _part("U1", "OLD-IC", lcsc="C222"),
        _part("U2", "MYSTERY", lcsc="C333"),
        _part("U3", "SLOW", lcsc="C444"),
        _part("D1", "LED", mpn="LTST-C191KRKT"),
        _part("D2", "LED", mpn="NOT-AT-LCSC"),
        _part("J1", "Conn"), _part("J2", "Conn"),
        _part("H1", "MountingHole", in_bom=False),
        _part("LOGO1", "logo", symbol=""),
    ]  # fmt: skip
    alt = rohs.Alternative("C900", "NEW-IC", "Maker", "SOIC-8", rohs.CERTIFIED, 50, "u", ["a"], [])
    report = rohs.check_parts(
        "Board", parts, look=look,
        find=lambda mpn: "C25804" if mpn == "LTST-C191KRKT" else "",
        suggest=lambda info, certified_only=False: [alt],
        progress=lambda done, total: progress.append((done, total)),
    )  # fmt: skip
    assert asked.count("C25804") == 2  # once for R1/R2/R10, once for D1 (found by its MPN)
    assert progress[-1] == (8, 8) and report.left_out == 2
    assert report.left_out_refs == ["H1", "LOGO1"]
    assert [(r.status, r.refs) for r in report.rows] == [
        (rohs.NOT_ROHS, ["U1"]),
        (rohs.NOT_FOUND, ["D2"]),
        (rohs.NOT_FOUND, ["U2"]),
        (rohs.NO_NUMBER, ["J1", "J2"]),
        (rohs.UNREACHABLE, ["U3"]),
        (rohs.LISTED, ["C1"]),
        (rohs.CERTIFIED, ["D1"]),
        (rohs.CERTIFIED, ["R1", "R2", "R10"]),
    ]
    by_ref = {r.refs[0]: r for r in report.rows}
    # a certificate is required by default: the part without one gets candidates too
    assert by_ref["U1"].alternatives == [alt] and by_ref["C1"].alternatives == [alt]
    assert not by_ref["R1"].alternatives
    assert by_ref["D1"].number == "C25804" and "manufacturer part" in by_ref["D1"].found_by
    assert by_ref["D1"].mpn == "LTST-C191KRKT" and by_ref["R1"].manufacturer == "UNI-ROYAL"
    assert "NOT-AT-LCSC" in by_ref["D2"].detail and by_ref["R1"].footprint == "R_0603_1608Metric"
    assert report.verdict == "not_rohs"
    assert report.summary == (
        "8 different parts (11 placed), 3 listed as RoHS, 1 of them without a certificate, "
        "1 NOT listed as RoHS, 4 could not be checked"
    )
    again = rohs.Report.from_dict(report.to_dict())
    assert again.rows == report.rows and again.left_out == 2
    text = report.markdown()
    assert "## NOT listed as RoHS (1)" in text and "could be C900 NEW-IC" in text


def test_verdicts_say_only_what_is_known():
    ok = rohs._info("C1234", _answer("C1234")["result"], "d")
    all_listed = rohs.check_parts("B", [_part("R1", lcsc="C1234")], look=lambda c: ok)
    assert all_listed.verdict == "listed"
    some_unknown = rohs.check_parts(
        "B", [_part("R1", lcsc="C1234"), _part("J1")], look=lambda c: ok
    )
    assert some_unknown.verdict == "incomplete"
    assert some_unknown.summary.endswith("1 listed as RoHS, 1 could not be checked")


def test_replacements_are_the_same_kind_and_package_listed_and_in_stock():
    old = rohs._info("C222", _answer("C222", rohs_listed=False, package="SOIC-8", cat=7,
                                     model="OLD", params={"Channels": "2", "Supply": "5V"})["result"], "d")  # fmt: skip
    shelf = {
        "C222": old,
        "C1": rohs._info("C1", _answer("C1", package="SOIC-8", cat=7, model="GOOD", stock=10,
                                       params={"Channels": "2", "Supply": "5V"})["result"], "d"),
        "C2": rohs._info("C2", _answer("C2", package="SOIC-8", cat=7, model="NEAR", stock=900, cert=False,
                                       params={"Channels": "2", "Supply": "3.3V"})["result"], "d"),
        "C3": rohs._info("C3", _answer("C3", package="DIP-8", cat=7, model="WRONGPKG")["result"], "d"),
        "C4": rohs._info("C4", _answer("C4", package="SOIC-8", cat=9, model="WRONGKIND")["result"], "d"),
        "C5": rohs._info("C5", _answer("C5", package="SOIC-8", cat=7, model="NOSTOCK", stock=0)["result"], "d"),
        "C6": rohs._info("C6", _answer("C6", package="SOIC-8", cat=7, model="ALSOBAD", rohs_listed=False)["result"], "d"),
        "C7": None,
    }  # fmt: skip
    queries = []

    def search(query, limit=12):
        queries.append(query)
        return [Hit(LCSC, shelf[c].mpn if shelf[c] else "?", "", lcsc=c) for c in shelf]

    found = rohs.alternatives(old, search=search, look=lambda c: shelf[c])
    assert queries == ["SOIC-8 2 5V"]
    assert [a.mpn for a in found] == ["GOOD", "NEAR"]  # fewest differences first
    assert found[0].differs == [] and found[0].same == ["Channels", "Supply"]
    assert found[1].differs == ["Supply: 3.3V (was 5V)"] and found[1].status == rohs.LISTED


def test_the_last_check_of_a_project_is_kept(tmp_path):
    pro = tmp_path / "B" / "B.kicad_pro"
    assert rohs.last_report(pro) is None
    ok = rohs._info("C1234", _answer("C1234")["result"], "d")
    report = rohs.check_parts("B", [_part("R1", lcsc="C1234")], look=lambda c: ok)
    rohs.save(pro, report)
    kept = rohs.last_report(pro)
    assert kept.rows == report.rows and kept.checked_at == report.checked_at


def test_a_maker_number_finds_its_distributor_number_only_on_an_exact_match():
    def search(query, limit=8):
        return [
            Hit(LCSC, "LTST-C191KRKT-X", "close but another part", lcsc="C1"),
            Hit(LCSC, "ltst-c191krkt", "the one", lcsc="C2"),
        ]

    assert rohs.find_by_mpn("LTST-C191KRKT", search=search) == "C2"
    assert rohs.find_by_mpn("LTST-C191", search=search) == ""


def test_a_part_lcsc_does_not_sell_is_looked_up_in_jlcpcbs_list():
    """Seen for real: C5159510 (Knowles SPK0641HT4H-1) - not in LCSC's shop, in JLCPCB's list."""
    jlc = {"data": {"componentPageInfo": {"list": [
        {"componentCode": "C51595100", "componentModelEn": "another", "rohsFlag": 0},
        {"componentCode": "C5159510", "componentModelEn": "SPK0641HT4H-1",
         "componentBrandEn": "Knowles", "componentSpecificationEn": "LGA-5", "rohsFlag": 1,
         "rohsUrl": None, "rohsFileId": None, "stockCount": 68},
    ]}}}  # fmt: skip
    posted = []

    def post(url, body, content_type, timeout):
        posted.append(body)
        return jlc

    info = rohs.lookup("C5159510", get=lambda u, t: {"code": 200, "result": None}, post=post)
    assert (info.mpn, info.manufacturer, info.source, info.status) == (
        "SPK0641HT4H-1", "Knowles", rohs.JLCPCB, rohs.LISTED)  # fmt: skip
    assert info.url == "https://jlcpcb.com/partdetail/C5159510"
    assert rohs.lookup("C5159510", get=None, post=None).source == rohs.JLCPCB  # kept on disk
    assert len(posted) == 1
    report = rohs.check_parts("B", [_part("U2", "MIC", lcsc="C5159510")], look=lambda c: info)
    assert report.rows[0].detail == (
        "listed as RoHS, no certificate on file (JLCPCB's list; LCSC does not sell it)"
    )


def test_test_points_solder_pads_and_the_like_are_left_out_and_named():
    parts = [
        _part("R1", lcsc="C1234"),
        _part(
            "TP1", "3v3", symbol="Connector:TestPoint", footprint="TestPoint:TestPoint_Pad_D1.0mm"
        ),
        _part(
            "J1",
            "V+",
            symbol="Connector:Conn_01x01",
            footprint="Connector_Wire:SolderWirePad_1x01_SMD_1.5x3mm",
        ),
        _part(
            "JP1",
            "SolderJumper",
            symbol="Jumper:SolderJumper_2_Open",
            footprint="Jumper:SolderJumper-2_P1.3mm_Open",
        ),
        _part("FID1", "Fiducial", symbol="Mechanical:Fiducial", footprint="Fiducial:Fiducial_1mm"),
        _part(
            "J2", "Conn_01x04", symbol="Connector:Conn_01x04", footprint="Connector_JST:JST_SH_1x04"
        ),
        _part("R9", "10k", lcsc="C1234", dnp=True),  # flagged do-not-populate: not on the board
    ]
    ok = rohs._info("C1234", _answer("C1234")["result"], "d")
    report = rohs.check_parts("B", parts, look=lambda c: ok)
    assert report.left_out_refs == ["FID1", "J1", "JP1", "R9", "TP1"]
    assert [(r.status, r.refs) for r in report.rows] == [
        (rohs.NO_NUMBER, ["J2"]),  # a real connector without a number IS reported
        (rohs.CERTIFIED, ["R1"]),
    ]
    assert "Left out, not bought parts (5): FID1, J1, JP1, R9, TP1" in report.markdown()


def test_a_replacement_never_differs_in_what_makes_it_fit():
    """Seen for real: the 4-pin JST SH header was offered its 3-pin and 5-pin sisters."""
    base = {
        "Number of PINs": "4P",
        "Pitch": "1mm",
        "Contact Material": "Copper alloy",
        "Color": "White",
    }
    old = rohs._info(
        "C1",
        _answer("C1", rohs_listed=False, package="SMD", cat=3, model="OLD", params=base)["result"],
        "d",
    )
    shelf = {
        "C2": rohs._info(
            "C2",
            _answer(
                "C2", package="SMD", cat=3, model="FIVE", params=base | {"Number of PINs": "5P"}
            )["result"],
            "d",
        ),
        "C3": rohs._info(
            "C3",
            _answer("C3", package="SMD", cat=3, model="WIDE", params=base | {"Pitch": "1.25mm"})[
                "result"
            ],
            "d",
        ),
        "C4": rohs._info(
            "C4",
            _answer(
                "C4",
                package="SMD",
                cat=3,
                model="BEIGE",
                params=base | {"Color": "Beige", "Contact Material": "Phosphor Bronze"},
            )["result"],
            "d",
        ),
    }

    def search(query, limit=12):
        return [Hit(LCSC, v.mpn, "", lcsc=k) for k, v in shelf.items()]

    found = rohs.alternatives(old, search=search, look=lambda c: shelf[c])
    assert [a.mpn for a in found] == ["BEIGE"]
    assert found[0].differs == [
        "Contact Material: Phosphor Bronze (was Copper alloy)",
        "Color: Beige (was White)",
    ]
    assert rohs.defining("Number of Rows") and rohs.defining("Resistance")
    assert not rohs.defining("Contact Plating") and not rohs.defining("Operating Temperature")


def test_where_a_certificate_is_required_listed_alone_is_not_enough():
    """2026-09-29: 'we are going to need to have components with certificates'."""
    cert = rohs._info("C1111", _answer("C1111")["result"], "d")
    bare = rohs._info("C2222", _answer("C2222", cert=False)["result"], "d")
    shelf = {"C1111": cert, "C2222": bare}
    asked = []

    def suggest(info, certified_only=False):
        asked.append((info.code, certified_only))
        return []

    parts = [_part("R1", lcsc="C1111"), _part("R2", lcsc="C2222")]
    needed = rohs.check_parts("B", parts, look=lambda c: shelf[c], suggest=suggest)
    assert (needed.verdict, needed.lamp, needed.label) == (
        "no_certificate",
        "amber",
        "1 no certificate",
    )
    assert asked == [("C2222", True)]  # only parts WITH a certificate are offered instead
    relaxed = rohs.check_parts("B", parts, look=lambda c: shelf[c], suggest=suggest,
                               certificate_required=False)  # fmt: skip
    assert (relaxed.verdict, relaxed.lamp, relaxed.label) == ("listed", "green", "all listed")
    assert len(asked) == 1
    only = rohs.check_parts("B", parts[:1], look=lambda c: shelf[c], suggest=suggest)
    assert (only.verdict, only.lamp, only.label) == ("listed", "green", "all certified")
    again = rohs.Report.from_dict(needed.to_dict())
    assert again.certificate_required and again.parts_key == needed.parts_key


def test_replacements_with_a_certificate_only():
    old = rohs._info(
        "C1", _answer("C1", cert=False, package="0603", cat=5, model="OLD")["result"], "d"
    )
    shelf = {
        "C2": rohs._info(
            "C2", _answer("C2", cert=False, package="0603", cat=5, model="BARE")["result"], "d"
        ),
        "C3": rohs._info(
            "C3", _answer("C3", cert=True, package="0603", cat=5, model="PROVEN")["result"], "d"
        ),
    }

    def search(query, limit=12):
        return [Hit(LCSC, v.mpn, "", lcsc=k) for k, v in shelf.items()]

    every = rohs.alternatives(old, search=search, look=lambda c: shelf[c])
    proven = rohs.alternatives(old, search=search, look=lambda c: shelf[c], certified_only=True)
    assert [a.mpn for a in every] == ["PROVEN", "BARE"] and [a.mpn for a in proven] == ["PROVEN"]


def test_what_the_dashboard_shows_of_the_last_check(tmp_path):
    pro = tmp_path / "B" / "B.kicad_pro"
    parts = [_part("R1", lcsc="C1111"), _part("R2", lcsc="C2222"), _part("U1", "IC", lcsc="C3333"),
             _part("J1", "Conn"), _part("TP1", symbol="Connector:TestPoint")]  # fmt: skip
    block, found = rohs.for_scan(pro, parts, True)
    assert block == {"lamp": "grey", "label": "not checked", "checked_at": ""}
    assert [(f[0], f[1]) for f in found] == [("P-ROHS-04", "info")]
    shelf = {
        "C1111": rohs._info("C1111", _answer("C1111")["result"], "d"),
        "C2222": rohs._info("C2222", _answer("C2222", cert=False, model="BARE")["result"], "d"),
        "C3333": rohs._info(
            "C3333", _answer("C3333", rohs_listed=False, model="OLD-IC")["result"], "d"
        ),
    }
    alt = rohs.Alternative("C900", "NEW-IC", "Maker", "SOIC-8", rohs.CERTIFIED, 50, "u")
    report = rohs.check_parts("B", parts, look=lambda c: shelf[c],
                              suggest=lambda info, certified_only=False: [alt])  # fmt: skip
    rohs.save(pro, report)
    block, found = rohs.for_scan(pro, parts, True)
    assert (block["lamp"], block["label"]) == ("red", "1 not RoHS, 1 no certificate, 1 unchecked")
    assert [(f[0], f[1], f[2]) for f in found] == [
        ("P-ROHS-01", "error", "U1"),
        ("P-ROHS-03", "warning", "J1"),
        ("P-ROHS-02", "warning", "R2"),
    ]
    assert found[0][3] == "C3333 OLD-IC is NOT listed as RoHS - could be replaced by C900 NEW-IC"
    # the policy of TODAY counts, not that of the day it was asked
    block, found = rohs.for_scan(pro, parts, False)
    assert block["label"] == "1 not RoHS, 1 unchecked" and len(found) == 2
    # a part given another number since: the check no longer describes the board
    changed = [dict(p) for p in parts]
    changed[0]["lcsc"] = "C4444"
    block, found = rohs.for_scan(pro, changed, True)
    assert (block["lamp"], block["label"]) == ("amber", "out of date")
    assert [f[0] for f in found] == ["P-ROHS-04"] and "parts changed" in found[0][3]
    # moving a test point changes nothing that was asked about
    assert rohs.parts_key(parts) == rohs.parts_key(parts[:4])


MOUSER_PART = {
    "MouserPartNumber": "713-102010550", "ManufacturerPartNumber": "102010550",
    "Manufacturer": "Seeed Studio", "ROHSStatus": "RoHS Compliant",
    "Category": "Development Boards & Kits - ARM", "AvailabilityInStock": "400",
    "ProductDetailUrl": "https://www.mouser.co.uk/ProductDetail/x", "DataSheetUrl": "",
}  # fmt: skip


def test_the_mouser_key_is_found_in_a_hand_written_file_and_never_shown(tmp_path, monkeypatch):
    from kicadsanity import config

    assert config.mouser_api_key() == ("", "")
    secrets = tmp_path / "config.local.toml"
    secrets.write_text(
        'mouser-search-api-key: abcd-1234-SECRET\nmouser-search-api-app-name: "Kicad Sanity"\n',
        encoding="utf-8",
    )  # as a user wrote theirs: colons, no quotes - not TOML, and it must still be read
    monkeypatch.setenv("KCS_SECRETS_FILE", str(secrets))
    assert config.mouser_api_key() == ("abcd-1234-SECRET", str(secrets))
    secrets.write_text('mouser_api_key = "in-toml-form"\n', encoding="utf-8")
    assert config.mouser_api_key()[0] == "in-toml-form"
    monkeypatch.setenv("KCS_MOUSER_API_KEY", "from-the-environment")
    assert config.mouser_api_key()[0] == "from-the-environment"


def test_mouser_is_asked_with_the_key_and_the_key_is_kept_out_of_everything():
    from kicadsanity.parts import mouser

    sent = []

    def post(url, body, timeout):
        sent.append((url, body))
        return {"Errors": [], "SearchResults": {"NumberOfResult": 1, "Parts": [MOUSER_PART]}}

    parts = mouser.search("713-102010550", "SECRET-KEY", post=post)
    assert sent[0][0].endswith("?apiKey=SECRET-KEY") and b"713-102010550" in sent[0][1]
    assert b"Exact" in sent[0][1] and b"SECRET-KEY" not in sent[0][1]
    assert mouser.exact("713-102010550", parts) is MOUSER_PART
    assert mouser.exact("102010550", parts) is MOUSER_PART  # by the maker's number too
    assert mouser.exact("102010", parts) is None
    assert mouser.rohs_state(MOUSER_PART) == (True, "RoHS Compliant")
    assert mouser.rohs_state({"ROHSStatus": "Not RoHS Compliant"}) == (False, "Not RoHS Compliant")
    assert mouser.rohs_state({"ROHSStatus": "RoHS Compliant By Exemption"})[0] is True
    assert mouser.rohs_state({"ROHSStatus": ""}) == (None, "")

    def refused(url, body, timeout):
        import urllib.error

        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

    with pytest.raises(lcsc_source.SourceError) as e:
        mouser.search("x", "SECRET-KEY", post=refused)
    assert "SECRET-KEY" not in str(e.value) and "not accepted" in str(e.value)
    with pytest.raises(lcsc_source.SourceError):
        mouser.search("x", "", post=post)  # no key: nobody is asked

    info = rohs.lookup_mouser("713-102010550", "SECRET-KEY", search=lambda n, k: [MOUSER_PART])
    assert (info.code, info.mpn, info.manufacturer, info.source, info.status) == (
        "713-102010550", "102010550", "Seeed Studio", rohs.MOUSER, rohs.LISTED)  # fmt: skip
    assert info.stated == "RoHS Compliant" and info.stock == 400 and "mouser.co.uk" in info.url
    kept = (rohs.cache_home() / "mouser-713-102010550.json").read_text(encoding="utf-8")
    assert "SECRET-KEY" not in kept
    again = rohs.lookup_mouser("713-102010550", "SECRET-KEY", search=None)  # from disk
    assert again.mpn == "102010550"
    assert rohs.lookup_mouser("NOPE-1", "SECRET-KEY", search=lambda n, k: []) is None


def test_who_is_asked_and_in_which_order():
    """LCSC by its number, Mouser by its number, LCSC by the maker's, Mouser by the maker's."""
    lcsc_part = rohs._info("C1234", _answer("C1234")["result"], "d")
    at_mouser = rohs._info("713-102010550", {
        "source": "Mouser", "productModel": "102010550", "brandNameEn": "Seeed Studio",
        "isEnvironment": True, "words": "RoHS Compliant", "page": "https://m/x"}, "d")  # fmt: skip
    silent = rohs._info("999-X", {"source": "Mouser", "isEnvironment": None, "words": ""}, "d")
    asked = []

    def look(code):
        asked.append(("lcsc", code))
        return {"C1234": lcsc_part}.get(code)

    def mouser(number):
        asked.append(("mouser", number))
        return {"713-102010550": at_mouser, "102010550": at_mouser, "999-X": silent}.get(number)

    parts = [
        _part("R1", lcsc="C1234") | {"mouser": "71-RES"},  # LCSC knows it: Mouser is not asked
        _part("U1", "XIAO", mpn="102010550") | {"mouser": "713-102010550"},
        _part("U2", "OTHER", mpn="102010550X"),  # nobody knows it
        _part("U3", "QUIET") | {"mouser": "999-X"},
        _part("U4", "GONE", lcsc="C9999") | {"mouser": "713-102010550"},  # LCSC no, Mouser yes
    ]
    report = rohs.check_parts("B", parts, look=look, find=lambda m: "", mouser=mouser,
                              suggest=lambda i, c=False: [])  # fmt: skip
    by = {r.refs[0]: r for r in report.rows}
    assert asked == [
        ("lcsc", "C1234"),
        ("mouser", "713-102010550"),
        ("mouser", "102010550X"),
        ("mouser", "999-X"),
        ("lcsc", "C9999"), ("mouser", "713-102010550"),
    ]  # fmt: skip
    assert (by["R1"].source, by["R1"].status) == ("LCSC", rohs.CERTIFIED)
    assert (by["U1"].source, by["U1"].number, by["U1"].status) == (
        "Mouser",
        "713-102010550",
        rohs.LISTED,
    )
    assert (
        by["U1"].detail == "listed as RoHS, no certificate on file (Mouser states: RoHS Compliant)"
    )
    assert by["U1"].url == "https://m/x" and by["U1"].manufacturer == "Seeed Studio"
    assert by["U2"].status == rohs.NOT_FOUND and by["U2"].detail == (
        "not known - asked LCSC about the maker's number 102010550X; "
        "Mouser about the maker's number 102010550X"
    )
    assert by["U3"].status == rohs.UNSTATED and "states nothing about RoHS" in by["U3"].detail
    assert (by["U4"].source, by["U4"].number) == ("Mouser", "713-102010550")
    assert report.source == "LCSC, JLCPCB and Mouser" and report.verdict == "incomplete"
    assert report.label == "2 no certificate, 2 unchecked"

    # without a key, a part that only has a Mouser number says why it could not be checked
    none = rohs.check_parts("B", [_part("U3", "QUIET") | {"mouser": "999-X"}], look=look)
    assert none.rows[0].status == rohs.NOT_FOUND
    assert "no Mouser API key is set" in none.rows[0].detail and none.source == "LCSC and JLCPCB"


def test_a_certificate_held_in_a_library_makes_a_part_certified(tmp_path):
    """2026-10-18: the MG0422F-RA magnetic connectors are known to no distributor, but
    Shared holds the maker's RoHS certificate - kept in the library, read by every board."""
    lib = tmp_path / "Lib"
    (lib / rohs.HELD_FOLDER).mkdir(parents=True)
    (lib / rohs.HELD_FOLDER / "MG0422F-RA_RoHS.pdf").write_bytes(b"%PDF-1.4")
    text = rohs.held_text("", {"mpn": "MG0422F-RA", "manufacturer": "Shenzhen Yiwei",
                               "document": "rohs-certificates/MG0422F-RA_RoHS.pdf"})  # fmt: skip
    text = rohs.held_text(text, {"mpn": "XYZ-1", "document": "rohs-certificates/gone.pdf"})
    (lib / rohs.HELD_FILE).write_text(text, encoding="utf-8")
    held = rohs.read_held([lib])
    assert held["mg0422fra"].path is not None and held["xyz1"].path is None

    def unknown(_code):
        return None

    report = rohs.check_parts(
        "B", [_part("J3", value="Conn_01x04", mpn="MG0422F-RA"),
              _part("J4", value="Conn_01x04", mpn="mg0422f-ra"),
              _part("U9", value="X", mpn="XYZ-1")],
        look=unknown, find=lambda m: "", held=held)  # fmt: skip
    rows = {r.refs[0]: r for r in report.rows}
    assert rows["J3"].status == rohs.CERTIFIED and rows["J3"].source == rohs.HELD
    assert "MG0422F-RA_RoHS.pdf" in rows["J3"].detail
    assert "certificate held in Lib: rohs-certificates/MG0422F-RA_RoHS.pdf" in report.markdown()
    # an entry whose document is not there does not count, and says so
    assert rows["U9"].status == rohs.NOT_FOUND and "is not there" in rows["U9"].detail


def test_an_empty_field_of_the_same_name_does_not_hide_a_number():
    """photogate D11 (2026-10-19): 'LCSC Part #' C5378737 beside an empty 'LCSC' read as no
    LCSC number at all - the two names read alike, and the empty one came last."""
    from kicadsanity import partfields

    assert partfields.lcsc({"LCSC Part #": "C5378737", "LCSC": "", "LCSC #": ""}) == "C5378737"
    assert partfields.lcsc({"LCSC": "", "LCSC Part #": "C5378737"}) == "C5378737"
    assert partfields.lcsc({"LCSC": "C1591", "LCSC Part #": "C98220"}) == "C1591"  # the first that says one
