"""Swap imported footprints for stock KiCad footprints (F-SWAP).

The rules only propose; KiCad's own geometry decides. The board edit is done by a worker
running under KiCad's bundled Python (``workers/swap_footprints.py``) on a temporary copy -
its output becomes the "after" text of the fix plan, so plan -> preview -> apply still holds.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections import Counter
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path

from . import sexpr
from .kicadenv import KiCadEnv, LibTables
from .project import FootprintUse, split_lib_id

WORKER = Path(__file__).parent / "workers" / "swap_footprints.py"
TOLERANCE_MM = 0.25


@dataclass(frozen=True)
class Rule:
    name: str
    footprint: re.Pattern[str]
    stock: str
    ref: re.Pattern[str] | None = None
    pads: int | None = None

    def matches(self, fp: FootprintUse) -> bool:
        if not self.footprint.search(fp.name):
            return False
        if self.ref is not None and not self.ref.search(fp.ref):
            return False
        return self.pads is None or self.pads == len(fp.pads)


@cache
def default_rules() -> tuple[Rule, ...]:
    text = resources.files("kicadsanity").joinpath("data/stock_rules.toml").read_text("utf-8")
    return tuple(
        Rule(
            name=r["name"],
            footprint=re.compile(r["footprint"], re.IGNORECASE),
            stock=r["stock"],
            ref=re.compile(r["ref"], re.IGNORECASE) if r.get("ref") else None,
            pads=r.get("pads"),
        )
        for r in tomllib.loads(text).get("rule", [])
    )


@dataclass
class Candidate:
    ref: str
    rule: str
    nickname: str
    name: str
    library: Path
    old_name: str = ""  # the footprint being replaced
    new_ref: str = ""  # a better reference for it ("" = keep), see `mounting_holes`
    new_value: str = ""

    @property
    def key(self) -> str:
        """Identifies this exact proposal, for remembering that KiCad refused it."""
        return f"{self.ref}|{self.old_name}|{self.nickname}:{self.name}"

    def job(self) -> dict:
        return {
            "ref": self.ref,
            "library": str(self.library),
            "nickname": self.nickname,
            "name": self.name,
            "new_ref": self.new_ref,
            "new_value": self.new_value,
        }


def candidates(
    footprints: list[FootprintUse], tables: LibTables, rules: tuple[Rule, ...] | None = None
) -> tuple[list[Candidate], list[tuple[str, str]]]:
    """Footprints a rule proposes to swap, plus (ref, reason) for proposals that cannot be tried."""
    found: list[Candidate] = []
    problems: list[tuple[str, str]] = []
    refs = [fp.ref for fp in footprints]
    for fp in footprints:
        rule = next((r for r in rules or default_rules() if r.matches(fp)), None)
        if rule is None or fp.fpid == rule.stock:
            continue
        nick, name = split_lib_id(rule.stock)
        row = tables.footprints.get(nick)
        if row is None or not row.exists or not (row.path / f"{name}.kicad_mod").is_file():
            problems.append((fp.ref, f"stock footprint {rule.stock} is not available"))
        elif refs.count(fp.ref) != 1:
            problems.append((fp.ref, "reference is not unique on the board"))
        else:
            found.append(Candidate(fp.ref, rule.name, nick, name, row.path, fp.name))
    return found, problems


MOUNTING_HOLE_LIBRARY = "MountingHole"
MIN_MOUNTING_DRILL_MM = 1.5  # anything smaller is a via, a test pin or a wire hole
_DRILL_MATCH_MM = 0.05


@cache
def _stock_holes(folder: Path) -> tuple[tuple[str, str, float, float], ...]:
    """(name, pad kind, drill, land) of every stock mounting hole that is ONE pad."""
    found = []
    for file in sorted(folder.glob("*.kicad_mod")):
        try:
            pads = sexpr.load(file).root.find_all("pad")
            if len(pads) != 1:
                continue  # the _Via / _TopBottom variants: more than the board has
            pad = pads[0]
            drill = float(pad.find("drill").atoms()[0])
            land = max(float(v) for v in pad.find("size").atoms()[:2])
        except (OSError, sexpr.SexprError, AttributeError, IndexError, ValueError):
            continue
        found.append((file.stem, pad.arg(1) or "", drill, land))
    return tuple(found)


def mounting_holes(
    footprints: list[FootprintUse], tables: LibTables, symbol_refs: set[str]
) -> list[Candidate]:
    """Importers turn a loose drilled pad into a one-pad footprint named after an internal id
    ("Pad_gge2061"). Propose the stock mounting hole with the same drill and plating, and the
    nearest land size - and a reference a person can read (H1, H2 ... by position).

    Only footprints that have no schematic symbol: a drilled pad WITH a symbol is a part.
    """
    row = tables.footprints.get(MOUNTING_HOLE_LIBRARY)
    if row is None or row.path is None or not row.exists:
        return []
    stock = _stock_holes(row.path)
    refs = [fp.ref for fp in footprints]
    taken = {r for r in refs if re.fullmatch(r"H\d+", r)}
    found: list[Candidate] = []
    for fp in sorted(footprints, key=lambda f: (round(f.position[1], 1), f.position[0])):
        if fp.ref in symbol_refs or len(fp.pads) != 1 or fp.nickname == MOUNTING_HOLE_LIBRARY:
            continue
        pad = fp.pads[0]
        if pad.kind not in ("thru_hole", "np_thru_hole") or pad.drill < MIN_MOUNTING_DRILL_MM:
            continue
        if refs.count(fp.ref) != 1:
            continue
        fits = [s for s in stock
                if s[1] == pad.kind and abs(s[2] - pad.drill) <= _DRILL_MATCH_MM]  # fmt: skip
        if not fits:
            continue
        name = min(fits, key=lambda s: (round(abs(s[3] - max(pad.size)), 3), len(s[0]), s[0]))[0]
        new_ref = ""
        if not re.fullmatch(r"[A-Za-z]{1,3}\d+", fp.ref):  # an importer's id, not a designator
            new_ref = next(f"H{n}" for n in range(1, 10_000) if f"H{n}" not in taken)
            taken.add(new_ref)
        found.append(
            Candidate(
                fp.ref,
                "mounting hole",
                MOUNTING_HOLE_LIBRARY,
                name,
                row.path,
                fp.name,
                new_ref=new_ref,
                new_value=name if fp.value == fp.ref else "",
            )  # fmt: skip
        )
    return found


def chosen(
    footprints: list[FootprintUse], tables: LibTables, targets: dict[str, str]
) -> tuple[list[Candidate], list[tuple[str, str]]]:
    """Candidates for swaps a PERSON asked for (reference -> "nickname:name"), in place of the
    rules: any library footprint, in either direction. Pads still have to line up."""
    found: list[Candidate] = []
    problems: list[tuple[str, str]] = []
    refs = [fp.ref for fp in footprints]
    for fp in footprints:
        fpid = targets.get(fp.ref)
        if not fpid:
            continue
        nick, name = split_lib_id(fpid)
        row = tables.footprints.get(nick)
        if row is None or not row.exists or not (row.path / f"{name}.kicad_mod").is_file():
            problems.append((fp.ref, f"footprint {fpid} is not in a library KiCad knows"))
        elif refs.count(fp.ref) != 1:
            problems.append((fp.ref, "reference is not unique on the board"))
        else:  # the footprint it already has = take a fresh copy from the library
            rule = REFRESH if fp.fpid == fpid else "chosen"
            found.append(Candidate(fp.ref, rule, nick, name, row.path, fp.name))
    problems += [(r, "not on the board") for r in sorted(set(targets) - set(refs))]
    return found, problems


REFRESH = "refresh from library"
_ROUNDING_MM = 0.002
_DRAWN = ("fp_line", "fp_circle", "fp_arc", "fp_poly", "fp_rect", "fp_curve")


def _front(layer: str) -> str:
    """A layer as it is for the part's own side up: B.Cu <-> F.Cu, B.Mask <-> F.Mask, ..."""
    if layer.startswith("B."):
        return "F." + layer[2:]
    if layer.startswith("F."):
        return "B." + layer[2:]
    return layer


def _pad_facts(pad: sexpr.SList, turned: float, back: bool = False) -> tuple:
    """A pad as its library has it. On the back, KiCad keeps a footprint mirrored: in the board
    file its pads' y is negated, their angles turn the other way, F. and B. layers swap -
    undone here. (Checked on 335 back-side footprints of the user's boards, 2026-10-02.)"""
    at = [float(v) for v in pad.find("at").atoms()] + [0.0]
    size = [float(v) for v in pad.find("size").atoms()[:2]] if pad.find("size") else [0.0, 0.0]
    drill, layers = pad.find("drill"), pad.find("layers")
    names = list(layers.atoms()) if layers else []
    angle = at[2] - turned
    if back:
        at[1], angle, names = -at[1], -angle, [_front(n) for n in names]
    return (
        pad.arg(0) or "", pad.arg(1) or "", pad.arg(2) or "", at[0], at[1],
        round(angle % 360.0, 2) % 360.0, size[0], size[1],
        tuple(drill.atoms()) if drill else (), tuple(sorted(names)),
    )  # fmt: skip


def _xy(node: sexpr.SList | None, back: bool) -> tuple[float, float] | None:
    if node is None:
        return None
    x, y = (float(v) for v in node.atoms()[:2])
    return (round(x, 4), round(-y if back else y, 4) + 0.0)


def _shapes(fp: sexpr.SList, back: bool) -> Counter:
    """A footprint's drawing as plain geometry, per layer: lines, rectangles and polygons as
    their edges (a rectangle and the four-point polygon of the same outline - or four lines -
    are the same drawing), arcs and circles as themselves. Stroke width, fill and text are left
    out: they are not the drawing (PLAN-COMPONENTS §9: text position does not count).

    Seen for real (current-voltage-power, 2026-10-03): 58 KiCad footprints called
    'different' because KiCad now draws the fab outline as rectangles, where the board's older
    copy has the same outline as four-point polygons."""
    found: Counter = Counter()

    def edge(layer: str, a, b) -> None:
        if a is not None and b is not None and a != b:
            found[(layer, "line", tuple(sorted((a, b))))] += 1

    for item in fp.items:
        if not isinstance(item, sexpr.SList) or item.head not in _DRAWN:
            continue
        layer = item.get("layer") or ""
        layer = _front(layer) if back else layer
        if item.head == "fp_line":
            edge(layer, _xy(item.find("start"), back), _xy(item.find("end"), back))
        elif item.head == "fp_rect":
            (x1, y1), (x2, y2) = _xy(item.find("start"), back), _xy(item.find("end"), back)
            corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
            for i in range(4):
                edge(layer, corners[i], corners[(i + 1) % 4])
        elif item.head in ("fp_poly", "fp_curve"):
            pts = item.find("pts")
            corners = [_xy(p, back) for p in pts.find_all("xy")] if pts is not None else []
            closed = item.head == "fp_poly" and len(corners) > 2
            for i in range(len(corners) - (0 if closed else 1)):
                edge(layer, corners[i], corners[(i + 1) % len(corners)])
        else:  # fp_circle, fp_arc: their defining points
            center, start, mid, end = (_xy(item.find(h), back) for h in ("center", "start", "mid",
                                                                        "end"))  # fmt: skip
            # an arc is the same arc drawn either way round, and mirroring a part onto the back
            # turns its arcs round (U3/U4 on plant-growth, 2026-10-26: the mag
            # connector's courtyard ends 'differed' on the two back-side copies only)
            if item.head == "fp_arc" and start is not None and end is not None and end < start:
                start, end = end, start
            found[(layer, item.head, (center, start, mid, end))] += 1
    return found


def _close(a: tuple, b: tuple, tolerance: float = 0.01) -> bool:
    """Two shapes the same but for rounding: same layer and kind, every point within 0.01 mm."""
    if a[:2] != b[:2] or len(a[2]) != len(b[2]):
        return False
    return all(
        p is None and q is None
        or (p is not None and q is not None and abs(p[0] - q[0]) <= tolerance
            and abs(p[1] - q[1]) <= tolerance)
        for p, q in zip(a[2], b[2], strict=True)
    )  # fmt: skip


BOARD_DECIDED = {"dnp", "exclude_from_bom"}
_TYPES = {"smd": "an SMD part", "through_hole": "a through-hole part"}
_FLAGS = {
    "exclude_from_bom": "left out of the BOM",
    "exclude_from_pos_files": "left out of the placement (pick-and-place) file",
    "board_only": "on the board only (no symbol)",
    "dnp": "marked do-not-populate",
    "allow_missing_courtyard": "allowed no courtyard",
    "allow_soldermask_bridges": "allowed solder-mask bridges",
}


def attribute_change(board_fp: sexpr.SList, library_fp: sexpr.SList) -> str:
    """What a fresh copy from the library would change in the footprint's attributes - which
    decide whether it is in the BOM and the placement file - in words; '' if nothing. Not a
    difference in what is built, but in what goes to the assembler, so it is said.

    Seen for real (2026-10-02): KiCad's SolderWirePad footprints are now left out of the
    BOM and the placement file; boards made earlier have them as SMD parts in both."""
    a, b = (set(f.find("attr").atoms()) if f.find("attr") else set()
            for f in (board_fp, library_fp))  # fmt: skip
    # do-not-populate and left-out-of-the-BOM are the schematic's choices, copied onto the
    # board: a fresh copy keeps them (workers/swap_footprints.py), and they are no difference
    # from the library
    b |= a & BOARD_DECIDED
    if a == b:
        return ""
    said = []
    ta, tb = next((t for t in a if t in _TYPES), ""), next((t for t in b if t in _TYPES), "")
    if ta != tb:
        said.append(f"no longer {_TYPES[ta]}" if ta and not tb
                    else f"now {_TYPES[tb]}" + (f", not {_TYPES[ta]}" if ta else ""))  # fmt: skip
    said += [f"now {_FLAGS[f]}" for f in sorted((b - a) & set(_FLAGS))]
    said += [f"no longer {_FLAGS[f]}" for f in sorted((a - b) & set(_FLAGS))]
    return "its attributes change with it: " + ", ".join(said) if said else ""


def _model_name(ref: str) -> str:
    """A model reference reduced to the model's own name: no folder, variable, embed prefix
    or extension (``${KICAD8_3DMODEL_DIR}/R.3dshapes/R_0603.wrl`` -> ``r_0603``)."""
    name = ref.replace("\\", "/").removeprefix("kicad-embed://").rsplit("/", 1)[-1]
    name = re.sub(r"\.(wrl|step|stp)$", "", name, flags=re.IGNORECASE).lower()
    # an embedded copy's name has underscores where the file's had spaces
    # ('RTLECS Mag Connector v6 Straight.step' -> kicad-embed://RTLECS_Mag_Connector_v6_...)
    return re.sub(r"[\s_]+", "_", name)


def library_difference(board_fp: sexpr.SList, library_fp: sexpr.SList) -> list[str]:
    """How a footprint on a board differs from its library's copy, for a person to read.
    Empty = nothing beyond rounding (placing a rotated part costs a digit), so taking a fresh
    copy from the library changes nothing that matters. (Attributes are told apart by
    ``attribute_change``: a fresh copy makes them right, and says what changes.)

    In a board file pad positions are in the footprint's own frame, pad ANGLES include the
    footprint's rotation; a part on the back is mirrored as well (``_pad_facts`` undoes it).
    """
    back = (board_fp.get("layer") or "").startswith("B.")
    at = board_fp.find("at").atoms() if board_fp.find("at") else []
    turned = float(at[2]) if len(at) > 2 else 0.0
    mine = sorted((_pad_facts(p, turned, back) for p in board_fp.find_all("pad")), key=repr)
    theirs = sorted((_pad_facts(p, 0.0) for p in library_fp.find_all("pad")), key=repr)
    found: list[str] = []
    if len(mine) != len(theirs):
        return [f"{len(mine)} pads on the board, {len(theirs)} in the library"]
    labels = ("number", "type", "shape", "x", "y", "angle", "width", "height", "drill", "layers")
    for a, b in zip(mine, theirs, strict=True):
        for label, x, y in zip(labels, a, b, strict=True):
            same = abs(x - y) <= _ROUNDING_MM if isinstance(x, float) else x == y
            if not same:
                found.append(f"pad {a[0]} {label}: board {x}, library {y}")
    mine_shapes, their_shapes = _shapes(board_fp, back), _shapes(library_fp, False)
    for layer in sorted({k[0] for k in mine_shapes} | {k[0] for k in their_shapes}):
        a = Counter({k: n for k, n in mine_shapes.items() if k[0] == layer})
        b = Counter({k: n for k, n in their_shapes.items() if k[0] == layer})
        left_a, left_b = list((a - b).elements()), list((b - a).elements())
        for shape in list(left_a):  # what differs only by rounding (placing costs a digit)
            twin = next((t for t in left_b if _close(shape, t)), None)
            if twin is not None:
                left_a.remove(shape)
                left_b.remove(twin)
        if left_a or left_b:
            same = a.total() - len(left_a)
            found.append(f"the drawing on {layer} differs ({a.total()} line(s) or arc(s) on "
                         f"the board, {b.total()} in the library, {same} the same)")  # fmt: skip
    n, m = len(board_fp.find_all("zone")), len(library_fp.find_all("zone"))
    if n != m:
        found.append(f"{n} zone(s) / keep-out area(s) on the board, {m} in the library")
    # How a model is referred to is no footprint difference (the component record's rule):
    # KiCad's own model folder is named per version (${KICAD8_3DMODEL_DIR}, ...KICAD10...),
    # its libraries moved from .wrl to .step files between versions, and a library embeds
    # the file a board still names by path (kicad-embed://X.stp vs ../lib/X.stp) - the same
    # model each time. Seen on VL53L5CX-module, 2026-10-17: six 0603 parts held back from a
    # refresh by nothing but the extension. Compared by the file's own name, so a DIFFERENT
    # model (R_0805 for R_0603) is still a difference.
    models = [sorted(_model_name(m.arg(0) or "") for m in f.find_all("model"))
              for f in (board_fp, library_fp)]  # fmt: skip
    if models[0] != models[1]:
        found.append(f"3D model: board {models[0] or 'none'}, library {models[1] or 'none'}")
    return found[:6]


def _one_pass(env: KiCadEnv, folder: Path, source: Path, output: Path, swaps: list[dict]) -> dict:
    job, result = folder / "job.json", folder / "result.json"
    result.unlink(missing_ok=True)
    job.write_text(json.dumps({"tolerance_mm": TOLERANCE_MM, "swaps": swaps}), encoding="utf-8")
    cmd = [str(env.install.python), str(WORKER), str(source), str(output), str(job), str(result)]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"error": str(e)}
    if not result.is_file():
        # pcbnew can die without a Python exception; no result file means the pass failed
        lines = [ln for ln in (run.stderr or run.stdout or "").splitlines() if ln.strip()]
        return {"error": f"KiCad worker failed ({run.returncode}): {' | '.join(lines[-3:])}"}
    return json.loads(result.read_text(encoding="utf-8"))


def run_worker(
    env: KiCadEnv, board_text: str, board_name: str, swaps: list[Candidate],
    project_files: list[Path] | tuple[Path, ...] = (),
) -> tuple[dict, str | None]:  # fmt: skip
    """Run the swaps on a temp copy. Returns (result, new board text or None if nothing swapped).

    KiCad's Python bindings degrade after a few swaps in one process, so the worker hands
    back what it could not start ("retry") and is run again, in a fresh process, on its own
    output - until everything is done or a pass makes no progress.

    ``project_files`` (the .kicad_pro, .kicad_dru) go beside every copy, under the board's own
    name: the worker refills the zones, and without them KiCad fills to its default rules -
    mini-board's GND fill came back over U8's pads, which DRC then reported (2026-11-10).
    """
    merged: dict = {"done": [], "failed": []}
    with tempfile.TemporaryDirectory(prefix="kcs-swap-") as tmp:
        folder = Path(tmp)

        def place(name: str) -> Path:
            here = folder / name
            here.mkdir()
            for extra in project_files:
                if extra.is_file():
                    shutil.copy2(extra, here / extra.name)
            return here / board_name

        source = place("in")
        with open(source, "w", encoding="utf-8", newline="") as f:
            f.write(board_text)
        pending = [s.job() for s in swaps]
        passes = 0
        while pending:
            passes += 1
            output = place(f"pass{passes}")
            data = _one_pass(env, folder, source, output, pending)
            if "error" in data:
                merged["error"] = data["error"]
                break
            merged["done"] += data["done"]
            merged["failed"] += data["failed"]
            pending = data.get("retry", [])
            if data["done"] and output.is_file():
                source = output
            elif pending:  # a whole pass achieved nothing: give up on the rest
                merged["failed"] += [
                    {"ref": s["ref"], "reason": "KiCad's scripting interface failed repeatedly"}
                    for s in pending
                ]
                break
        if not merged["done"]:
            return merged, None
        with open(source, encoding="utf-8", newline="") as f:
            return merged, f.read()


def renumber_pins(sheet_root: sexpr.SList, pad_maps: dict[str, dict[str, str]]) -> list[str]:
    """Renumber symbol pins to follow renumbered pads. Returns refs that could not be done.

    Both the instance's ``(pin "N" ...)`` entries and the embedded library symbol's
    ``(number "N")`` are changed, so the geometry (and therefore every wire) stays put. An
    embedded symbol shared with a part that is not being renumbered the same way is left alone.
    """
    instances = [s for s in sheet_root.find_all("symbol") if s.find("lib_id") is not None]
    by_lib: dict[str, list[sexpr.SList]] = {}
    for inst in instances:
        by_lib.setdefault(inst.get("lib_id") or "", []).append(inst)
    lib_symbols = sheet_root.find("lib_symbols")
    embedded = {s.arg(0): s for s in lib_symbols.find_all("symbol")} if lib_symbols else {}
    refused: list[str] = []

    from .project import instance_reference  # (project imports nothing of ours above this)

    for lib_id, users in by_lib.items():
        maps = [pad_maps.get(instance_reference(u)) for u in users]
        wanted = [m for m in maps if m and any(k != v for k, v in m.items())]
        if not wanted:
            continue
        if any(m != wanted[0] for m in maps):  # shared with a part that maps differently
            refused.extend(instance_reference(u) for u, m in zip(users, maps, strict=True) if m)
            continue
        mapping = wanted[0]
        for inst in users:
            for pin in inst.find_all("pin"):
                if pin.arg(0) in mapping:
                    pin.set_arg(0, mapping[pin.arg(0)], quoted=True)
        lib_symbol = embedded.get(lib_id)
        for unit in lib_symbol.find_all("symbol") if lib_symbol is not None else []:
            for pin in unit.find_all("pin"):
                number = pin.find("number")
                if number is not None and number.arg(0) in mapping:
                    number.set_arg(0, mapping[number.arg(0)], quoted=True)
    return refused
