"""Plan: put a 3D model (a STEP file) into a LIBRARY footprint, embedded and placed.

    look(...)  -> what was found: the footprint's body, the model, the checks, the candidate
                  placements (best first). Reads only.
    plan(...)  -> a FixPlan that embeds the file in the footprint with the chosen placement
                  and records where it came from. Applied by the usual safe-write path, so the
                  library must be committed, and a shared library must be on a branch.

Boards that use the footprint learn about the change through P-FP-12 / F-REFRESH.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import embed, modellink, sexpr, stepgeom
from ..fixes import Action, FixPlan
from . import place3d, render
from .record import (
    FAIL,
    MODEL,
    PASS,
    PROVENANCE_FILE,
    WARN,
    Artifact,
    Check,
    PartRecord,
    Provenance,
    provenance_text,
)

BIG_FILE_MB = 8
FIXER = "A-MODEL"


@dataclass
class Look:
    footprint_file: Path
    step_file: Path
    record: PartRecord
    body: place3d.Body | None = None
    placements: list[place3d.Placement] = field(default_factory=list)
    pad_one: str = ""  # where pad 1 is in the pictures ("top left" ...), to tell twins apart
    existing_models: list[str] = field(default_factory=list)


def _pad_one(root: sexpr.SList, body: place3d.Body) -> str:
    pad = next((p for p in root.find_all("pad") if p.arg(0) in ("1", "A1")), None)
    if pad is None or pad.find("at") is None:
        return ""
    x, y = (float(v) for v in pad.find("at").atoms()[:2])
    cx, cy = body.centre
    third_w, third_h = body.size[0] / 6, body.size[1] / 6
    across = "left" if x < cx - third_w else "right" if x > cx + third_w else "middle"
    down = "top" if y < cy - third_h else "bottom" if y > cy + third_h else "middle"
    return f"{down} {across}" if (down, across) != ("middle", "middle") else "the middle"


def look(footprint_file: Path, step_file: Path, limit: int = 8) -> Look:
    checks: list[Check] = []
    prov = Provenance.of_file(step_file)
    name = re.sub(r"[^\w.\-+]", "_", step_file.name)
    record = PartRecord(footprint_file.stem, [Artifact(MODEL, name, step_file, prov)], checks)
    found = Look(footprint_file, step_file, record)

    try:
        root = sexpr.load(footprint_file).root
    except (OSError, sexpr.SexprError) as e:
        checks.append(Check("M-FOOTPRINT", FAIL, f"the footprint cannot be read: {e}"))
        return found
    found.existing_models = [m.arg(0) or "" for m in root.find_all("model")]
    if found.existing_models:
        old = ", ".join(found.existing_models)
        checks.append(Check("M-REPLACES", WARN, "the footprint already has a 3D model, which "
                            f"this one would replace: {old}"))  # fmt: skip

    data = step_file.read_bytes()
    if step_file.suffix.lower() not in (".step", ".stp"):
        checks.append(Check("M-FORMAT", FAIL, "not a STEP file (.step / .stp)"))
        return found
    box = stepgeom.bounding_box(data)
    if box is None:
        checks.append(Check("M-GEOMETRY", FAIL, "no geometry was found in the STEP file"))
        return found
    checks.append(Check("M-GEOMETRY", PASS, "x".join(f"{v:.2f}" for v in box.size) + " mm"))
    megabytes = len(data) / 1e6
    checks.append(
        Check("M-FILESIZE", WARN if megabytes > BIG_FILE_MB else PASS,
              f"{megabytes:.1f} MB - it is embedded in the footprint, and again in every board")
    )  # fmt: skip

    found.body = place3d.body_of(root)
    if found.body is None:
        checks.append(Check("M-BODY", FAIL, "the footprint has no outline and no pads to place "
                            "a model on"))  # fmt: skip
        return found
    found.pad_one = _pad_one(root, found.body)
    found.placements = place3d.candidates(box, found.body, limit, stepgeom.vertices(data))
    best = found.placements[0]
    long_model, long_body = max(best.size[:2]), max(found.body.size)
    # (also against the model's longest side however it stands: a model that only "fits" on
    # end, many times taller than the footprint is long, is not this part)
    if not 0.5 <= long_model / long_body <= 2.0 or max(box.size) > 4 * long_body:
        long_model = max(long_model, max(box.size))
        checks.append(
            Check("M-SIZE", FAIL, f"the model is {long_model:.1f} mm long, the footprint's body "
                  f"{long_body:.1f} mm: a different part, or the wrong units")
        )  # fmt: skip
    else:
        checks.append(Check("M-SIZE", PASS, "model and footprint are of a size"))
        status = PASS if best.fit >= 0.8 else WARN
        checks.append(
            Check("M-FIT", status, f"outline match {best.fit:.2f} against the footprint's "
                  f"{found.body.basis} ({found.body.size[0]:.2f} x {found.body.size[1]:.2f} mm)")
        )  # fmt: skip
    return found


def pictures(env, found: Look, out_dir: Path):
    return render.render_candidates(
        env, found.footprint_file, found.step_file, found.placements, out_dir
    )


def plan(found: Look, choice: int, library_root: Path) -> FixPlan:
    """Put the model into the library's .3dshapes folder and link the footprint to it, with
    placement number ``choice`` (1 = the first candidate). Never embedded (GUIDELINES 2)."""
    result = FixPlan(project=f"{library_root.name}: {found.footprint_file.stem}")
    if found.record.blocked or not found.placements:
        failed = [str(c) for c in found.record.checks if c.status == FAIL]
        result.skipped.append(Action(FIXER, found.footprint_file.stem, "; ".join(failed)))
        return result
    home = modellink.home_for(library_root, None, found.footprint_file.parent)
    if home.problem:
        result.skipped.append(Action(FIXER, found.footprint_file.stem, home.problem))
        return result
    placement = found.placements[choice - 1]
    artifact = found.record.of_kind(MODEL)

    with open(found.footprint_file, encoding="utf-8", newline="") as f:
        before = f.read()
    doc = sexpr.parse(before)
    for old in doc.root.find_all("model"):
        ref = old.arg(0) or ""
        doc.root.remove(old)
        if ref.startswith(embed.EMBED_SCHEME):  # its data goes with it (other files stay)
            embed.remove_embedded(doc.root, ref[len(embed.EMBED_SCHEME) :])
    block = doc.root.find("embedded_files")
    if block is not None and not block.find_all("file"):
        doc.root.remove(block)
    data = found.step_file.read_bytes()
    target = modellink.Placer(home, result.files).put(artifact.name, data)
    model = embed.add_model(doc.root, target)
    for head, values in (("offset", placement.offset), ("rotate", placement.rotate)):
        xyz = model.find(head).find("xyz")
        for index, value in enumerate(values):
            xyz.set_arg(index, f"{value:.4f}".rstrip("0").rstrip(".") or "0", quoted=False)
    result.edits[found.footprint_file] = (before, doc.dumps())
    result.actions.append(
        Action(FIXER, found.footprint_file.stem,
               f"3D model linked as {target} ({len(data) // 1024} KB), placed "
               f"{placement.label}: offset {placement.offset}, rotation "
               f"{placement.rotate}")
    )  # fmt: skip

    ledger = library_root / PROVENANCE_FILE
    old_text = ""
    if ledger.is_file():  # exactly as it is on disk (git on Windows may have made it CRLF)
        with open(ledger, encoding="utf-8", newline="") as f:
            old_text = f.read()
    key = f"footprint:{found.footprint_file.parent.stem}/{found.footprint_file.stem}/model"
    new_text = provenance_text(old_text, key, artifact.provenance, found.record.checks)
    result.edits[ledger] = (old_text, new_text)
    result.actions.append(Action(FIXER, PROVENANCE_FILE, f"recorded where it came from ({key})"))
    return result
