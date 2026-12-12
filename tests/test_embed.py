from pathlib import Path

import pytest

from kicadsanity import embed, sexpr

FOOTPRINT = (
    '(footprint "X"\n'
    '\t(layer "F.Cu")\n'
    '\t(pad "1" smd rect\n'
    "\t\t(at 0 0)\n"
    "\t)\n"
    "\t(embedded_fonts no)\n"
    '\t(model "${KIPRJMOD}/models/x.step"\n'
    "\t\t(offset\n"
    "\t\t\t(xyz 1 2 3)\n"
    "\t\t)\n"
    "\t)\n"
    ")\n"
)


def test_murmur3_reference_vectors():
    # public MurmurHash3_x64_128 test vectors
    assert embed.murmur3_x64_128(b"", 0) == (0, 0)
    h1, h2 = embed.murmur3_x64_128(b"hello", 0)
    assert f"{h1:016x}{h2:016x}" == "cbd8a7b341bd9b025b1e906a48ae1d19"


def test_legacy_and_current_agree_only_without_a_partial_block():
    assert embed.kicad_checksum(b"x" * 32) == embed.kicad_checksum(b"x" * 32, legacy_v1=True)
    assert embed.kicad_checksum(b"x" * 33) != embed.kicad_checksum(b"x" * 33, legacy_v1=True)


def test_embed_model_repoints_existing_model_and_roundtrips():
    payload = bytes(range(256)) * 40 + b"tail"
    doc = sexpr.parse(FOOTPRINT)
    embed.embed_model(doc.root, "x.step", payload, replace_ref="${KIPRJMOD}/models/x.step")
    text = doc.dumps()

    again = sexpr.parse(text).root
    assert again.find("model").arg(0) == "kicad-embed://x.step"
    assert again.find("model").find("offset").find("xyz").atoms() == ["1", "2", "3"]  # kept
    (f,) = embed.read_embedded(again)
    assert (f.name, f.type, f.data) == ("x.step", "model", payload)
    assert f.checksum_kind == "legacy"  # the only form every KiCad version accepts
    # block sits before the model entry, each base64 line is at most 76 characters
    assert text.index("(embedded_files") < text.index("(model")
    data_lines = text[text.index("(data |") + 7 : text.index("|\n")].split("\n")
    assert all(len(line.strip()) <= 76 for line in data_lines)


def test_embed_model_adds_model_entry_and_replaces_same_name():
    doc = sexpr.parse('(footprint "X"\n\t(layer "F.Cu")\n)\n')
    embed.embed_model(doc.root, "a.step", b"one")
    embed.embed_model(doc.root, "a.step", b"two!")
    root = sexpr.parse(doc.dumps()).root
    assert [f.data for f in embed.read_embedded(root)] == [b"two!"]
    assert root.find("model").arg(0) == "kicad-embed://a.step"


DEMO = Path(r"C:\Program Files\KiCad\10.0\share\kicad\demos\vme-wren\wren.pretty")


@pytest.mark.skipif(not DEMO.is_dir(), reason="KiCad demo libraries not installed")
def test_checksums_of_kicad_written_files_are_reproduced():
    kinds = set()
    for mod in sorted(DEMO.glob("IND_*.kicad_mod")):
        for f in embed.read_embedded(sexpr.load(mod).root):
            kinds.add(f.checksum_kind)
    assert kinds and "bad" not in kinds
