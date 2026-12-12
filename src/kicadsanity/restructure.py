"""The guided restructure: the ordered steps that take a library to the canonical form.

Each step is worked out from the library's current findings (``structure``) and manifest,
evaluated as an ordinary plan, shown, and made with an undo entry. Steps come in a fixed
order because each one makes the next simpler: the manifest says where things go; splitting
gives the symbol target its final form; consolidation moves sub-libraries into targets;
linking makes the 3D models files in the library's .3dshapes folder; legacy files fold into
the target; registration makes KiCad see the result. What is left after that (stock
copies, unused parts, loose files nothing references) is reported for a person to decide -
never removed by a step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import manifest as manifest_mod
from . import structure

ORDER = ("manifest", "split", "consolidate", "link", "legacy", "register", "report")
TITLES = {
    "manifest": "Write the manifest",
    "split": "One symbol per file",
    "consolidate": "Move sub-libraries into their targets",
    "link": "Make the 3D models files in the library",
    "legacy": "Fold legacy .lib files into the target, then remove them",
    "register": "Register every sub-library in KiCad under its folder name",
    "report": "What is left for you to decide",
}
WHY = {
    "manifest": "The policy the other steps read: role, the few targets, exceptions.",
    "split": "KiCad 10's .kicad_symdir form; the nickname stays, nothing is relinked.",
    "consolidate": "Every known board is pointed at the target; one plan per sub-library.",
    "link": "Each model a file in <Nick>.3dshapes, linked through the library's path "
    "variable - not embedded, not a path to one computer's folder. Old loose files stay for now.",
    "legacy": "Symbols rescued by KiCad's converter into the target; the old files go (git-gated).",
    "register": "KiCad's library list gets a row per target (KiCad closed, your yes).",
    "report": "Stock-library copies, unused parts and loose files nothing references: "
    "reported with the number of boards known - your decision, later.",
}


@dataclass
class Step:
    key: str
    title: str
    why: str
    items: list[dict] = field(default_factory=list)  # the findings this step clears
    done: bool = False
    note: str = ""


def steps_for(lib: dict) -> list[Step]:
    """The steps for one library block (as the scan produces it), in order, with what each
    still has to do. A step with nothing to do is 'done'."""
    issues = lib.get("issues", [])
    by: dict[str, list[dict]] = {}
    for i in issues:
        by.setdefault(i["check"], []).append(i)
    m = manifest_mod.read(Path(lib["path"]))
    out: list[Step] = []
    for key in ORDER:
        step = Step(key, TITLES[key], WHY[key])
        if key == "manifest":
            step.items = by.get("L-STR-01", [])
            step.done = m is not None
        elif key == "split":
            step.items = by.get("L-STR-02", [])
        elif key == "consolidate":
            step.items = by.get("L-LAY-01", []) + by.get("L-STR-03", [])
        elif key == "link":
            step.items = by.get("L-STR-04", [])
        elif key == "legacy":
            step.items = by.get("L-STR-05", [])
        elif key == "register":
            step.items = [i for i in by.get("L-STR-06", []) if i["severity"] != "info"]
            step.note = (
                f"{len([i for i in by.get('L-STR-06', []) if i['severity'] == 'info'])} "
                "sub-librar(y/ies) registered under another nickname are left as they are: "
                "boards use that nickname"
                if any(i["severity"] == "info" for i in by.get("L-STR-06", []))
                else ""
            )
        else:
            step.items = by.get("L-STR-07", []) + by.get("L-STR-08", []) + by.get("L-ORPH-03", [])
            step.done = False
        if key != "manifest":
            step.done = not step.items
        out.append(step)
    return out


def next_step(steps: list[Step]) -> Step | None:
    return next((s for s in steps if s.key != "report" and not s.done), None)


def is_canonical(lib: dict) -> bool:
    return lib.get("structure", {}).get("verdict") == structure.CANONICAL
