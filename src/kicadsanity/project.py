"""Read a KiCad project: schematic symbols (all sheets) and board footprints. Read-only."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import courtyard, pintypes, sexpr

MIN_SCH_VERSION = 20260101  # KiCad 10 era file formats; older files go to `kicad-cli upgrade`
MIN_PCB_VERSION = 20260101


def split_lib_id(lib_id: str) -> tuple[str, str]:
    """``"Device:R"`` -> ``("Device", "R")``; ``"R"`` -> ``("", "R")``."""
    nick, sep, name = lib_id.partition(":")
    return (nick, name) if sep else ("", lib_id)


def instance_reference(sym, project_name: str = "") -> str:
    """The reference KiCad shows for a placed symbol: the one in its ``instances`` block for
    this project. The ``Reference`` property is only what was last written there and lags
    behind a copy-paste (VL53L5CX-module, 2026-10-17: four resistors R1-R4 all said "R4" in
    the property, so an improvement keyed on it saw one part and the other three not at all).
    Falls back to the property for a symbol without instances."""
    instances = sym.find("instances")
    if instances is not None:
        projects = instances.find_all("project")
        own = [p for p in projects if project_name and p.arg(0) == project_name]
        for proj in own or projects:
            for path in proj.find_all("path"):
                ref = path.get("reference")
                if ref:
                    return ref
    return sym.prop("Reference") or ""


@dataclass
class SymbolUse:
    ref: str
    value: str
    lib_id: str
    footprint: str
    uuid: str
    sheet_file: Path
    unit: int
    on_board: bool
    in_bom: bool
    dnp: bool
    fields: dict[str, str]
    pins: list[str]
    in_pos: bool = True  # in the position files (in_pos_files)
    # (sheet instance path, reference) per use of this symbol; the path starts with the root
    # sheet's uuid, e.g. "/<root>" or "/<root>/<sheet>" for a symbol inside a sub-sheet
    instances: list[tuple[str, str]] = field(default_factory=list)

    def board_path(self, reference: str | None = None) -> str | None:
        """The ``(path ...)`` a board footprint uses to link to this symbol.

        KiCad drops the root sheet's uuid and appends the symbol's: ``/<sheets...>/<symbol>``.
        """
        for sheet_path, ref in self.instances:
            if reference is None or ref == reference:
                below_root = sheet_path.strip("/").split("/")[1:]
                return "/" + "/".join([*below_root, self.uuid])
        return None

    @property
    def is_power(self) -> bool:
        return self.ref.startswith("#")

    @property
    def nickname(self) -> str:
        return split_lib_id(self.lib_id)[0]

    @property
    def name(self) -> str:
        return split_lib_id(self.lib_id)[1]


@dataclass
class Pad:
    number: str
    kind: str  # smd | thru_hole | np_thru_hole | connect
    layers: list[str]
    net: str | None
    paste_margin: float | None
    size: tuple[float, float] = (0.0, 0.0)
    drill: float = 0.0  # round drill diameter in mm; 0 = none, or a slot

    @property
    def has_paste(self) -> bool:
        return any(layer.endswith(".Paste") for layer in self.layers)

    @property
    def paste_disabled(self) -> bool:
        """A negative paste margin at least half the pad's smaller side leaves no aperture."""
        if self.paste_margin is None or not self.has_paste:
            return False
        smaller = min(self.size) if min(self.size) > 0 else 0.0
        return self.paste_margin < 0 and -self.paste_margin >= smaller / 2


@dataclass
class FootprintUse:
    ref: str
    value: str
    fpid: str
    layer: str
    uuid: str
    path: str | None  # "/<sheet uuids>/<symbol uuid>" link to the schematic, if any
    attrs: list[str]
    models: list[str]
    embedded: set[str]
    pads: list[Pad]
    fields: dict[str, str]
    graphic_layers: dict[str, int] = field(default_factory=dict)  # includes zones in the footprint
    zone_layers: list[str] = field(default_factory=list)
    position: tuple[float, float] = (0.0, 0.0)  # on the board, mm
    courtyard_problem: str = ""  # see courtyard.problem()

    @property
    def nickname(self) -> str:
        return split_lib_id(self.fpid)[0]

    @property
    def name(self) -> str:
        return split_lib_id(self.fpid)[1]

    @property
    def board_only(self) -> bool:
        return "board_only" in self.attrs


@dataclass
class Schematic:
    root_file: Path
    version: int
    root_uuid: str
    sheets: list[Path]
    symbols: list[SymbolUse]
    embedded_symbols: dict[Path, list[str]]  # per sheet file: names in (lib_symbols)
    missing_sheets: list[Path] = field(default_factory=list)
    # per sheet file: embedded symbol name -> hash of its definition with its own name removed,
    # so identical symbols stored under different names (X, X_1, X_2) share a fingerprint
    fingerprints: dict[Path, dict[str, str]] = field(default_factory=dict)
    # per sheet file: embedded symbol name -> what is wrong with its pin types ('' = fine)
    untyped: dict[Path, dict[str, str]] = field(default_factory=dict)
    power_nets: list[str] = field(default_factory=list)  # named by placed power symbols
    has_power_source: bool = False  # a power-output pin, or a PWR_FLAG, somewhere


@dataclass
class Board:
    file: Path
    version: int
    footprints: list[FootprintUse]
    # changes when a part is moved, turned, flipped or swapped, or copper is re-routed: what a
    # design-rule refusal learned earlier depends on (see state.refused_swaps)
    layout_stamp: str = ""
    # embedded 3D models stored at board level that no footprint's model names any more
    # (KiCad keeps them, and saves them again): F-EMBED-PRUNE drops them
    unused_models: list[str] = field(default_factory=list)


@dataclass
class Project:
    pro: Path
    schematic: Schematic | None
    board: Board | None

    @property
    def name(self) -> str:
        return self.pro.stem

    @property
    def dir(self) -> Path:
        return self.pro.parent

    @property
    def needs_upgrade(self) -> bool:
        s, b = self.schematic, self.board
        return bool((s and s.version < MIN_SCH_VERSION) or (b and b.version < MIN_PCB_VERSION))


def _version(root: sexpr.SList) -> int:
    try:
        return int(root.get("version") or 0)
    except ValueError:
        return 0


def _yes(node: sexpr.SList, head: str, default: bool) -> bool:
    value = node.get(head)
    return default if value is None else value == "yes"


def _props(node: sexpr.SList) -> dict[str, str]:
    return {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}


_COPY_SUFFIX = re.compile(r"_\d+$")


def duplicate_groups(fingerprints: dict[str, str]) -> list[list[str]]:
    """Groups of symbol names that are copies of ONE part: same definition AND the same name
    apart from an importer's ``_1``, ``_2`` suffix. The name matters: two different parts can
    share a drawing (every 3-pin regulator, every 0603 resistor) and must never be merged.
    Each group is sorted with the name to keep first.
    """
    groups: dict[tuple[str, str], list[str]] = {}
    for name, digest in fingerprints.items():
        groups.setdefault((digest, _COPY_SUFFIX.sub("", name)), []).append(name)
    return [sorted(names, key=lambda n: (len(n), n)) for names in groups.values()]


def symbol_fingerprint(lib_symbol: sexpr.SList) -> str:
    """Public name for :func:`_fingerprint` (used when comparing with library symbols)."""
    return _fingerprint(lib_symbol)


def _fingerprint(lib_symbol: sexpr.SList) -> str:
    """Hash of what an embedded symbol *is*: pins, graphics, fields - not how it is labelled.

    Ignored: whitespace; the symbol's own name; and the per-instance details importers bake
    into each copy (observed with EasyEDA): the Reference and Value text (``Q1``/``Q2``,
    ``VCC``/``GND``) and the placement/styling of every field label.
    """
    own = split_lib_id(lib_symbol.arg(0) or "")[1]
    parts: list[str] = []

    def visit(node: sexpr.SList, in_property: bool) -> None:
        if in_property and node.head in ("at", "effects"):
            return
        is_property = node.head == "property"
        # Footprint too: the same symbol with and without its footprint filled in is one symbol
        per_instance = is_property and node.arg(0) in ("Reference", "Value", "Footprint")
        for index, item in enumerate(node.items):
            if isinstance(item, sexpr.SList):
                visit(item, in_property or is_property)
                continue
            value = item.value
            if per_instance and index == 2:
                continue
            if node is lib_symbol and index == 1:
                value = "@"  # "X", "X_1" and "Lib:X" are the same symbol under different names
            elif node.head == "symbol" and index == 1 and value.startswith(own):
                value = "@" + value[len(own) :]  # "X_1_0_0" and "X_0_0" both -> "@_0_0"
            parts.append(value)
        parts.append("|")

    visit(lib_symbol, False)
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()


def read_schematic(root_file: Path) -> Schematic:
    sheets: list[Path] = []
    missing: list[Path] = []
    symbols: list[SymbolUse] = []
    embedded: dict[Path, list[str]] = {}
    fingerprints: dict[Path, dict[str, str]] = {}
    untyped: dict[Path, dict[str, str]] = {}
    power_nets: list[str] = []
    has_source = False
    version = 0
    root_uuid = ""
    todo = [root_file]
    while todo:
        path = todo.pop(0)
        if path in sheets:
            continue
        if not path.is_file():
            missing.append(path)
            continue
        sheets.append(path)
        root = sexpr.load(path).root
        if path == root_file:
            version = _version(root)
            root_uuid = root.get("uuid") or ""
        lib_symbols = root.find("lib_symbols")
        lib_nodes = lib_symbols.find_all("symbol") if lib_symbols else []
        embedded[path] = [s.arg(0) or "" for s in lib_nodes]
        fingerprints[path] = {s.arg(0) or "": _fingerprint(s) for s in lib_nodes}
        untyped[path] = {s.arg(0) or "": pintypes.summary(s) for s in lib_nodes}
        power_ids = {s.arg(0) for s in lib_nodes if s.find("power") is not None}
        has_source = has_source or any(
            p.arg(0) == "power_out" for s in lib_nodes for p in pintypes.pins_of(s)
        )
        for sheet in root.find_all("sheet"):
            sheet_file = sheet.prop("Sheetfile") or sheet.prop("Sheet file")
            if sheet_file:
                todo.append((path.parent / sheet_file).resolve())
        for sym in root.find_all("symbol"):
            fields = _props(sym)
            if (sym.get("lib_id") or "") in power_ids and fields.get("Value"):
                if fields["Value"] == "PWR_FLAG":
                    has_source = True
                elif fields["Value"] not in power_nets:
                    power_nets.append(fields["Value"])
            symbols.append(
                SymbolUse(
                    ref=instance_reference(sym, root_file.stem),
                    value=fields.get("Value", ""),
                    lib_id=sym.get("lib_id") or "",
                    footprint=fields.get("Footprint", ""),
                    uuid=sym.get("uuid") or "",
                    sheet_file=path,
                    unit=int(sym.get("unit") or 1),
                    on_board=_yes(sym, "on_board", True),
                    in_bom=_yes(sym, "in_bom", True),
                    dnp=_yes(sym, "dnp", False),
                    in_pos=_yes(sym, "in_pos_files", True),
                    fields=fields,
                    pins=[p.arg(0) or "" for p in sym.find_all("pin")],
                    instances=[
                        (inst.arg(0) or "", inst.get("reference") or "")
                        for proj in (sym.find("instances") or sexpr.SList()).find_all("project")
                        for inst in proj.find_all("path")
                    ],
                )
            )
    return Schematic(
        root_file, version, root_uuid, sheets, symbols, embedded, missing, fingerprints,
        untyped, power_nets, has_source,
    )  # fmt: skip


def _position(fp: sexpr.SList) -> tuple[float, float]:
    at = fp.find("at")
    try:
        x, y = (float(v) for v in at.atoms()[:2])
    except (AttributeError, ValueError):
        return (0.0, 0.0)
    return (x, y)


def _round_drill(pad: sexpr.SList) -> float:
    drill = pad.find("drill")
    values = drill.atoms() if drill else []
    try:  # "(drill 2.7)" - an "(drill oval 1 2)" slot is not a round hole
        return float(values[0]) if values else 0.0
    except ValueError:
        return 0.0


def _read_footprint(fp: sexpr.SList) -> FootprintUse:
    fields = _props(fp)
    pads = []
    for pad in fp.find_all("pad"):
        layers = pad.find("layers")
        margin = pad.get("solder_paste_margin")
        size = pad.find("size")
        dims = [float(v) for v in size.atoms()[:2]] if size else []
        pads.append(
            Pad(
                number=pad.arg(0) or "",
                kind=pad.arg(1) or "",
                layers=layers.atoms() if layers else [],
                net=(pad.find("net").atoms() or [None])[-1] if pad.find("net") else None,
                paste_margin=float(margin) if margin is not None else None,
                size=(dims[0], dims[1]) if len(dims) == 2 else (0.0, 0.0),
                drill=_round_drill(pad),
            )
        )
    graphic_layers: dict[str, int] = {}
    zone_layers: list[str] = []
    for item in fp.lists():
        head = item.head or ""
        if head.startswith("fp_") or head == "zone":
            layer = item.get("layer")
            if layer is None and item.find("layers"):
                layer = ",".join(item.find("layers").atoms())
            if layer:
                graphic_layers[layer] = graphic_layers.get(layer, 0) + 1
                if head == "zone":
                    zone_layers.append(layer)
    files = fp.find("embedded_files")
    attr = fp.find("attr")
    return FootprintUse(
        ref=fields.get("Reference", ""),
        value=fields.get("Value", ""),
        fpid=fp.arg(0) or "",
        layer=fp.get("layer") or "",
        uuid=fp.get("uuid") or "",
        path=fp.get("path"),
        attrs=attr.atoms() if attr else [],
        models=[m.arg(0) or "" for m in fp.find_all("model")],
        embedded={f.get("name") or "" for f in files.find_all("file")} if files else set(),
        pads=pads,
        fields=fields,
        graphic_layers=graphic_layers,
        zone_layers=zone_layers,
        position=_position(fp),
        courtyard_problem=courtyard.problem(fp),
    )


def board_from_root(root: sexpr.SList, path: Path) -> Board:
    """A board model from an already-parsed file (used when planning on in-memory edits)."""
    footprints = [_read_footprint(fp) for fp in root.find_all("footprint")]
    used = {(m.arg(0) or "").removeprefix("kicad-embed://") for m in root.walk()
            if m.head == "model" and (m.arg(0) or "").startswith("kicad-embed://")}  # fmt: skip
    block = root.find("embedded_files")
    unused = sorted(f.get("name") or "" for f in (block.find_all("file") if block else [])
                    if f.get("type") == "model" and f.get("name") not in used)  # fmt: skip
    return Board(path, _version(root), footprints, _layout_stamp(root), unused)


def _layout_stamp(root: sexpr.SList) -> str:
    digest = hashlib.sha1()
    for fp in root.find_all("footprint"):
        at = fp.find("at")
        where = " ".join(at.atoms()) if at is not None else ""
        digest.update(f"{fp.arg(0)}|{fp.get('layer')}|{where};".encode())
    for kind in ("segment", "arc", "via", "zone"):
        for node in root.find_all(kind):
            digest.update(node.dumps().encode())
    return digest.hexdigest()[:16]


def read_board(path: Path) -> Board:
    return board_from_root(sexpr.load(path).root, path)


def read_project(pro: Path) -> Project:
    """Read a project given its folder, or its .kicad_pro / .kicad_sch / .kicad_pcb file."""
    if not pro.exists():
        raise FileNotFoundError(f"no such file or folder: {pro}")
    # one form for every path below: a mapped drive (U:) resolves to its UNC share, and the
    # schematic's sheets are resolved too - mixed forms make relpath and relative_to fail
    pro = pro.resolve()
    if pro.is_dir():
        candidates = sorted(pro.glob("*.kicad_pro"))
        if not candidates:
            raise FileNotFoundError(f"no .kicad_pro file in {pro}")
        pro = candidates[0]
    elif pro.suffix in (".kicad_sch", ".kicad_pcb"):
        pro = pro.with_suffix(".kicad_pro")
    elif pro.suffix != ".kicad_pro":
        # never guess: "Board V1.1".with_suffix() would silently turn into "Board V1"
        raise FileNotFoundError(f"not a KiCad project folder or file: {pro}")
    sch = pro.with_suffix(".kicad_sch")
    pcb = pro.with_suffix(".kicad_pcb")
    return Project(
        pro=pro,
        schematic=read_schematic(sch.resolve()) if sch.is_file() else None,
        board=read_board(pcb) if pcb.is_file() else None,
    )
