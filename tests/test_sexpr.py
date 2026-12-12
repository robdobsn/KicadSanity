import pytest

from kicadsanity import sexpr

SAMPLE = (
    "(kicad_pcb\r\n"
    "\t(version 20260206)\r\n"
    '\t(footprint "C0603"\r\n'
    '\t\t(layer "B.Cu")\r\n'
    '\t\t(uuid "80c91681")\r\n'
    '\t\t(property "Reference" "C2"\r\n'
    "\t\t\t(at 0 1.9 180)\r\n"
    "\t\t)\r\n"
    '\t\t(property "Value" "say \\"hi\\" (now)")\r\n'
    "\t\t(data |KLUv/QBY\r\n\t\t\tAAAB==|)\r\n"
    "\t)\r\n"
    ")\r\n"
)


def test_roundtrip_is_byte_identical():
    assert sexpr.parse(SAMPLE).dumps() == SAMPLE


def test_bom_and_tail_preserved():
    text = "﻿(a (b 1))\n\n"
    assert sexpr.parse(text).dumps() == text


def test_reading_helpers():
    root = sexpr.parse(SAMPLE).root
    assert root.head == "kicad_pcb"
    assert root.get("version") == "20260206"
    fp = root.find("footprint")
    assert fp.arg(0) == "C0603"
    assert fp.get("layer") == "B.Cu"
    assert fp.prop("Reference") == "C2"
    assert fp.prop("Value") == 'say "hi" (now)'
    assert fp.prop("Missing") is None
    assert fp.find("data").items[1].raw.startswith("|KLUv")
    assert [n.head for n in root.walk()][:3] == ["kicad_pcb", "version", "footprint"]


def test_set_prop_changes_only_that_value():
    doc = sexpr.parse(SAMPLE)
    assert doc.root.find("footprint").set_prop("Reference", "C99")
    assert doc.dumps() == SAMPLE.replace('"C2"', '"C99"')


def test_insert_after_matches_sibling_indent_and_newlines():
    doc = sexpr.parse(SAMPLE)
    fp = doc.root.find("footprint")
    fp.insert_after(sexpr.build("path", "/abc-123"), after=fp.find("uuid"))
    expected = SAMPLE.replace(
        '\t\t(uuid "80c91681")\r\n', '\t\t(uuid "80c91681")\r\n\t\t(path "/abc-123")\r\n'
    )
    assert doc.dumps() == expected


def test_remove_child():
    doc = sexpr.parse(SAMPLE)
    fp = doc.root.find("footprint")
    fp.remove(fp.find("uuid"))
    assert doc.dumps() == SAMPLE.replace('\t\t(uuid "80c91681")\r\n', "")


def test_quote_escapes():
    assert sexpr.quote('a"b\\c') == '"a\\"b\\\\c"'
    atom = sexpr.Atom(sexpr.quote('a"b\\c'))
    assert atom.value == 'a"b\\c'


@pytest.mark.parametrize("bad", ["(a (b)", "(a))", "x", "(a) (b)"])
def test_malformed_input_raises(bad):
    with pytest.raises(sexpr.SexprError):
        sexpr.parse(bad)
