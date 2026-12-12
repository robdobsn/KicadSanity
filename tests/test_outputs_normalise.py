"""What the outputs recorder leaves out of a file before comparing it: anything dated."""

from kicadsanity import outputs

X2 = (
    b"%TF.CreationDate,2026-10-17T14:26:28+01:00*%\n"
    b"%TF.ProjectId,x,y,rev?*%\n"
    b"G04 Created by KiCad (PCBNEW 10.0.1) date 2026-10-17 14:26:28*\n"
    b"D10*\n"
)
# Distance-Sensor, 2026-10-17: an export with the attributes written as comments made two
# empty layers read as changed between two exports ten minutes apart
X1 = (
    b"G04 #@! TF.CreationDate,2026-10-17T14:36:03+01:00*\n"
    b"G04 #@! TF.ProjectId,x,y,rev?*\n"
    b"G04 Created by KiCad (PCBNEW 10.0.1) date 2026-10-17 14:36:03*\n"
    b"D10*\n"
)


def test_gerber_dates_are_dropped_in_both_attribute_forms():
    assert outputs.normalised(X2, "gerber") == b"D10*\n"
    assert outputs.normalised(X1, "gerber") == b"D10*\n"


STATS = (
    b'{\n  "metadata": {\n    "date": "2026-10-17T14:26:58",\n    "generator": "KiCad"\n  },\n'
    b'  "board": {\n    "width": "48.2 mm",\n    "copper_area": "12.3 mm2"\n  },\n'
    b'  "drill_holes": [\n    {"x_size": "0.55 mm", "count": 4},\n'
    b'    {"x_size": "3.25 mm", "count": 2}\n  ]\n}\n'
)


def test_normalised_stats_still_read_as_json_despite_trailing_commas():
    from kicadsanity import outputs_detail

    # dropping the dated / area lines leaves a comma before a closing brace
    a = outputs.normalised(STATS, "stats")
    b = outputs.normalised(STATS.replace(b"48.2 mm", b"50.0 mm"), "stats")
    assert outputs_detail.describe("stats", a, a) == [outputs_detail.EQUIVALENT]
    assert outputs_detail.describe("stats", a, b) == ["board.width: 48.2 mm -> 50.0 mm"]
    # the drill-hole groups in another order: the same board
    swapped = STATS.replace(
        b'{"x_size": "0.55 mm", "count": 4},\n    {"x_size": "3.25 mm", "count": 2}',
        b'{"x_size": "3.25 mm", "count": 2},\n    {"x_size": "0.55 mm", "count": 4}',
    )
    assert swapped != STATS
    c = outputs.normalised(swapped, "stats")
    assert outputs_detail.describe("stats", a, c) == [outputs_detail.EQUIVALENT]
