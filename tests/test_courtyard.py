"""Courtyards that are only an import marker (seen on EasyEDA imports)."""

from kicadsanity import courtyard, fixes, sexpr

PAD = '(pad "{n}" smd rect (at {x} 0) (size 0.8 0.9) (layers "{s}.Cu" "{s}.Mask" "{s}.Paste"))'
MARKER = '(fp_rect (start 0.25 -0.25) (end -0.25 0.25) (stroke (width 0.05) (type default)) ' \
         '(fill no) (layer "{layer}"))'  # fmt: skip
SILK = '(fp_line (start -1.39 -0.71) (end 1.39 0.71) (stroke (width 0.1) (type default)) ' \
       '(layer "{s}.SilkS"))'  # fmt: skip


def footprint(side: str = "F", courtyard_layer: str = "F.CrtYd", pads: int = 2, extra: str = ""):
    body = [PAD.format(n=n + 1, x=-0.7 + 1.4 * n, s=side) for n in range(pads)]
    text = (
        f'(footprint "C0603"\n\t(layer "{side}.Cu")\n\t'
        + "\n\t".join(body + [MARKER.format(layer=courtyard_layer), extra])
        + "\n)"
    )
    return sexpr.parse(text).root


def test_a_marker_on_the_wrong_side_is_called_out_and_replaced():
    fp = footprint(side="B", courtyard_layer="F.CrtYd", extra=SILK.format(s="B"))
    said = courtyard.problem(fp)
    assert "only a marker (0.50 x 0.50 mm; the pads alone span 2.20 x 0.90 mm)" in said
    assert "wrong side" in said

    done = courtyard.rebuild(fp)
    # pads + 0.25 mm, silkscreen not counted: what KiCad's importer makes for front-side parts
    assert done == "courtyard 2.70 x 1.40 mm drawn round the pads, 0.25 mm clear, on B.CrtYd"
    assert courtyard.problem(fp) == ""
    layers = [n.get("layer") for n in fp.find_all("fp_rect")]
    assert layers == ["B.CrtYd"]  # the marker is gone, from whichever side it was on
    assert sexpr.parse(fp.dumps()).root.find("fp_rect") is not None  # still a valid file


def test_a_courtyard_somebody_drew_is_left_alone():
    """Seen for real: hand-made connector footprints whose shield tabs stick out of the
    courtyard. Smaller than the pads in one direction is a person's decision, not a marker."""
    drawn = ('(fp_rect (start -1.0 -0.7) (end 1.0 0.7) (stroke (width 0.05) (type default)) '
             '(fill no) (layer "F.CrtYd"))')  # fmt: skip
    fp = sexpr.parse(
        '(footprint "X" (layer "F.Cu") ' + PAD.format(n=1, x=-0.7, s="F")
        + PAD.format(n=2, x=0.7, s="F") + drawn + ")"
    ).root  # fmt: skip
    assert courtyard.problem(fp) == ""


def test_a_bare_test_pad_gets_a_courtyard_the_size_of_the_pad():
    fp = sexpr.parse(
        '(footprint "TP" (layer "F.Cu") (pad "1" smd circle (at 0 0) (size 1 1) '
        '(layers "F.Cu" "F.Mask")) ' + MARKER.format(layer="B.CrtYd") + ")"
    ).root
    assert "wrong side" in courtyard.problem(fp)
    assert courtyard.rebuild(fp).startswith("courtyard 1.00 x 1.00 mm on the pad itself")


def test_library_footprints_are_planned_and_written_with_an_undo_copy(tmp_path):
    from kicadsanity import undo

    good = tmp_path / "Good.kicad_mod"
    good.write_text(footprint(courtyard_layer="F.CrtYd", pads=0).dumps(), encoding="utf-8")
    bad = tmp_path / "Bad.kicad_mod"
    bad.write_bytes(footprint(courtyard_layer="B.CrtYd").dumps().replace("\n", "\r\n").encode())
    plan = fixes.plan_library_courtyards([good, bad])
    assert [a.target for a in plan.actions] == ["Bad"] and list(plan.edits) == [bad]
    before = bad.read_bytes()
    fixes.apply(plan, label="real courtyards")
    assert b'(layer "F.CrtYd")' in bad.read_bytes() and b"B.CrtYd" not in bad.read_bytes()
    assert b"\n" not in bad.read_bytes().replace(b"\r\n", b"")  # line endings kept
    assert fixes.plan_library_courtyards([bad]).empty  # doing it twice changes nothing
    undo.undo_last()
    assert bad.read_bytes() == before
