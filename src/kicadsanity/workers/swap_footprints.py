"""Swap footprints on a board for library footprints. Runs under KiCad's bundled Python.

    python swap_footprints.py <board-in> <board-out> <job.json> <result.json>

job:    {"tolerance_mm": 0.25,
         "swaps": [{"ref", "library", "nickname", "name", "new_ref"?, "new_value"?}, ...]}
result: {"done": [{"ref", "new_ref", "fpid", "pad_map", "rotation", "max_error_mm", "moved_mm"}],
         "failed": [{"ref", "reason"}]}

A swap is only made if, with the new footprint placed, EVERY pad pairs up with an old pad
within the tolerance. Nets and pad numbers then follow the pads by position. Anything else
is reported as failed and the old footprint is left exactly as it was.

Deliberately plain Python: this file must run on whatever interpreter KiCad ships.
"""

import json
import sys

try:
    # KiCad reports things like a missing font through wxLog, which in this interpreter is a
    # modal "Message" dialog: it blocks the whole job until someone clicks OK. Never allow that.
    import wx

    wx.Log.EnableLogging(False)
except Exception:  # no wx in this interpreter: nothing to silence
    pass

import pcbnew  # noqa: E402

board_in, board_out, job_path, result_path = sys.argv[1:5]
with open(job_path, encoding="utf-8") as f:
    job = json.load(f)
TOL = pcbnew.FromMM(job.get("tolerance_mm", 0.25))

io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
board = pcbnew.LoadBoard(board_in)
done, failed, retry = [], [], []
graveyard = []  # removed footprints, kept alive on purpose (see below)


_templates = {}


def library_footprint(library, name):
    """A fresh copy (new UUIDs) of a library footprint.

    Each library footprint is loaded ONCE and kept alive: loading the same one repeatedly
    makes SWIG intermittently return a bare SwigPyObject instead of a FOOTPRINT (seen on the
    5th load with KiCad 10.0.1), which would abort the whole job.
    """
    key = (library, name)
    if key not in _templates:
        loaded = io.FootprintLoad(library, name)
        if loaded is not None and not isinstance(loaded, pcbnew.FOOTPRINT):
            loaded = pcbnew.Cast_to_FOOTPRINT(loaded)
        _templates[key] = loaded
    template = _templates[key]
    if template is None:
        return None
    try:
        copy = template.Duplicate(False)  # KiCad 10: Duplicate(addToParentGroup)
    except TypeError:
        copy = template.Duplicate()
    return copy if isinstance(copy, pcbnew.FOOTPRINT) else pcbnew.Cast_to_FOOTPRINT(copy)


def centres(fp):
    return [(p, p.GetPosition().x, p.GetPosition().y) for p in fp.Pads()]


def bbox_centre(items):
    xs = [i[1] for i in items]
    ys = [i[2] for i in items]
    return (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2


def fit(old, new):
    """Pair every new pad with the nearest old pad. Returns (pairs, worst distance) or None."""
    old_pads, new_pads = centres(old), centres(new)
    if len(old_pads) != len(new_pads):
        return None
    pairs, worst, used = [], 0, set()
    for npad, nx, ny in new_pads:
        distances = [
            (((nx - ox) ** 2 + (oy - ny) ** 2) ** 0.5, index)
            for index, (_, ox, oy) in enumerate(old_pads)
        ]
        best_d = min(d for d, _ in distances)
        # pads drawn on the same spot are all nearest: take a free one, the same number first.
        # An exposed pad and the paste-only pad at its centre (U1 on sound-main,
        # 2026-11-13) otherwise both claimed the first, and the part 'did not line up'.
        free = [i for d, i in distances if d - best_d <= 1 and i not in used]
        if not free or best_d > TOL:
            return None
        best = min(free, key=lambda i: old_pads[i][0].GetNumber() != npad.GetNumber())
        used.add(best)
        pairs.append((old_pads[best][0], npad))
        worst = max(worst, best_d)
    numbers = {}
    for opad, npad in pairs:  # one old number must always become the same new number
        if numbers.setdefault(opad.GetNumber(), npad.GetNumber()) != npad.GetNumber():
            return None
    return pairs, worst, numbers


def copy_text(src, dst):
    for call in (
        lambda: dst.SetVisible(src.IsVisible()),
        lambda: dst.SetPosition(src.GetPosition()),
        lambda: dst.SetTextAngle(src.GetTextAngle()),
        lambda: dst.SetTextSize(src.GetTextSize()),
        lambda: dst.SetTextThickness(src.GetTextThickness()),
    ):
        try:
            call()
        except Exception:  # cosmetic only
            pass


for swap in job["swaps"]:
    ref = swap["ref"]
    if retry:  # bindings already degraded: do not touch the board again in this process
        retry.append(swap)
        continue
    matches = [fp for fp in board.GetFootprints() if fp.GetReference() == ref]
    if len(matches) != 1:
        failed.append({"ref": ref, "reason": "%d footprints have this reference" % len(matches)})
        continue
    old = matches[0]
    try:
        new = library_footprint(swap["library"], swap["name"])
    except Exception as e:
        failed.append({"ref": ref, "reason": "cannot load %s: %s" % (swap["name"], e)})
        continue
    if new is None:
        failed.append({"ref": ref, "reason": "footprint %s not found" % swap["name"]})
        continue
    if not isinstance(new, pcbnew.FOOTPRINT):
        # KiCad's Python bindings degrade after a few swaps in one process and start
        # returning bare SwigPyObjects. Stop here; the caller re-runs the rest in a new process.
        retry.append(swap)
        continue
    new.SetFPID(pcbnew.LIB_ID(swap["nickname"], swap["name"]))

    # Flip() needs the footprint to be on a board (it crashes otherwise): add first.
    board.Add(new)
    new.SetPosition(old.GetPosition())
    if old.IsFlipped() != new.IsFlipped():
        new.Flip(new.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)

    candidates = []
    if not centres(old) and not centres(new):
        # a footprint with no pads (a logo, a graphic): nothing to line up - the fresh copy
        # takes the old one's place and angle (G2 on photogate, 2026-10-17, crashed here)
        new.SetOrientationDegrees(old.GetOrientationDegrees())
        candidates.append((False, 0, 0, new.GetPosition(), {}))
    for rotation in (0, 180, 90, 270) if not candidates else ():
        new.SetOrientationDegrees(old.GetOrientationDegrees() + rotation)
        ocx, ocy = bbox_centre(centres(old))
        ncx, ncy = bbox_centre(centres(new))
        new.Move(pcbnew.VECTOR2I(ocx - ncx, ocy - ncy))
        result = fit(old, new)
        if result is not None:
            pairs, worst, numbers = result
            identity = all(k == v for k, v in numbers.items())
            candidates.append((not identity, worst, rotation, new.GetPosition(), numbers))
    if not candidates:
        board.Remove(new)
        new.thisown = 0  # same rule as below: never let Python free a removed footprint
        graveyard.append(new)
        failed.append(
            {
                "ref": ref,
                "reason": "pads do not line up with %s (any rotation, "
                "%.2f mm tolerance)" % (swap["name"], pcbnew.ToMM(TOL)),
            }
        )
        continue

    # prefer a placement that keeps every pad number, then the tightest fit
    _, worst, rotation, position, numbers = sorted(candidates, key=lambda c: (c[0], c[1]))[0]
    new.SetOrientationDegrees(old.GetOrientationDegrees() + rotation)
    new.SetPosition(position)
    pairs, worst, numbers = fit(old, new)
    for opad, npad in pairs:
        npad.SetNet(opad.GetNet())

    # an importer's internal id is no designator: the caller may give a readable one
    new.SetReference(swap.get("new_ref") or old.GetReference())
    new.SetValue(swap.get("new_value") or old.GetValue())
    copy_text(old.Reference(), new.Reference())
    copy_text(old.Value(), new.Value())
    # the part's own data (MPN, supplier number ...) belongs to the part, not to the footprint
    # drawing: it moves across, or KiCad reports board and schematic as different
    try:
        for name, text in dict(old.GetFieldsText()).items():
            # an empty field comes across too: the symbol has it, and KiCad's schematic parity
            # reports any field a footprint lacks (J5 on photogate, 2026-10-17: the
            # refresh dropped an empty 'JLCPCB Mfr')
            if name in ("Reference", "Value"):
                continue
            existed = new.HasField(name)
            new.SetField(name, text)
            if not existed:
                try:
                    new.GetField(name).SetVisible(False)
                except Exception:  # cosmetic only
                    pass
    except Exception:  # an older KiCad without these calls: fields come with Update PCB
        pass
    new.SetPath(old.GetPath())
    new.SetSheetname(old.GetSheetname())
    new.SetSheetfile(old.GetSheetfile())
    new.SetLocked(old.IsLocked())
    if old.IsBoardOnly():
        new.SetBoardOnly(True)
    if old.IsDNP():
        new.SetDNP(True)
    # left out of the BOM is the schematic's choice (KiCad copies it onto the board): kept, or
    # the part would be back in the BOM until the next Update PCB (found 2026-10-03)
    if old.IsExcludedFromBOM():
        new.SetExcludedFromBOM(True)
    moved = old.GetPosition() - new.GetPosition()
    board.Remove(old)
    # Never let Python free a removed footprint. If it contains zones (every EasyEDA import
    # does: the body/lead outlines), KiCad's connectivity still points at them; freeing the
    # footprint corrupts memory - seen as SwigPyObject returns, then a crash in the zone fill.
    # This process is short-lived, so the leak is harmless.
    old.thisown = 0
    graveyard.append(old)
    done.append(
        {
            "ref": ref,
            "new_ref": swap.get("new_ref") or "",
            "fpid": "%s:%s" % (swap["nickname"], swap["name"]),
            "pad_map": numbers,
            "rotation": rotation,
            "max_error_mm": round(pcbnew.ToMM(int(worst)), 4),
            "moved_mm": [round(pcbnew.ToMM(moved.x), 4), round(pcbnew.ToMM(moved.y), 4)],
        }
    )

if done:
    # new pads differ in size: copper zones must be refilled or DRC reports stale clearances
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(board_out, board, True)  # True: leave project settings files alone

with open(result_path, "w", encoding="utf-8") as f:
    json.dump({"done": done, "failed": failed, "retry": retry}, f)
