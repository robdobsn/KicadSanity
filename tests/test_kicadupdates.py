"""What KiCad's Update PCB from Schematic would change, read before anyone runs it."""

from kicadsanity import kicadenv, kicadupdates, sexpr
from kicadsanity.project import read_project

NETLIST = """(export (version "E")
  (components
    (comp (ref "TP1") (value "TP") (footprint "TestPoint:TestPoint_Pad_D1.5mm")
      (fields (field (name "Description") "test point"))
      (property (name "exclude_from_bom")) (property (name "exclude_from_pos_files")))
    (comp (ref "J5") (value "Conn_01x04") (footprint "Connector_JST:JST_SH")
      (fields (field (name "LCSC Part #") "C160404"))
      (property (name "ki_fp_filters") (value "Connector*:*_1x??-1MP*"))))
  (nets
    (net (code "1") (name "GND")
      (node (ref "J5") (pin "1") (pinfunction "Pin_1") (pintype "passive"))
      (node (ref "J5") (pin "MP") (pinfunction "MountPin") (pintype "passive")))))
"""


def _board(tmp_path, tp_attrs: str, j5_mp_net: str, j5_lcsc: str) -> object:
    folder = tmp_path / "B"
    folder.mkdir(exist_ok=True)
    (folder / "B.kicad_pro").write_text("{}", encoding="utf-8")
    (folder / "B.kicad_sch").write_text('(kicad_sch (version 20260306) (uuid "r"))',
                                        encoding="utf-8")  # fmt: skip
    (folder / "B.kicad_pcb").write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
        '\t(footprint "TestPoint:TestPoint_Pad_D1.5mm" (layer "F.Cu") (at 0 0)\n'
        '\t\t(property "Reference" "TP1") (property "Value" "TP")\n'
        f'\t\t(property "Description" "test point") (attr {tp_attrs}))\n'
        '\t(footprint "Connector_JST:JST_SH" (layer "F.Cu") (at 5 0)\n'
        '\t\t(property "Reference" "J5") (property "Value" "Conn_01x04")\n'
        f'\t\t(property "LCSC Part #" "{j5_lcsc}")\n'
        '\t\t(property ki_fp_filters "Connector*:*_1x??-1MP*")\n'
        '\t\t(pad "1" smd rect (net "GND") (pinfunction "Pin_1") (pintype "passive"))\n'
        f'\t\t(pad "MP" smd rect{j5_mp_net} (pinfunction "MountPin") (pintype "passive"))))\n',
        encoding="utf-8")  # fmt: skip
    return read_project(folder / "B.kicad_pro")


def test_update_pcb_is_foreseen_from_kicads_netlist(tmp_path):
    """thermocouple, 2026-10-19: KiCad listed every symbol, marked the files modified
    and said nothing of what changed; on a finished board the answer must be 'nothing'."""
    net = sexpr.parse(NETLIST).root
    env = kicadenv.discover()
    project = _board(tmp_path, "exclude_from_pos_files exclude_from_bom", ' (net "GND")', "C160404")
    assert kicadupdates.board_changes(project, env, net) == []
    project = _board(tmp_path, "exclude_from_bom", "", "C999")  # the symbol says otherwise
    changes = {(c.ref, c.what) for c in kicadupdates.board_changes(project, env, net)}
    assert ("TP1", "now out of the position files") in changes
    assert ("J5", "pad MP net '(none)' -> 'GND'") in changes
    assert ("J5", "field 'LCSC Part #' 'C999' -> 'C160404'") in changes
    block = {"symbols": [], "board": [c.to_dict() for c in
                                      kicadupdates.board_changes(project, env, net)]}  # fmt: skip
    assert kicadupdates.label(block) == "3 board change(s)"
    assert kicadupdates.label({"symbols": [], "board": []}) == "nothing to change"
