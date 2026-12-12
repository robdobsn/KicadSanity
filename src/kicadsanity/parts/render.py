"""Pictures of a library footprint with a 3D model on it - KiCad does the drawing.

For each candidate placement: a copy of the footprint whose only model is the STEP file (by
path - nothing is embedded for a preview) with that placement, on a scratch board made by
``workers/scratch_board.py``, rendered by ``kicad-cli pcb render`` from above and at an angle.
Everything happens in a temporary folder; the pictures land where the caller says.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .. import sexpr
from ..kicadenv import KiCadEnv
from .place3d import Placement

WORKER = Path(__file__).parent.parent / "workers" / "scratch_board.py"
VIEWS = {
    "top": ["--side", "top"],
    "angle": ["--side", "top", "--rotate", "-50,0,30", "--perspective"],
    "side": ["--side", "front"],  # edge-on: is it sitting ON the board?
}


@dataclass
class Picture:
    placement: Placement
    view: str
    path: Path


def _number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def model_node(ref: str, placement: Placement, indent: str = "\t", newline: str = "\n"):
    """A ``(model ...)`` node the way KiCad writes it."""
    i1, i2 = indent + "\t", indent + "\t\t"
    rows = (("offset", placement.offset), ("scale", (1, 1, 1)), ("rotate", placement.rotate))
    text = f"(model {sexpr.quote(ref)}{newline}" + "".join(
        f"{i1}({key}{newline}{i2}(xyz {' '.join(_number(v) for v in xyz)}){newline}{i1}){newline}"
        for key, xyz in rows
    ) + f"{indent})"  # fmt: skip
    return sexpr.parse(text).root


def with_only_model(footprint_text: str, ref: str, placement: Placement) -> str:
    """The footprint's text with every existing model removed and this one added."""
    doc = sexpr.parse(footprint_text)
    for old in doc.root.find_all("model"):
        doc.root.remove(old)
    doc.root.insert_after(model_node(ref, placement))
    return doc.dumps()


def render_candidates(
    env: KiCadEnv,
    footprint_file: Path,
    step_file: Path,
    placements: list[Placement],
    out_dir: Path,
    size: tuple[int, int] = (640, 480),
    views: tuple[str, ...] = ("top", "angle", "side"),
) -> tuple[list[Picture], list[str]]:
    """(pictures, problems). A placement that cannot be drawn is a problem, not a crash."""
    out_dir.mkdir(parents=True, exist_ok=True)
    text = footprint_file.read_text(encoding="utf-8")
    pictures: list[Picture] = []
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="kcs-render-") as tmp:
        for index, placement in enumerate(placements, start=1):
            pretty = Path(tmp) / f"c{index}.pretty"
            pretty.mkdir()
            (pretty / footprint_file.name).write_text(
                with_only_model(text, step_file.resolve().as_posix(), placement),
                encoding="utf-8",
            )
            board = Path(tmp) / f"c{index}.kicad_pcb"
            made = subprocess.run(
                [str(env.install.python), str(WORKER), str(pretty), footprint_file.stem,
                 str(board), "3"],
                capture_output=True, text=True, timeout=300,
            )  # fmt: skip
            if not board.is_file():
                tail = (made.stderr or made.stdout).strip().splitlines()[-1:] or ["no output"]
                problems.append(f"candidate {index}: no scratch board ({tail[0]})")
                continue
            # a tall part (a toggle switch, an electrolytic) would stick out of the angled picture
            across = max(placement.size[0], placement.size[1]) + 6
            zoom = min(1.0, across / (placement.size[2] * 1.6)) if placement.size[2] > 0 else 1.0
            for view in views:
                target = out_dir / f"candidate{index}_{view}.png"
                target.unlink(missing_ok=True)
                extra = ["--zoom", f"{zoom:.2f}"] if view == "angle" and zoom < 1 else []
                subprocess.run(
                    [str(env.install.cli), "pcb", "render", "-o", str(target), "--width",
                     str(size[0]), "--height", str(size[1]), "--quality", "basic",
                     "--background", "opaque", *VIEWS[view], *extra, str(board)],
                    capture_output=True, text=True, timeout=300,
                )  # fmt: skip
                if target.is_file():
                    pictures.append(Picture(placement, view, target))
                else:
                    problems.append(f"candidate {index}: KiCad drew no {view} picture")
    return pictures, problems
