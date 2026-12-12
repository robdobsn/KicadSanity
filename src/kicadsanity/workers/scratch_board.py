"""Make a small board that holds one library footprint, for rendering a picture of it.
Runs under KiCad's bundled Python.

    python scratch_board.py <library.pretty> <footprint name> <board-out> <margin mm>

Deliberately plain Python: this file must run on whatever interpreter KiCad ships.
"""

import sys

try:
    import wx

    wx.Log.EnableLogging(False)  # never a modal dialog (see swap_footprints.py)
except Exception:
    pass

import pcbnew  # noqa: E402

library, name, board_out, margin = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])

io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
footprint = io.FootprintLoad(library, name)
if footprint is None:
    sys.exit("footprint %s not found in %s" % (name, library))
if not isinstance(footprint, pcbnew.FOOTPRINT):
    footprint = pcbnew.Cast_to_FOOTPRINT(footprint)

board = pcbnew.BOARD()
board.Add(footprint)
footprint.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(100), pcbnew.FromMM(100)))
footprint.Reference().SetVisible(False)
footprint.Value().SetVisible(False)

box = footprint.GetBoundingBox(False)  # False: without the texts (KiCad 10: includeText)
grow = pcbnew.FromMM(margin)
outline = pcbnew.PCB_SHAPE(board)
outline.SetShape(pcbnew.SHAPE_T_RECT)
outline.SetStart(pcbnew.VECTOR2I(box.GetLeft() - grow, box.GetTop() - grow))
outline.SetEnd(pcbnew.VECTOR2I(box.GetRight() + grow, box.GetBottom() + grow))
outline.SetLayer(pcbnew.Edge_Cuts)
outline.SetWidth(pcbnew.FromMM(0.1))
board.Add(outline)

pcbnew.SaveBoard(board_out, board, True)
