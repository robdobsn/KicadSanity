"""Search by MPN or keyword: local libraries first (indexed without a full parse, cached),
then LCSC / JLCPCB - offline here, the network call is a stand-in."""

import json

import pytest

from kicadsanity.parts import search

LIBRARY = """(kicad_symbol_lib
\t(version 20251024)
\t(generator "kicad_symbol_editor")
\t(symbol "LM358"
\t\t(property "Reference" "U")
\t\t(property "Value" "LM358")
\t\t(property "Footprint" "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
\t\t(property "Description" "Low-Power, Dual Operational Amplifiers")
\t\t(property "ki_keywords" "dual opamp")
\t\t(symbol "LM358_1_1"
\t\t\t(pin input line (at 0 0 0) (length 2.54) (name "+") (number "3"))
\t\t)
\t)
\t(symbol "LM2904"
\t\t(extends "LM358")
\t\t(property "Value" "LM2904")
\t\t(property "Description" "Dual Operational Amplifiers, automotive")
\t)
\t(symbol "NE555"
\t\t(property "Value" "NE555")
\t\t(property "Footprint" "Package_DIP:DIP-8_W7.62mm")
\t\t(property "Description" "Precision Timer \\"classic\\"")
\t\t(property "ki_keywords" "single timer")
\t)
)
"""


@pytest.fixture
def files(tmp_path):
    mine = tmp_path / "Mine.kicad_sym"
    mine.write_text(LIBRARY.replace('"NE555"', '"MY_TIMER"'), encoding="utf-8")
    stock = tmp_path / "Amplifier_Operational.kicad_sym"
    stock.write_text(LIBRARY, encoding="utf-8")
    return {mine: (search.YOURS, "Mine"), stock: (search.STOCK, "Amplifier_Operational")}


def test_local_search_ranks_names_first_and_yours_before_kicads(files):
    hits = search.search_local("lm358", files)
    assert [(h.tier, h.library, h.name) for h in hits] == [
        (search.YOURS, "Mine", "LM358"),
        (search.STOCK, "Amplifier_Operational", "LM358"),
    ]
    assert hits[0].footprint == "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"

    # words are ANDed and found in descriptions and keywords too
    names = [h.name for h in search.search_local("dual amplifiers", files)]
    assert set(names) == {"LM358", "LM2904"} and "NE555" not in names
    assert [h.name for h in search.search_local("timer", files)] == ["MY_TIMER", "NE555"]
    assert (
        search.search_local("", files) == [] and search.search_local("nothing-like-it", files) == []
    )

    # a derived symbol shows the footprint it inherits
    derived = next(h for h in search.search_local("LM2904", files) if h.tier == search.STOCK)
    assert derived.footprint == "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def test_the_index_is_cached_and_follows_the_file(files, monkeypatch):
    path = next(p for p in files if p.stem == "Mine")
    assert search.search_local("my_timer", files)
    calls = []
    real = search._index_file
    monkeypatch.setattr(search, "_index_file", lambda p: calls.append(p) or real(p))
    search.search_local("my_timer", files)
    assert calls == []  # answered from the cache
    path.write_text(LIBRARY.replace('"NE555"', '"OTHER_TIMER"'), encoding="utf-8")
    assert [h.name for h in search.search_local("timer", {path: files[path]})] == ["OTHER_TIMER"]
    assert calls == [path]  # the file changed: read again


JLC = {"code": 200, "data": {"componentPageInfo": {"total": 2, "list": [
    {"componentCode": "C7950", "componentModelEn": "LM358DR2G", "componentBrandEn": "onsemi",
     "componentSpecificationEn": "SOIC-8", "describe": "dual op amp", "stockCount": 848908,
     "componentLibraryType": "base", "dataManualUrl": "https://example.com/d.pdf"},
    {"componentCode": "C5423", "componentModelEn": "LM358DR", "componentBrandEn": "TI",
     "componentSpecificationEn": "SOIC-8", "describe": "dual op amp", "stockCount": 0,
     "componentLibraryType": "expand", "dataManualUrl": None},
]}}}  # fmt: skip


def test_online_search_answers_with_lcsc_numbers():
    asked = []

    def post(url, body, content_type, timeout):
        asked.append((url, json.loads(body)))
        return JLC

    hits = search.search_lcsc("LM358", post=post)
    assert asked == [(search.JLC_SEARCH, {"keyword": "LM358", "currentPage": 1, "pageSize": 12})]
    assert [(h.lcsc, h.name, h.basic, h.stock) for h in hits] == [
        ("C7950", "LM358DR2G", True, 848908), ("C5423", "LM358DR", False, 0),
    ]  # fmt: skip
    assert hits[0].manufacturer == "onsemi" and hits[0].package == "SOIC-8"


def test_the_other_endpoint_is_asked_when_the_first_fails_and_failure_is_reported(files):
    def post(url, body, content_type, timeout):
        if url == search.JLC_SEARCH:
            raise search.SearchError("blocked")
        return {"result": {"lists": {"lcsc": [
            {"title": "LM358DR", "description": "", "lcsc": {"number": "C5423"}},
            {"title": "UNRELATED", "description": "", "lcsc": {"number": "C1"}},
        ]}}}  # fmt: skip

    assert [(h.lcsc, h.name) for h in search.search_lcsc("lm358", post=post)] == [
        ("C5423", "LM358DR")
    ]  # the fuzzy endpoint's unrelated results are dropped

    def dead(url, body, content_type, timeout):
        raise search.SearchError("no network")

    class Env:  # only what local_files() asks of it
        @staticmethod
        def global_tables():
            class Tables:
                symbols = {}

            return Tables

    hits, problems = search.search("lm358", Env, [next(iter(files)).parent], post=dead)
    assert [h.name for h in hits][:1] == ["LM358"]  # local results still come
    assert problems and "could not be searched" in problems[0]
