"""Part numbers as links to their pages, and what hovering over a part shows (2026-10-21:
"C14486 for an LCSC part could actually be a link and go to the LCSC page")."""

from kicadsanity import partlinks, ui_components, ui_libview
from kicadsanity.libview import Entry


def test_each_number_goes_to_its_distributors_page():
    assert partlinks.url("lcsc", "c14486") == "https://www.lcsc.com/product-detail/C14486.html"
    assert partlinks.url("lcsc", "C9900015322") == "https://jlcpcb.com/partdetail/C9900015322"
    assert partlinks.url("lcsc", "not a number") == ""
    assert partlinks.url("mpn", "PCA9535CPW,118") == "https://www.lcsc.com/search?q=PCA9535CPW%2C118"
    assert partlinks.url("mouser", "595-TPS61023DRLR").endswith("/ProductDetail/595-TPS61023DRLR")
    found = partlinks.links({"LCSC #": "C14486", "Manufacturer Part": "NUP2105LT1G"})
    assert [(f["who"], f["text"]) for f in found] == [("lcsc", "C14486"), ("mpn", "NUP2105LT1G")]


def test_hovering_says_what_the_part_is():
    text = partlinks.hover("NUP2105L", "Dual line CAN bus protector", {
        "MPN": "NUP2105LT1G", "Manufacturer": "onsemi", "LCSC Part #": "C14486"},
        "Package_TO_SOT_SMD:SOT-23", "~")  # fmt: skip
    assert text.split("\n") == ["Dual line CAN bus protector", "Value: NUP2105L",
                                "onsemi NUP2105LT1G", "LCSC C14486", "Footprint: SOT-23"]
    assert partlinks.hover() == ""


def test_the_boards_parts_table_has_the_links_and_the_hover():
    record = {"ref": "D15", "value": "NUP2105L", "models": [], "anomalies": [],
              "symbol": None, "footprint": None,
              "fields": {"mpn": "NUP2105LT1G", "lcsc": "C14486", "manufacturer": "onsemi",
                         "description": "Dual line CAN bus protector"}}  # fmt: skip
    row = ui_components.rows_of([record], [])[0]
    assert row["part"] == "NUP2105LT1G C14486"
    assert row["links"][0]["url"] == "https://www.lcsc.com/product-detail/C14486.html"
    assert row["hover"].startswith("Dual line CAN bus protector\nValue: NUP2105L")


def test_the_librarys_rows_have_the_links_and_the_hover():
    e = Entry("part", "DSK34", description="[STD] Schottky diode 40V 3A",
              part_numbers={"MPN": "DSK34", "LCSC Part #": "C41029", "Manufacturer": "MDD"})
    row = ui_libview._row(0, e, {})
    assert [link["text"] for link in row["links"]] == ["C41029", "DSK34"]
    assert not any("C41029" in d for d in row["details"])  # a link now, not a line of text
    assert any(d == "Manufacturer: MDD" for d in row["details"])
    assert row["hover"].startswith("[STD] Schottky diode 40V 3A\nMDD DSK34")
