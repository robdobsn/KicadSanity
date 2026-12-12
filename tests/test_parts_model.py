"""Adding a 3D model to a library footprint: placement, checks, plan, provenance, pictures."""

import tomllib

import pytest

from conftest import commit_all
from kicadsanity import embed, fixes, kicadenv, manifest, sexpr, stepgeom
from kicadsanity.parts import addmodel, place3d

FOOTPRINT = """(footprint "MODULE"
\t(version 20241229)
\t(generator "pcbnew")
\t(layer "F.Cu")
\t(property "Reference" "REF**" (at 0 -8 0) (layer "F.SilkS"))
\t(property "Value" "MODULE" (at 0 8 0) (layer "F.Fab"))
\t(attr smd)
\t(fp_rect (start -10 -5) (end 10 5) (stroke (width 0.1) (type solid)) (fill no) (layer "F.Fab"))
\t(pad "1" smd rect (at -9 -4) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t(pad "2" smd rect (at 9 4) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t(embedded_fonts no)
)
"""


def _step(points) -> bytes:
    """A STEP file as far as ``stepgeom`` reads one: points, and vertices that use them."""
    lines = ["ISO-10303-21;", "DATA;", "#1=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));"]
    for n, (x, y, z) in enumerate(points, start=10):
        lines.append(f"#{n}=CARTESIAN_POINT('',({x},{y},{z}));")
        lines.append(f"#{n + 1000}=VERTEX_POINT('',#{n});")
    return ("\n".join(lines) + "\nENDSEC;\nEND-ISO-10303-21;\n").encode()


def _module(y_up: bool = True):
    """A 20 x 10 mm board 1 mm thick with a small 4 x 4 x 3 mm can on top, drawn with Y as
    'up' (as many vendor models are) and its origin well away from its middle."""
    slab = [(x, y, z) for x in (5, 25) for y in (0, 1) for z in (-3, 7)]
    can = [(x, y, z) for x in (8, 12) for y in (1, 4) for z in (0, 4)]
    return slab + can


def test_the_wide_side_goes_down_and_the_base_is_centred_on_the_body():
    data = _step(_module())
    body = place3d.body_of(sexpr.parse(FOOTPRINT).root)
    assert body.basis == "F.Fab" and body.size == (20.0, 10.0) and not body.through_hole
    found = place3d.candidates(stepgeom.bounding_box(data), body, 4, stepgeom.vertices(data))

    best, twin = found[0], found[1]
    assert best.label.startswith("Y up") and twin.label.startswith("Y up")
    assert {best.rotate[2], twin.rotate[2]} == {0.0, 180.0}  # geometry cannot tell these apart
    assert best.score == twin.score and best.fit == pytest.approx(1.0)
    assert best.size == (20.0, 10.0, 4.0)
    assert best.offset[2] == 0.0  # the underside (y = 0 in the file) sits on the board
    # centred: the slab's middle (x 15, z 2 in the file; z becomes -y when Y is stood up) lands
    # on the body's middle (0, 0)
    assert best.rotate == (-90.0, 0.0, 0.0) and best.offset[:2] == (-15.0, 2.0)
    assert all("down" not in p.label and "upside" not in p.label for p in found[:2])


def test_the_part_sits_on_its_largest_low_face_not_on_what_hangs_below():
    """Seen for real: a module drawn with something 0.8 mm below its PCB was stood on that,
    floating ~1 mm above the board. What hangs below the seat - through-hole pins, locating
    pegs, parts on a module's underside - belongs in or under the board."""
    body = place3d.body_of(sexpr.parse(FOOTPRINT).root)
    pegs = [(x, y, z) for x in (14, 16) for y in (-2.5, 0) for z in (1, 3)]  # small, below
    data = _step(_module() + pegs)
    best = place3d.candidates(stepgeom.bounding_box(data), body, 2, stepgeom.vertices(data))[0]
    assert best.label.startswith("Y up")
    assert best.offset[2] == 0.0  # the PCB's underside (y = 0) is on the board, pegs go below
    assert best.offset[:2] == (-15.0, 2.0)  # and it is still centred by the PCB, not the pegs

    # a lone spike below a block (no level low down spans the plan ... except the block's own
    # underside, which is the seat): the spike goes into the board, the block sits on it
    spike = [(x, y, z) for x in (0, 10) for y in (0, 3) for z in (0, 10)] + [(5, -4, 5)]
    data = _step(spike)
    stood = place3d.candidates(stepgeom.bounding_box(data), body, 24, stepgeom.vertices(data))
    y_up = next(p for p in stood if p.rotate == (-90.0, 0.0, 0.0))
    assert y_up.offset[2] == 0.0


def test_eight_to_choose_from_and_pad_rows_say_which_turn_is_likeliest():
    """Seen for real: a module footprint with a near-square courtyard (it hugs the pads, not
    the body) and two columns of pads. Only the 0/180 degree turns were offered - the wrong
    ones. Now: the likeliest way up in all four turns, then the same four flipped over; and
    two long pad rows say which way the long side of the part runs."""
    pads = "".join(
        f'\t(pad "{n}" smd rect (at {x} {-7.62 + 2.54 * i}) (size 2.7 2) (layers "F.Cu"))\n'
        for side, x in enumerate((-8, 8))
        for i, n in enumerate(range(1 + 7 * side, 8 + 7 * side))
    )
    module_fp = (
        '(footprint "M"\n\t(layer "F.Cu")\n\t(attr smd)\n'
        "\t(fp_rect (start -9.7 -9) (end 9.7 9) (stroke (width 0.05) (type solid)) (fill no)"
        ' (layer "F.CrtYd"))\n' + pads + ")\n"
    )
    body = place3d.body_of(sexpr.parse(module_fp).root)
    assert body.basis == "F.CrtYd" and body.rows_along == "y"  # two columns: rows run along y

    # a 21 x 17.8 mm module, 1 mm thick, a connector on top at one end; drawn Y-up
    board = [(x, y, z) for x in (0, 21) for y in (0, 1) for z in (0, 17.8)]
    usb = [(x, y, z) for x in (17, 22.5) for y in (1, 4) for z in (4, 13)]
    data = _step(board + usb)
    found = place3d.candidates(stepgeom.bounding_box(data), body, points=stepgeom.vertices(data))
    assert len(found) == 8
    assert all(p.label.startswith("Y up") for p in found[:4])  # the four turns, right way up
    assert all(p.label.startswith("Y down") for p in found[4:])  # ... and flipped over
    assert {p.rotate[2] for p in found[:2]} == {90.0, 270.0}  # long side along the pad rows
    assert {p.rotate[2] for p in found[:4]} == {0.0, 90.0, 180.0, 270.0}
    assert all(p.offset[2] == 0.0 for p in found[:4])  # sitting on the board


def test_a_model_of_the_wrong_size_is_refused(tmp_path):
    fp = tmp_path / "MODULE.kicad_mod"
    fp.write_text(FOOTPRINT, encoding="utf-8")
    step = tmp_path / "inch.step"
    step.write_bytes(_step([(x * 25.4, y * 25.4, z * 25.4) for x, y, z in _module()]))
    found = addmodel.look(fp, step)
    assert found.record.blocked
    assert any(c.id == "M-SIZE" and "wrong units" in c.text for c in found.record.checks)
    assert not addmodel.plan(found, 1, tmp_path).edits


def test_plan_links_places_and_records_where_it_came_from(tmp_path):
    """The model goes into the library's .3dshapes folder as a file, and the footprint links to
    it through the library's path variable - never embedded (GUIDELINES section 2)."""
    library = tmp_path / "PartsLib"
    (library / "PartsLib.pretty").mkdir(parents=True)
    fp = library / "PartsLib.pretty" / "MODULE.kicad_mod"
    fp.write_text(FOOTPRINT, encoding="utf-8")
    m = manifest.Manifest(footprint_target="PartsLib.pretty", variable="PARTS_LIB")
    (library / manifest.FILE).write_text(manifest.text(m), encoding="utf-8")
    commit_all(library)
    step = tmp_path / "downloads" / "my module v3.step"
    step.parent.mkdir()
    step.write_bytes(_step(_module()))

    found = addmodel.look(fp, step)
    assert not found.record.blocked and found.pad_one == "top left"
    plan = addmodel.plan(found, 1, library)
    assert fixes.gate_problems(list(plan.edits)) == []
    fixes.apply(plan)

    root = sexpr.load(fp).root
    model = root.find("model")
    assert model.arg(0) == "${PARTS_LIB}/PartsLib.3dshapes/my_module_v3.step"
    assert model.find("rotate").find("xyz").atoms() == ["-90", "0", "0"]
    assert model.find("offset").find("xyz").atoms() == ["-15", "2", "0"]
    stored = library / "PartsLib.3dshapes" / "my_module_v3.step"
    assert stored.read_bytes() == step.read_bytes()  # byte for byte
    assert embed.read_embedded(root) == []

    ledger = tomllib.loads((library / "parts-provenance.toml").read_text(encoding="utf-8"))
    entry = ledger["footprint:PartsLib/MODULE/model"]
    assert entry["origin"] == "my module v3.step"  # the name - never the user's folders
    assert "downloads" not in str(entry) and len(entry["sha256"]) == 64
    assert "M-FIT pass" in entry["checks"]

    # replacing it later takes the old model's data out again
    commit_all(library, "model")
    newer = tmp_path / "downloads" / "v4.step"
    newer.write_bytes(_step(_module()) + b"\n")
    again = addmodel.look(fp, newer)
    assert any(c.id == "M-REPLACES" for c in again.record.checks)
    fixes.apply(addmodel.plan(again, 1, library))
    links = [m.arg(0) for m in sexpr.load(fp).root.find_all("model")]
    assert links == ["${PARTS_LIB}/PartsLib.3dshapes/v4.step"]
    assert (library / "PartsLib.3dshapes" / "v4.step").read_bytes() == newer.read_bytes()


def test_a_library_with_no_path_variable_gets_no_model(tmp_path):
    """Without a path variable the footprint could only point at the file by a path that
    works on one computer: nothing is written, and the reason is given."""
    library = tmp_path / "PartsLib"
    (library / "PartsLib.pretty").mkdir(parents=True)
    fp = library / "PartsLib.pretty" / "MODULE.kicad_mod"
    fp.write_text(FOOTPRINT, encoding="utf-8")
    step = tmp_path / "m.step"
    step.write_bytes(_step(_module()))
    plan = addmodel.plan(addmodel.look(fp, step), 1, library)
    assert plan.empty and "names no path variable" in plan.skipped[0].description


def test_kicad_draws_every_candidate(tmp_path):
    env = kicadenv.discover()
    fp = tmp_path / "MODULE.kicad_mod"
    fp.write_text(FOOTPRINT, encoding="utf-8")
    step = tmp_path / "m.step"
    step.write_bytes(_step(_module()))  # not a solid KiCad can show: the board is still drawn
    found = addmodel.look(fp, step, limit=2)
    pictures, problems = addmodel.pictures(env, found, tmp_path / "pics")
    assert not problems
    assert sorted(p.path.name for p in pictures) == [
        "candidate1_angle.png",
        "candidate1_side.png",
        "candidate1_top.png",
        "candidate2_angle.png",
        "candidate2_side.png",
        "candidate2_top.png",
    ]  # fmt: skip  (side = edge-on: is it sitting ON the board?)
    assert all(p.path.stat().st_size > 1000 for p in pictures)
