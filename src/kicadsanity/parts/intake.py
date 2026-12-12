"""Take a part out of something the user downloaded - a vendor zip, a folder, a single file -
and get it into a library: symbol, footprint and 3D model, checked, previewed, then planned.

No vendor layout is hard-wired: the archive is searched for what KiCad can use (``.kicad_sym``
and legacy ``.lib``; ``.kicad_mod``; ``.step``/``.stp``), preferring the newest KiCad flavour a
vendor ships. Who it came from is recognised from tell-tale files, only to record provenance
and the vendor's licence terms. Seen for real: Component Search Engine / SamacSys
(``LIB_<part>.zip``: ``<part>/KiCad/…``, ``<part>/3D/<part>.stp``, ``part_info.txt``,
``license.txt``) and Ultra Librarian (``KiCADv6/<timestamp>.kicad_sym``,
``KiCADv6/footprints.pretty/`` with -L/-M density variants, the STEP at the top).

Conversion is KiCad's own (``kicad-cli sym upgrade`` / ``fp upgrade``). A model reference with
a transform that the vendor put in the footprint is trusted first - they placed it on purpose -
with the computed placements (``place3d``) as alternatives; KiCad draws all of them.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .. import embed, modelalign, modellink, sexpr, stepgeom
from ..fixes import Action, FixPlan
from ..kicadenv import KiCadEnv
from ..libops import one_symbol_file
from ..modelfetch import cache_dir
from ..project import split_lib_id, symbol_fingerprint
from ..promote import Destination, default_destination
from . import place3d, render
from .lcsc import SOURCE_FILE
from .record import (
    FAIL,
    FOOTPRINT,
    MODEL,
    PASS,
    PROVENANCE_FILE,
    SYMBOL,
    WARN,
    Artifact,
    Check,
    PartRecord,
    Provenance,
    provenance_text,
)  # fmt: skip

FIXER = "A-PART"
_STEP = (".step", ".stp")
_FIELD_NAMES = {  # vendor spellings -> the names KiCadSanity uses everywhere (PLAN D12)
    "manufacturer_part_number": "MPN", "mpn": "MPN", "manufacturer part": "MPN",
    "mfr. part": "MPN", "manufacturer_name": "Manufacturer", "mfr": "Manufacturer",
    "manufacturer": "Manufacturer", "lcsc part": "LCSC Part #", "lcsc": "LCSC Part #",
    "lcsc #": "LCSC Part #",
}  # fmt: skip
_CLUTTER = re.compile(r"price|stock", re.IGNORECASE)  # shop links that go stale in a library


@dataclass
class Bundle:
    """What was found in the download."""

    origin: Path
    root: Path  # where it was unpacked (cache)
    vendor: str = "file"
    licence: str = ""
    meta: dict[str, str] = field(default_factory=dict)
    symbols: list[Path] = field(default_factory=list)
    footprints: list[Path] = field(default_factory=list)
    models: list[Path] = field(default_factory=list)
    origin_label: str = ""  # for provenance, when the origin is a URL rather than a file
    notes: list[str] = field(default_factory=list)

    @property
    def from_easyeda(self) -> bool:
        return any(p.name.endswith(".json") for p in self.footprints + self.symbols)


@dataclass
class PartLook:
    bundle: Bundle
    dest: Destination
    record: PartRecord
    symbols: list[sexpr.SList] = field(default_factory=list)  # converted, fields normalised
    footprint_name: str = ""
    footprint_file: Path | None = None  # converted, in the cache
    step_file: Path | None = None
    body: place3d.Body | None = None
    placements: list[place3d.Placement] = field(default_factory=list)
    pad_one: str = ""
    already: list[str] = field(default_factory=list)  # identical parts the library has
    notes: list[str] = field(default_factory=list)


# -- unpacking ---------------------------------------------------------------------------


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    for f in [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file()):
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def unpack(origin: Path) -> Bundle:
    work = cache_dir().parent / "intake" / _digest(origin)[:16]
    shutil.rmtree(work, ignore_errors=True)
    raw = work / "raw"
    raw.mkdir(parents=True)
    if origin.is_dir():
        shutil.copytree(origin, raw, dirs_exist_ok=True)
    elif zipfile.is_zipfile(origin):
        with zipfile.ZipFile(origin) as z:
            for member in z.infolist():  # never outside the cache, whatever the zip says
                target = (raw / member.filename).resolve()
                if raw.resolve() in target.parents and not member.is_dir():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(member))
    else:
        shutil.copy2(origin, raw / origin.name)

    bundle = Bundle(origin, work)
    files = [p for p in raw.rglob("*") if p.is_file()]
    # a vendor that ships several KiCad generations: the newest only
    newest = [p for p in files if not re.search(r"kicad\s*v?[45]\b", p.as_posix(), re.IGNORECASE)]
    pool = newest if any(p.suffix in (".kicad_sym", ".kicad_mod") for p in newest) else files
    bundle.symbols = sorted(p for p in pool if p.suffix == ".kicad_sym")
    if not bundle.symbols:
        bundle.symbols = sorted(p for p in pool if p.suffix == ".lib")
    bundle.footprints = sorted(p for p in pool if p.suffix == ".kicad_mod")
    # EasyEDA documents (from the LCSC source): KiCad's own importer reads them
    bundle.symbols += sorted(p for p in files if p.name.endswith(".easyeda-symbol.json"))
    bundle.footprints += sorted(p for p in files if p.name.endswith(".easyeda-footprint.json"))
    bundle.models = sorted(p for p in files if p.suffix.lower() in _STEP)

    marker = next((p for p in files if p.name == SOURCE_FILE), None)
    if marker is not None:  # written by a source adapter: who, where from, on what terms
        said = json.loads(marker.read_text(encoding="utf-8"))
        bundle.vendor = said.get("vendor", bundle.vendor)
        bundle.licence = said.get("licence", "")
        bundle.origin_label = said.get("origin", "")
        bundle.meta = {k: v for k, v in said.get("meta", {}).items() if v}
        bundle.notes = list(said.get("notes", []))
        return bundle

    info = next((p for p in files if p.name.lower() == "part_info.txt"), None)
    if info is not None:
        for line in info.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            if value.strip():
                bundle.meta[key.strip()] = value.strip()
    licence = next((p for p in files if p.name.lower() in ("license.txt", "licence.txt")), None)
    text = licence.read_text(encoding="utf-8", errors="replace") if licence else ""
    if "samacsys" in text.lower() or info is not None:
        bundle.vendor = "Component Search Engine (SamacSys)"
    elif any(re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", p.stem) for p in bundle.symbols):
        bundle.vendor = "Ultra Librarian"
    elif any("snapeda" in p.read_text(encoding="utf-8", errors="replace").lower()
             for p in bundle.symbols + bundle.footprints):  # fmt: skip
        bundle.vendor = "SnapMagic (SnapEDA)"
    bundle.licence = " ".join(text.split())[:400]
    return bundle


# -- conversion and normalising ------------------------------------------------------------


def _cli(env: KiCadEnv, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(env.install.cli), *args], capture_output=True, text=True,
                          timeout=600)  # fmt: skip


def _convert(env: KiCadEnv, bundle: Bundle, checks: list[Check]):
    """KiCad's own converters bring everything to the current format. -> (symbols, fp dir)"""
    symbols: list[sexpr.SList] = []
    for index, source in enumerate(bundle.symbols):
        out = bundle.root / f"symbols{index}.kicad_sym"
        _cli(env, "sym", "upgrade", "--force", "-o", str(out), str(source))
        if out.is_file():
            symbols += sexpr.load(out).root.find_all("symbol")
        else:
            checks.append(Check("S-READ", FAIL, f"KiCad could not read {source.name}"))
    pretty_in, pretty_out = bundle.root / "in.pretty", bundle.root / "out.pretty"
    pretty_in.mkdir(exist_ok=True)
    native = [s for s in bundle.footprints if s.suffix == ".kicad_mod"]
    for source in native:
        shutil.copy2(source, pretty_in / source.name)
    if native:
        _cli(env, "fp", "upgrade", "--force", "-o", str(pretty_out), str(pretty_in))
        lost = [s.name for s in native if not (pretty_out / s.name).is_file()]
        if lost:
            checks.append(Check("F-READ", FAIL, f"KiCad could not read {', '.join(lost)}"))
    pretty_out.mkdir(exist_ok=True)
    for index, source in enumerate(s for s in bundle.footprints if s.suffix == ".json"):
        one = bundle.root / f"easyeda{index}.pretty"
        _cli(env, "fp", "upgrade", "-o", str(one), str(source))
        made = sorted(one.glob("*.kicad_mod")) if one.is_dir() else []
        if not made:
            checks.append(Check("F-READ", FAIL, f"KiCad could not import {source.name}"))
        for file in made:
            doc = sexpr.load(file)
            cleaned = _clean_imported_footprint(doc.root)
            sexpr.save(doc, pretty_out / file.name)
            if cleaned:
                checks.append(Check("F-CLEAN", PASS, f"{file.stem}: " + "; ".join(cleaned)))
    return symbols, pretty_out


def _clean_imported_footprint(root: sexpr.SList) -> list[str]:
    """What KiCad's EasyEDA importer leaves in need of repair (learned on real imported boards):
    an empty reference, custom paste as zones with the pads' paste switched off, no SMD /
    through-hole type."""
    from ..fixes import _add_attrs, repair_paste

    done = []
    if not (root.prop("Reference") or "").strip() and root.set_prop("Reference", "REF**"):
        done.append("reference text set to REF**")
    zones, pads = repair_paste(root)
    if zones:
        done.append(f"{len(zones)} paste-layer zone(s) removed, pads {', '.join(pads)} get "
                    "normal paste")  # fmt: skip
    # EasyEDA's lead shapes come in as zones on a User layer. With a (keepout) or (placement)
    # block KiCad 9+ makes each a rule area, and DRC reports "items not allowed" on every
    # board that uses the part. Without them they are plain outlines (modelalign reads them).
    rules = 0
    for zone in root.find_all("zone"):
        if (zone.get("layer") or "").startswith("User."):
            for head in ("keepout", "placement"):
                for block in zone.find_all(head):
                    zone.remove(block)
                    rules += head == "keepout"
    if rules:
        done.append(f"{rules} lead-shape zone(s) made plain outlines, not rule areas")
    attr = root.find("attr")
    if not ({"smd", "through_hole"} & set(attr.atoms() if attr else [])):
        kinds = {p.arg(1) for p in root.find_all("pad")}
        kind = "through_hole" if "thru_hole" in kinds else "smd" if "smd" in kinds else ""
        if kind:
            _add_attrs(root, [kind])
            done.append(f"type set to {kind}")
    return done


def _add_field(symbol: sexpr.SList, name: str, value: str) -> None:
    template = symbol.prop_node("Datasheet") or symbol.prop_node("Value")
    if template is None:
        return
    copy = template.clone()
    copy.set_arg(0, name, quoted=True)
    copy.set_arg(1, value, quoted=True)
    symbol.insert_after(copy, template)
    copy.ws = template.ws


def _normalise_fields(symbol: sexpr.SList, meta: dict[str, str]) -> None:
    for node in [p for p in symbol.find_all("property")]:
        name = node.arg(0) or ""
        if _CLUTTER.search(name):
            symbol.remove(node)
            continue
        wanted = _FIELD_NAMES.get(name.lower())
        if wanted and wanted != name and symbol.prop_node(wanted) is None:
            node.set_arg(0, wanted, quoted=True)
    reference = symbol.prop("Reference") or ""
    if reference.endswith("?"):  # EasyEDA writes "U?"; KiCad adds the "?" itself
        symbol.set_prop("Reference", reference.rstrip("?"))
    if (symbol.prop("Supplier") or "").upper() == "LCSC" and symbol.prop_node("Supplier Part"):
        if symbol.prop_node("LCSC Part #") is None:
            symbol.prop_node("Supplier Part").set_arg(0, "LCSC Part #", quoted=True)
            symbol.remove(symbol.prop_node("Supplier"))
    wanted = (("PartNumber", "MPN"), ("Manufacturer", "Manufacturer"), ("LCSC", "LCSC Part #"),
              ("Datasheet", "Datasheet"))  # fmt: skip  (the distributor field: fieldnames.STANDARD)
    for key, name in wanted:
        if meta.get(key) and not symbol.prop(name):
            if not symbol.set_prop(name, meta[key]):
                _add_field(symbol, name, meta[key])


_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # not allowed in a Windows file name


def _symbol_name(symbol: sexpr.SList, bundle: Bundle) -> str:
    """The name the part goes into the library under, which is also its file's name in the
    symdir. A part from LCSC is named by its manufacturer part number: EasyEDA's symbol title
    is often a description ('0603 Green 509-620mcd') or carries the LCSC number. Characters a
    Windows file name cannot hold become 'x' ('XDFH-0254-2*5P' -> 'XDFH-0254-2x5P')."""
    name = symbol.arg(0) or ""
    if bundle.vendor == "LCSC / EasyEDA" and bundle.meta.get("PartNumber"):
        name = bundle.meta["PartNumber"]
    return _UNSAFE.sub("x", name).strip()


def _rename_symbol(symbol: sexpr.SList, new: str) -> None:
    """Rename a symbol and its unit sub-symbols ('OLD_0_1' -> 'NEW_0_1') together."""
    old = symbol.arg(0) or ""
    symbol.set_arg(0, new, quoted=True)
    for unit in symbol.find_all("symbol"):
        tail = (unit.arg(0) or "").removeprefix(old)
        if re.fullmatch(r"_\d+_\d+", tail):
            unit.set_arg(0, new + tail, quoted=True)


def _pin_numbers(symbol: sexpr.SList) -> list[tuple[str, str]]:
    return [
        (n.find("number").arg(0) or "", (n.get("name") or "").replace("~", ""))
        for n in symbol.walk()
        if n.head == "pin" and n.find("number") is not None
    ]


# -- look ----------------------------------------------------------------------------------


def look(origin: Path, library_root: Path, env: KiCadEnv, limit: int = 5) -> PartLook:
    bundle = unpack(origin)
    dest = default_destination(library_root, env)  # the nicknames KiCad knows it by
    checks: list[Check] = []
    name = bundle.meta.get("PartNumber") or origin.stem.removeprefix("LIB_")
    found = PartLook(bundle, dest, PartRecord(name, [], checks))
    licence = bundle.licence or ("see the vendor's terms" if bundle.vendor != "file" else "")

    def provenance(path: Path) -> Provenance:
        prov = Provenance.of_file(path, bundle.vendor, licence)
        prov.origin = f"{bundle.origin_label or origin.name} : {path.name}"
        return prov

    found.notes += bundle.notes

    if not (bundle.symbols or bundle.footprints or bundle.models):
        checks.append(Check("P-CONTENT", FAIL, "nothing KiCad can use was found in it (no "
                            ".kicad_sym / .lib, .kicad_mod or .step file)"))  # fmt: skip
        return found
    symbols, pretty = _convert(env, bundle, checks)
    if found.record.blocked:
        return found

    # which footprint: the one the symbol names, else the only one
    footprints = {p.stem: p for p in sorted(pretty.glob("*.kicad_mod"))} if pretty.is_dir() else {}
    named = [(s.prop("Footprint") or "").split(":")[-1] for s in symbols]
    chosen = next((n for n in named if n in footprints), None)
    if chosen is None and len(footprints) == 1:
        chosen = next(iter(footprints))
    if chosen is None and footprints:
        chosen = sorted(footprints, key=len)[0]
        checks.append(Check("P-FOOTPRINT", WARN, f"no symbol names its footprint; took "
                            f"'{chosen}' of {', '.join(sorted(footprints))}"))  # fmt: skip
    others = sorted(set(footprints) - {chosen}) if chosen else []
    if others:
        found.notes.append(f"footprint variants not added: {', '.join(others)} (density "
                           "levels; the symbol names the nominal one)")  # fmt: skip

    # symbols: normalise, point at the library's footprint, compare with the library
    library_symbols = dest.library_symbols()
    for symbol in symbols:
        _normalise_fields(symbol, bundle.meta)
        wanted_name = _symbol_name(symbol, bundle)
        if wanted_name and wanted_name != symbol.arg(0):
            found.notes.append(f"symbol '{symbol.arg(0)}' named '{wanted_name}'")
            if symbol.prop("Value") == symbol.arg(0):
                symbol.set_prop("Value", wanted_name)  # the value shown on every schematic
            _rename_symbol(symbol, wanted_name)
        if chosen:
            symbol.set_prop("Footprint", f"{dest.footprint_nickname}:{chosen}")
        sym_name = symbol.arg(0) or ""
        pins = _pin_numbers(symbol)
        if not pins:
            checks.append(Check("S-PINS", WARN, f"symbol '{sym_name}' has no pins"))
        if any(not number for number, _ in pins):
            checks.append(Check("S-PINS", FAIL, f"symbol '{sym_name}' has a pin with no number"))
        kinds = {n.arg(0) for n in symbol.walk() if n.head == "pin" and n.find("number")}
        if len(pins) > 2 and kinds <= {"unspecified", "passive"}:
            text = (f"symbol '{sym_name}': every pin is typed '{', '.join(sorted(kinds))}', so "
                    "KiCad's ERC cannot check how it is wired (power, outputs). Worth setting "
                    "the pin types in the symbol editor")  # fmt: skip
            checks.append(Check("S-TYPES", WARN, text))
        by_number: dict[str, set[str]] = {}
        for number, pin_name in pins:
            if pin_name and not pin_name.isdigit():
                by_number.setdefault(number, set()).add(pin_name)
        clash = {n: sorted(v) for n, v in by_number.items() if len(v) > 1}
        if clash:
            text = (f"symbol '{sym_name}': pin number used by differently named pins {clash} - "
                    "they would be shorted")  # fmt: skip
            checks.append(Check("S-CLASH", FAIL, text))
        theirs = library_symbols.get(sym_name)
        if theirs is None:
            found.symbols.append(symbol)
        elif symbol_fingerprint(theirs) == symbol_fingerprint(symbol):
            found.already.append(f"symbol {sym_name}")
        else:
            text = (f"the library already has a DIFFERENT symbol called '{sym_name}' - rename "
                    "one, or remove the old one first")  # fmt: skip
            checks.append(Check("L-CLASH", FAIL, text))
    if symbols and not any(c.id.startswith("S-") and c.status == FAIL for c in checks):
        checks.append(Check("S-PINS", PASS, f"{len(symbols)} symbol(s), every pin numbered"))
    for source in bundle.symbols:
        found.record.artifacts.append(Artifact(SYMBOL, source.stem, source, provenance(source)))

    if chosen:
        _look_at_footprint(
            found, footprints[chosen], chosen, symbols, checks, provenance, limit, env
        )
    elif bundle.models:
        text = (
            "a 3D model on its own: it has to be told which footprint it is for (the "
            "dashboard asks next; command line: kcs model add <library> <footprint> <file>)"
        )
        checks.append(Check("P-FOOTPRINT", WARN, text))
    if bundle.licence and "distribute" in bundle.licence.lower():
        checks.append(Check("P-LICENCE", WARN, f'{bundle.vendor}: "{bundle.licence}"'))
    return found


def _pad_centres(root: sexpr.SList) -> list[tuple[str, float, float]]:
    found = []
    for pad in root.find_all("pad"):
        at = pad.find("at")
        if at is not None and (pad.arg(0) or ""):
            x, y = (float(v) for v in at.atoms()[:2])
            found.append((pad.arg(0), x, y))
    if not found:
        return found
    cx = (min(p[1] for p in found) + max(p[1] for p in found)) / 2
    cy = (min(p[2] for p in found) + max(p[2] for p in found)) / 2
    return [(n, x - cx, y - cy) for n, x, y in found]


def _standard_footprint(root, name, symbols, env) -> tuple[str, float] | None:
    """(stock footprint id, worst pad distance) if one of the stock rules proposes a standard
    footprint for this one AND it agrees pad for pad - same pad NUMBER at the same place, turned
    or not. A match that would need pads renumbered is no match here: on a polarised part that
    is how a diode ends up backwards."""
    from ..project import FootprintUse, Pad
    from ..swap import TOLERANCE_MM, default_rules

    prefix = (symbols[0].prop("Reference") if symbols else "") or "U"
    pads = [Pad(p.arg(0) or "", p.arg(1) or "", [], None, None) for p in root.find_all("pad")]
    use = FootprintUse(
        prefix.rstrip("?") + "1", "", name, "F.Cu", "", None, [], [], set(), pads, {}
    )
    rule = next((r for r in default_rules() if r.matches(use)), None)
    if rule is None:
        return None
    nick, stock_name = split_lib_id(rule.stock)
    row = env.global_tables().footprints.get(nick)
    try:
        theirs = _pad_centres(sexpr.load(row.path / f"{stock_name}.kicad_mod").root)
    except (AttributeError, OSError, sexpr.SexprError):
        return None
    mine = _pad_centres(root)
    if not mine or len(mine) != len(theirs):
        return None
    for quarter in range(4):
        turned = theirs
        for _ in range(quarter):
            turned = [(n, -y, x) for n, x, y in turned]
        worst, used = 0.0, set()
        for number, x, y in turned:
            near = min(
                (m for m in enumerate(mine) if m[0] not in used and m[1][0] == number),
                key=lambda m: (m[1][1] - x) ** 2 + (m[1][2] - y) ** 2,
                default=None,
            )
            if near is None:
                break
            distance = ((near[1][1] - x) ** 2 + (near[1][2] - y) ** 2) ** 0.5
            if distance > TOLERANCE_MM:
                break
            used.add(near[0])
            worst = max(worst, distance)
        else:
            return rule.stock, worst
    return None


def _look_at_footprint(found, file, name, symbols, checks, provenance, limit, env) -> None:
    root = sexpr.load(file).root
    found.footprint_name, found.footprint_file = name, file
    target = found.dest.footprint_dir / f"{name}.kicad_mod"
    layers = {i.get("layer") for i in root.lists() if (i.head or "").startswith("fp_")}
    pads = {p.arg(0) or "" for p in root.find_all("pad")}
    checks.append(
        Check("F-COURTYARD", PASS if "F.CrtYd" in layers else WARN,
              "courtyard present" if "F.CrtYd" in layers else "no courtyard: KiCad's DRC will "
              "complain on every board")
    )  # fmt: skip
    if "F.Fab" not in layers:
        checks.append(Check("F-FAB", WARN, "no fabrication-layer outline"))
    attr = root.find("attr")
    if not ({"smd", "through_hole"} & set(attr.atoms() if attr else [])) and pads:
        checks.append(Check("F-TYPE", WARN, "SMD / through-hole type not set (position files)"))
    for symbol in symbols:
        numbers = {n for n, _ in _pin_numbers(symbol)}
        missing = sorted(numbers - pads)
        if missing:
            checks.append(Check("X-PINPAD", FAIL, f"symbol '{symbol.arg(0)}' has pins with no "
                                f"pad in footprint '{name}': {', '.join(missing)}"))  # fmt: skip
        else:
            extra = sorted(p for p in pads - numbers if p)
            note = f" (pads without a pin: {', '.join(extra)} - mounting/shield?)" if extra else ""
            checks.append(Check("X-PINPAD", WARN if extra else PASS,
                                f"every pin of '{symbol.arg(0)}' has its pad{note}"))  # fmt: skip
    standard = _standard_footprint(root, name, symbols, env)
    if standard is not None and not any(c.status == FAIL for c in checks):
        fpid, worst = standard
        for symbol in symbols:
            symbol.set_prop("Footprint", fpid)
        found.footprint_name, found.footprint_file = "", None
        text = (f"KiCad's standard {fpid} matches '{name}' pad for pad (same numbers, within "
                f"{worst:.2f} mm): the symbol uses it, and '{name}' is not added")  # fmt: skip
        checks.append(Check("F-STANDARD", PASS, text))
        return
    if target.is_file():
        from ..audit import footprint_signature

        if (
            footprint_signature(sexpr.load(target).root)["pads"]
            == footprint_signature(root)["pads"]
        ):
            found.already.append(f"footprint {name}")
            found.footprint_file = None
        else:
            checks.append(Check("L-CLASH", FAIL, f"the library already has a DIFFERENT footprint "
                                f"called '{name}'"))  # fmt: skip
        return
    found.record.artifacts.append(Artifact(FOOTPRINT, name, file, provenance(file)))

    # the 3D model: the one the footprint names, else the only one in the download
    refs = [m.arg(0) or "" for m in root.find_all("model")]
    stems = {Path(r.replace("\\", "/")).stem.lower() for r in refs}
    models = found.bundle.models
    step = next((m for m in models if m.stem.lower() in stems), None)
    if step is None and len(models) == 1:
        step = models[0]
    if step is None:
        text = f"{len(models)} models and the footprint names none of them"
        checks.append(Check("M-NONE", WARN, text if models else "no 3D model in the download"))
        return
    found.step_file = step
    found.record.artifacts.append(Artifact(MODEL, step.name, step, provenance(step)))
    data = step.read_bytes()
    box = stepgeom.bounding_box(data)
    found.body = place3d.body_of(root)
    if box is None or found.body is None:
        checks.append(Check("M-GEOMETRY", WARN, "the model or the footprint has no geometry to "
                            "place by - the model is left out"))  # fmt: skip
        found.step_file = None
        return
    from .addmodel import _pad_one

    found.pad_one = _pad_one(root, found.body)
    computed = place3d.candidates(box, found.body, limit, stepgeom.vertices(data))
    vendor = next((m for m in root.find_all("model")
                   if Path((m.arg(0) or "").replace("\\", "/")).stem.lower() == step.stem.lower()),
                  None)  # fmt: skip
    outline = modelalign.outline_box(root)
    if found.bundle.from_easyeda and vendor is not None and outline is not None:
        # EasyEDA centres the model's bounding box on a point; KiCad places the model's origin
        # (see `modelalign`). The importer keeps EasyEDA's body outline: centre the model on it.
        def turn(head: str) -> tuple[float, float, float]:
            node = vendor.find(head)
            values = node.find("xyz").atoms()[:3] if node is not None else ["0", "0", "0"]
            return tuple(float(v) + 0.0 for v in values)

        rotate = turn("rotate")
        turned = modelalign.rotated_box(box, rotate)
        cx, cy = (outline[0] + outline[2]) / 2, (outline[1] + outline[3]) / 2
        z = turn("offset")[2] if found.body.through_hole else -turned.min[2]
        offset = (cx - turned.centre[0], -cy - turned.centre[1], z)
        placed = place3d.Placement(
            rotate, tuple(round(v, 4) + 0.0 for v in offset), 1.0, 1.0,
            "centred on EasyEDA's body outline", tuple(round(v, 3) for v in turned.size),
        )  # fmt: skip
        computed = [placed] + [c for c in computed if c.rotate != rotate][: limit - 1]
    elif vendor is not None:  # placed by the people who drew both: first choice

        def xyz(head: str) -> tuple[float, float, float]:
            node = vendor.find(head)
            values = node.find("xyz").atoms()[:3] if node is not None else ["0", "0", "0"]
            return tuple(float(v) for v in values)

        placed = place3d.Placement(xyz("rotate"), xyz("offset"), 1.0, 1.0,
                                   f"as placed by {found.bundle.vendor}", box.size)  # fmt: skip
        computed = [placed] + [c for c in computed if (c.rotate, c.offset) !=
                               (placed.rotate, placed.offset)][: limit - 1]  # fmt: skip
    found.placements = computed
    checks.append(Check("M-GEOMETRY", PASS, "x".join(f"{v:.2f}" for v in box.size) + " mm"))


def pictures(env: KiCadEnv, found: PartLook, out_dir: Path):
    if found.footprint_file is None or found.step_file is None:
        return [], []
    return render.render_candidates(env, found.footprint_file, found.step_file,
                                    found.placements, out_dir)  # fmt: skip


# -- plan ----------------------------------------------------------------------------------


def plan(found: PartLook, choice: int = 1, text=None) -> FixPlan:
    """``text`` (symbol -> what changed): fills in its Value and Description on the way in
    (``libtext.filler``); None: as it came."""
    dest, record = found.dest, found.record
    result = FixPlan(project=f"{dest.library_root.name}: {record.name}")
    if record.blocked:
        failed = "; ".join(str(c) for c in record.checks if c.status == FAIL)
        result.skipped.append(Action(FIXER, record.name, failed))
        return result
    result.skipped += [Action(FIXER, a, "already in the library, identical - not added again")
                       for a in found.already]  # fmt: skip
    ledger_path = dest.library_root / PROVENANCE_FILE
    ledger_before = ""
    if ledger_path.is_file():  # exactly as it is on disk (git may have made it CRLF)
        with open(ledger_path, encoding="utf-8", newline="") as f:
            ledger_before = f.read()
    ledger = ledger_before

    if found.symbols:
        if text is not None:
            for symbol in found.symbols:
                done = text(symbol)
                if done:
                    result.actions.append(Action(FIXER, symbol.arg(0) or "", "; ".join(done)))
        for symbol in found.symbols:  # the symdir: one file per symbol
            path = dest.symbol_file / f"{symbol.arg(0)}.kicad_sym"
            result.edits[path] = ("", one_symbol_file(symbol))
        for symbol in found.symbols:
            result.actions.append(Action(FIXER, symbol.arg(0) or "", f"symbol added to "
                                         f"{dest.symbol_file.name}, footprint "
                                         f"'{symbol.prop('Footprint')}'"))  # fmt: skip
        artifact = record.of_kind(SYMBOL)
        if artifact:
            for symbol in found.symbols:
                key = f"symbol:{dest.symbol_file.stem}/{symbol.arg(0)}"
                about = _about(record, "S-", "X-", "L-", "P-")
                ledger = provenance_text(ledger, key, artifact.provenance, about)

    if found.footprint_file is not None:
        with open(found.footprint_file, encoding="utf-8", newline="") as f:
            doc = sexpr.parse(f.read())
        for old in doc.root.find_all("model"):
            doc.root.remove(old)
        for block in doc.root.find_all("embedded_files"):  # a vendor's embedded models go too
            doc.root.remove(block)
        note = "no 3D model"
        home = modellink.home_for(dest.library_root, None, dest.footprint_dir)
        if found.step_file is not None and found.placements and home.problem:
            result.skipped.append(Action(FIXER, found.footprint_name, f"3D model not added: "
                                         f"{home.problem}"))  # fmt: skip
        elif found.step_file is not None and found.placements:
            # a file in the library's .3dshapes, linked - never embedded (GUIDELINES 2)
            placement = found.placements[choice - 1]
            placer = modellink.Placer(home, result.files)
            link = placer.put(found.step_file.name, found.step_file.read_bytes())
            model = embed.add_model(doc.root, link)
            for head, values in (("offset", placement.offset), ("rotate", placement.rotate)):
                xyz = model.find(head).find("xyz")
                for index, value in enumerate(values):
                    xyz.set_arg(index, f"{value:.4f}".rstrip("0").rstrip(".") or "0", quoted=False)
            note = f"3D model linked as {link}, {placement.label}"
            artifact = record.of_kind(MODEL)
            ledger = provenance_text(
                ledger, f"footprint:{dest.footprint_dir.stem}/{found.footprint_name}/model",
                artifact.provenance, _about(record, "M-"))  # fmt: skip
        target = dest.footprint_dir / f"{found.footprint_name}.kicad_mod"
        result.edits[target] = ("", doc.dumps())
        text = f"footprint added to {dest.footprint_dir.name} ({note})"
        result.actions.append(Action(FIXER, found.footprint_name, text))
        key = f"footprint:{dest.footprint_dir.stem}/{found.footprint_name}"
        ledger = provenance_text(ledger, key, record.of_kind(FOOTPRINT).provenance,
                                 _about(record, "F-", "X-", "L-", "P-"))  # fmt: skip
    if ledger != ledger_before:
        result.edits[ledger_path] = (ledger_before, ledger)
        result.actions.append(Action(FIXER, PROVENANCE_FILE, "recorded where each piece came "
                                     f"from ({found.bundle.vendor})"))  # fmt: skip
    return result


def _about(record: PartRecord, *prefixes: str) -> list[Check]:
    return [c for c in record.checks if c.id.startswith(prefixes)]
