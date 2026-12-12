"""Phase 0 spike (runs under KiCad's Python): footprint swap + placing embedded-model footprints.

    "<KiCad>/bin/python.exe" spikes/pcbnew_swap.py <board-in> <board-out> <ref> <lib.pretty> <fp-name> \
        [<embed-lib.pretty> <embed-fp-name>]
"""

import sys

import pcbnew

board_in, board_out, ref, lib, name = sys.argv[1:6]
io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
board = pcbnew.LoadBoard(board_in)


def describe(fp):
    pos = fp.GetPosition()
    pads = {p.GetNumber(): p.GetNetname() for p in fp.Pads()}
    return (
        f"{fp.GetReference()} {fp.GetFPIDAsString()} at=({pcbnew.ToMM(pos.x):.4f},{pcbnew.ToMM(pos.y):.4f}) "
        f"rot={fp.GetOrientationDegrees():g} side={'B' if fp.IsFlipped() else 'F'} pads={pads}"
    )


old = board.FindFootprintByReference(ref)
print("before:", describe(old))

new = io.FootprintLoad(lib, name)
new.SetFPID(
    pcbnew.LIB_ID(lib.replace("\\", "/").rstrip("/").split("/")[-1].removesuffix(".pretty"), name)
)
# GOTCHA: Flip() on a footprint that is not yet on a board is an access violation
# (it needs the board's layer stack) - so Add() first, then position/flip/rotate.
board.Add(new)
new.SetPosition(old.GetPosition())
if old.IsFlipped() != new.IsFlipped():
    new.Flip(new.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
new.SetOrientation(old.GetOrientation())
new.SetReference(old.GetReference())
new.SetValue(old.GetValue())
new.SetPath(old.GetPath())
unmatched = []
for pad in new.Pads():
    src = old.FindPadByNumber(pad.GetNumber())
    if src is None:
        unmatched.append(pad.GetNumber())
    else:
        pad.SetNet(src.GetNet())
board.Remove(old)
print("after: ", describe(new), "unmatched pads:", unmatched)

if len(sys.argv) >= 8:
    elib, ename = sys.argv[6:8]
    for i in range(2):
        fp = io.FootprintLoad(elib, ename)
        fp.SetReference(f"EMB{i + 1}")
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(100 + 5 * i), pcbnew.FromMM(80)))
        board.Add(fp)
    print("placed 2 footprints carrying an embedded model")

pcbnew.SaveBoard(board_out, board)
print("saved", board_out)
