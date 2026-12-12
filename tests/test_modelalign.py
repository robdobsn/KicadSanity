"""3D model alignment: geometry reading and the offset calculation."""

import pytest

from kicadsanity import modelalign, sexpr, stepgeom
from kicadsanity.stepgeom import BBox


def step_with_box(lo, hi, stray_point=(99.0, 99.0, 99.0)) -> bytes:
    """A minimal STEP-like file: 8 real vertices, plus a CARTESIAN_POINT that is not a vertex."""
    lines = ["ISO-10303-21;", "DATA;",
             "#1=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));"]  # fmt: skip
    n = 10
    for x in (lo[0], hi[0]):
        for y in (lo[1], hi[1]):
            for z in (lo[2], hi[2]):
                lines.append(f"#{n}=CARTESIAN_POINT('',({x},{y},{z}));")
                lines.append(f"#{n + 1}=VERTEX_POINT('',#{n});")
                n += 2
    lines.append(f"#{n}=CARTESIAN_POINT('',({stray_point[0]},{stray_point[1]},{stray_point[2]}));")
    return ("\n".join(lines) + "\nENDSEC;\nEND-ISO-10303-21;\n").encode()


def test_bounding_box_uses_vertices_not_every_point():
    box = stepgeom.bounding_box(step_with_box((-1.5, -2.15, -0.01), (4.5, 1.46, 4.25)))
    assert box.min == (-1.5, -2.15, -0.01) and box.max == (4.5, 1.46, 4.25)
    assert box.centre == pytest.approx((1.5, -0.345, 2.12))
    assert stepgeom.bounding_box(b"ISO-10303-21; nothing here") is None


def test_bounding_box_converts_metres_to_mm():
    data = step_with_box((0, 0, 0), (0.002, 0.001, 0.001)).replace(b".MILLI.", b"$")
    assert stepgeom.bounding_box(data).size == pytest.approx((2.0, 1.0, 1.0))


def footprint(layer: str, at: str, outline: tuple, rotate="0 0 0", offset="0 0 0") -> sexpr.SList:
    """``outline``: (x0, y0, x1, y1) of an upright rectangle, or its four corners."""
    if len(outline) == 4 and not isinstance(outline[0], tuple):
        x0, y0, x1, y1 = outline
        outline = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    corners = " ".join(f"(xy {x} {y})" for x, y in outline)
    return sexpr.parse(
        f'(footprint "X"\n\t(layer "{layer}")\n\t(at {at})\n'
        f'\t(zone\n\t\t(layer "User.3")\n\t\t(polygon\n\t\t\t(pts\n'
        f"\t\t\t\t{corners}\n"
        f"\t\t\t)\n\t\t)\n\t)\n"
        f'\t(model "kicad-embed://x.step"\n\t\t(offset\n\t\t\t(xyz {offset})\n\t\t)\n'
        f"\t\t(scale\n\t\t\t(xyz 1 1 1)\n\t\t)\n\t\t(rotate\n\t\t\t(xyz {rotate})\n\t\t)\n\t)\n)\n"
    ).root


# an off-centre model, like the JST connector: 6 x 3.61 mm, centred at (1.5, -0.345)
JST = BBox((-1.5, -2.15, -0.01), (4.5, 1.46, 4.25))


def test_back_side_part_rotated_180_matches_the_measured_board():
    # numbers from the old Mic board's CN5 (sound-mic, since removed): body outline
    # centred 0.151 mm "above" the origin
    fp = footprint("B.Cu", "145.0001 105.499 180", (142.0001, 103.5365, 148.0001, 107.1595))
    result = modelalign.align(fp, fp.find("model"), JST, has_through_holes=False)
    assert result.offset == pytest.approx((-1.5, 0.496, 0.01), abs=0.002)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_model_centre_lands_on_outline_centre_for_every_rotation(angle):
    """Put the footprint at each angle; the outline is where that rotation puts the body."""
    import math

    theta = math.radians(angle)
    body_local = (0.0, 0.151)  # where the body centre is, in the footprint's 3D frame (y up)
    # footprint frame -> board: rotate by the footprint angle, then flip y (board y is down)
    bx = 100 + body_local[0] * math.cos(theta) - body_local[1] * math.sin(theta)
    by = 50 - (body_local[0] * math.sin(theta) + body_local[1] * math.cos(theta))
    w, h = (6.0, 3.61) if angle % 180 == 0 else (3.61, 6.0)
    fp = footprint("F.Cu", f"100 50 {angle}", (bx - w / 2, by - h / 2, bx + w / 2, by + h / 2))
    result = modelalign.align(fp, fp.find("model"), JST, has_through_holes=False)
    # offset + model centre == body centre, in the footprint frame, whatever the angle
    assert (result.offset[0] + 1.5, result.offset[1] - 0.345) == pytest.approx(body_local, abs=1e-3)


@pytest.mark.parametrize("layer,angle", [("F.Cu", 30), ("F.Cu", -150), ("B.Cu", -120),
                                         ("B.Cu", 150)])
def test_model_centre_lands_on_outline_centre_at_any_angle(layer, angle):
    """Seen for real (robot-proto-a CN1, -120 on the back): an outline measured as a box on
    the board is the wrong size at such angles, so the model was left where the importer put
    it, ~2 mm off its pads. Measured in the footprint's axes it is the body's own size."""
    import math

    theta, flipped = math.radians(angle), layer == "B.Cu"
    body_local = (0.4, 0.151)  # body centre in the footprint's 3D frame (y up)

    def to_board(lx, ly):  # the inverse of modelalign.board_to_footprint_3d
        x, y = (lx, -ly) if flipped else (lx, ly)
        dx = x * math.cos(theta) - y * math.sin(theta)
        dy = x * math.sin(theta) + y * math.cos(theta)
        return 100 + dx, 50 - dy

    corners = tuple(to_board(body_local[0] + sx * 3.0, body_local[1] + sy * 1.805)
                    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)))  # fmt: skip
    fp = footprint(layer, f"100 50 {angle}", corners)
    result = modelalign.align(fp, fp.find("model"), JST, has_through_holes=False)
    assert not isinstance(result, str), result
    assert (result.offset[0] + 1.5, result.offset[1] - 0.345) == pytest.approx(body_local, abs=1e-3)


def test_model_rotation_is_taken_into_account():
    fp = footprint("F.Cu", "100 50", (98.195, 47, 101.805, 53), rotate="0 0 90")
    result = modelalign.align(fp, fp.find("model"), JST, has_through_holes=False)
    # KiCad applies Rz(-90): model centre (1.5, -0.345) -> (-0.345, -1.5)
    assert result.offset[:2] == pytest.approx((0.345, 1.5), abs=1e-3)


def test_refuses_when_sizes_disagree():
    fp = footprint("F.Cu", "100 50", (99, 49, 101, 51))  # 2 x 2 mm outline, 6 x 3.61 model
    assert "rotation may be wrong" in modelalign.align(fp, fp.find("model"), JST, False)
    bare = sexpr.parse('(footprint "X"\n\t(layer "F.Cu")\n\t(at 0 0)\n\t(model "m")\n)\n').root
    assert modelalign.align(bare, bare.find("model"), JST, False) is None  # nothing to judge by


def plain(offset: str, courtyard=(-3.25, -2.05, 3.25, 2.05), layer="F.Cu") -> sexpr.SList:
    """A footprint with no EasyEDA outline: two pads, a courtyard, the JST model."""
    x0, y0, x1, y1 = courtyard
    return sexpr.parse(
        f'(footprint "X" (layer "{layer}") (at 100 50 0)'
        f'(fp_rect (start {x0} {y0}) (end {x1} {y1}) (layer "{layer[0]}.CrtYd"))'
        '(pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu"))'
        '(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu"))'
        f'(model "kicad-embed://x.step" (offset (xyz {offset})) (scale (xyz 1 1 1)) '
        "(rotate (xyz 0 0 0))))"
    ).root


def test_without_an_outline_a_model_over_its_pads_is_left_alone():
    """2026-10-02: U1 and U14 on sound-main were 'cannot be made yet - no body
    outline' though both models sit right. Judged by the footprint itself: nothing to say."""
    fp = plain("-1.5 0.345 0.01")  # the JST body centred on the pads, on the board
    assert modelalign.align(fp, fp.find("model"), JST, False) is None


def test_without_an_outline_a_model_off_its_pads_is_put_on_its_courtyard():
    fp = plain("10 0 0.01")  # 10 mm to the side; the courtyard is the body's + 0.25 mm
    result = modelalign.align(fp, fp.find("model"), JST, False)
    # the model's centre (1.5, -0.345) lands on the courtyard's centre (0, 0)
    assert result.offset == pytest.approx((-1.5, 0.345, 0.01), abs=1e-3)


def test_without_an_outline_or_a_fitting_courtyard_it_says_what_is_wrong():
    fp = plain("10 0 0.01", courtyard=(-1.75, -0.75, 1.75, 0.75))  # courtyard round the pads only
    said = modelalign.align(fp, fp.find("model"), JST, False)
    assert said.startswith("the model sits 8.0 mm away from its pads")
    # an SMD body 3 mm in the air: put down when the courtyard is its size, else said
    floating = plain("-1.5 0.345 3")
    assert modelalign.align(floating, floating.find("model"), JST, False).offset[2] == 0.01
    floating = plain("-1.5 0.345 3", courtyard=(-1.75, -0.75, 1.75, 0.75))
    assert "above the board" in modelalign.align(floating, floating.find("model"), JST, False)


def test_through_hole_parts_keep_their_height():
    fp = footprint("F.Cu", "100 50", (97, 48.195, 103, 51.805), offset="0 0 1.25")
    result = modelalign.align(fp, fp.find("model"), JST, has_through_holes=True)
    assert result.offset[2] == 1.25


def through_hole(offset: str) -> sexpr.SList:
    """Like the B0505S on liquid-sensor: four pins in a row, no EasyEDA outline."""
    pads = "".join(f'(pad "{n}" thru_hole oval (at {x} 0) (size 1.6 1.6) (drill 1) (layers "*.Cu"))'
                   for n, x in ((1, -3.81), (2, -1.27), (3, 1.27), (4, 3.81)))  # fmt: skip
    return sexpr.parse(
        f'(footprint "X" (layer "F.Cu") (at 100 50 0){pads}'
        f'(model "x.step" (offset (xyz {offset})) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))'
    ).root


# the module's body (11.6 x 6 x 10.16 mm, resting on z = 0) and its four pins down to z = -4.1
B0505S = [(x, y, z) for x in (-5.8, 5.8) for y in (-3.0, 3.0) for z in (0.0, 10.16)] + [
    (x + dx, 0.0, z)
    for x in (-3.81, -1.27, 1.27, 3.81)
    for dx in (-0.25, 0.25)
    for z in (0.0, -4.1)
]
B0505S_BOX = BBox((-5.8, -3.0, -4.1), (5.8, 3.0, 10.16))


def test_a_sunk_through_hole_body_is_put_on_the_board():
    """2026-11-15: U17's model went through the PCB - the EasyEDA importer had given it
    the height of its pin tips (-4) as the height of its origin."""
    fp = through_hole("0 0 -4")
    result = modelalign.align(fp, fp.find("model"), B0505S_BOX, True, B0505S)
    assert result.offset == (0.0, 0.0, 0.0)
    modelalign.write_offset(fp.find("model"), result.offset)  # and once right, it stays right
    assert modelalign.align(fp, fp.find("model"), B0505S_BOX, True, B0505S) is None


def test_a_through_hole_body_above_the_board_is_left_there():
    fp = through_hole("0 0 1.5")  # on spacers, say
    assert modelalign.align(fp, fp.find("model"), B0505S_BOX, True, B0505S) is None


def test_write_offset_formats_like_kicad():
    fp = footprint("F.Cu", "100 50", (97, 48.195, 103, 51.805))
    modelalign.write_offset(fp.find("model"), (-1.5, 0.4962, 0.0))
    assert fp.find("model").find("offset").find("xyz").atoms() == ["-1.5", "0.4962", "0"]


def test_an_outline_left_behind_when_the_part_moved_is_not_trusted():
    """robot-main (KiCad 8): every EasyEDA outline 280 mm from its part - aligning to it would
    have moved every model off the board."""
    fp = footprint("F.Cu", "155.9 84.3 90", (155.65, -196.6, 156.15, -195.6))
    assert modelalign.align(fp, fp.find("model"), JST, False) is None  # judged without it
