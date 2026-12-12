"""Export footprints from a board into a footprint library. Runs under KiCad's bundled Python.

    python export_footprints.py <board> <library.pretty> <job.json> <result.json>

job:    {"exports": [{"ref": "U2", "name": "LGA-8_..."}]}   (one ref per footprint name)
result: {"done": [{"ref", "name", "file"}], "failed": [{"ref", "reason"}]}

The board file is only read. Each footprint is copied, un-placed (front side, origin, no
rotation), stripped of its board identity (reference, link to the schematic) and saved with
KiCad's own library writer, exactly as KiCad's "export footprint to library" would.

Deliberately plain Python: this file must run on whatever interpreter KiCad ships.
"""

import json
import os
import sys

try:  # never let KiCad pop a blocking wx "Message" dialog (missing fonts etc.)
    import wx

    wx.Log.EnableLogging(False)
except Exception:
    pass

import pcbnew  # noqa: E402

board_path, library, job_path, result_path = sys.argv[1:5]
with open(job_path, encoding="utf-8") as f:
    job = json.load(f)

io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
board = pcbnew.LoadBoard(board_path)
os.makedirs(library, exist_ok=True)
done, failed = [], []
graveyard = []  # never let Python free footprints KiCad may still reference (see swap worker)

for item in job["exports"]:
    ref, name = item["ref"], item["name"]
    matches = [fp for fp in board.GetFootprints() if fp.GetReference() == ref]
    if len(matches) != 1:
        failed.append({"ref": ref, "reason": "%d footprints have this reference" % len(matches)})
        continue
    try:
        copy = matches[0].Duplicate(False)
    except TypeError:
        copy = matches[0].Duplicate()
    if not isinstance(copy, pcbnew.FOOTPRINT):
        copy = pcbnew.Cast_to_FOOTPRINT(copy)
    if not isinstance(copy, pcbnew.FOOTPRINT):
        failed.append({"ref": ref, "reason": "KiCad's scripting interface returned no footprint"})
        continue

    board.Add(copy)  # Flip() crashes on a footprint that is not on a board
    # pads on every copper layer ("*.Cu"): flipping one turns that into the board's own copper
    # layers (F.Cu B.Cu In1.Cu In2.Cu on a 4-layer board), so the library copy would have no
    # copper on a 6-layer board's inner layers - and no longer match the board's pads
    # (robot-proto-a, 2026-11-15: three back-side parts went into the library twice)
    all_cu = pcbnew.LSET.AllCuMask()
    every_layer = set(
        p.GetNumber() + "@" + str(i) for i, p in enumerate(copy.Pads())
        if all(p.GetLayerSet().Contains(layer) for layer in all_cu.Seq())
    )
    if copy.IsFlipped():
        copy.Flip(copy.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    for i, pad in enumerate(copy.Pads()):
        if pad.GetNumber() + "@" + str(i) in every_layer:
            layers = pad.GetLayerSet()
            for layer in all_cu.Seq():
                layers.AddLayer(layer)
            pad.SetLayerSet(layers)
    copy.SetOrientationDegrees(0)
    copy.SetPosition(pcbnew.VECTOR2I(0, 0))
    for pad in copy.Pads():
        pad.SetNetCode(0)
    copy.SetReference("REF**")
    copy.SetValue(name)
    copy.SetPath(pcbnew.KIID_PATH(""))
    copy.SetSheetname("")
    copy.SetSheetfile("")
    copy.SetLocked(False)
    copy.SetFPID(pcbnew.LIB_ID("", name))
    try:
        io.FootprintSave(library, copy)
        done.append({"ref": ref, "name": name, "file": os.path.join(library, name + ".kicad_mod")})
    except Exception as e:
        failed.append({"ref": ref, "reason": "KiCad could not save it: %s" % e})
    board.Remove(copy)
    copy.thisown = 0
    graveyard.append(copy)

with open(result_path, "w", encoding="utf-8") as f:
    json.dump({"done": done, "failed": failed}, f)
