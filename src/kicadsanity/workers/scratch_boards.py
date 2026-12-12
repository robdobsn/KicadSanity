"""Many small boards, each holding one footprint - for pictures of a whole library at once
(PLAN-LIBVIEW). The same as scratch_board.py, in one run of KiCad's Python: starting it costs
nearly two seconds, which for hundreds of footprints is the whole time. Runs under KiCad's
bundled Python.

    python scratch_boards.py <job.json> <result.json>

job.json: [{"pretty": folder, "name": footprint name, "board": output .kicad_pcb}, ...]
result.json: {"made": [board, ...], "failed": [{"board": ..., "reason": ...}, ...]}

Deliberately plain Python: this file must run on whatever interpreter KiCad ships.
"""

import json
import sys

try:
    import wx

    wx.Log.EnableLogging(False)  # never a modal dialog (see swap_footprints.py)
except Exception:
    pass

import pcbnew  # noqa: E402

job_file, result_file = sys.argv[1], sys.argv[2]
with open(job_file, encoding="utf-8") as f:
    jobs = json.load(f)
io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
made, failed = [], []
for job in jobs:
    try:
        footprint = io.FootprintLoad(job["pretty"], job["name"])
        if footprint is None:
            failed.append({"board": job["board"], "reason": "footprint not found"})
            continue
        if not isinstance(footprint, pcbnew.FOOTPRINT):
            footprint = pcbnew.Cast_to_FOOTPRINT(footprint)
        board = pcbnew.BOARD()
        board.Add(footprint)
        footprint.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(100), pcbnew.FromMM(100)))
        footprint.Reference().SetVisible(False)
        footprint.Value().SetVisible(False)
        box = footprint.GetBoundingBox(False)
        grow = pcbnew.FromMM(job.get("margin", 2.0))
        outline = pcbnew.PCB_SHAPE(board)
        outline.SetShape(pcbnew.SHAPE_T_RECT)
        outline.SetStart(pcbnew.VECTOR2I(box.GetLeft() - grow, box.GetTop() - grow))
        outline.SetEnd(pcbnew.VECTOR2I(box.GetRight() + grow, box.GetBottom() + grow))
        outline.SetLayer(pcbnew.Edge_Cuts)
        outline.SetWidth(pcbnew.FromMM(0.1))
        board.Add(outline)
        pcbnew.SaveBoard(job["board"], board, True)
        made.append(job["board"])
    except Exception as e:  # one footprint that cannot be loaded must not stop the rest
        failed.append({"board": job["board"], "reason": "%s: %s" % (type(e).__name__, e)})

with open(result_file, "w", encoding="utf-8") as f:
    json.dump({"made": made, "failed": failed}, f)
