"""Finding a 3D model for a library footprint (PLAN-PARTS §6, the user 2026-10-19: "I don't know
which part I am actually finding a 3D model for").

A footprint has no part number of its own: the numbers are on the symbols that use it - the
library's, and the placed parts on every board. ``identities`` gathers them; the sources then
work from them:

- ``lcsc_step`` - the STEP LCSC / EasyEDA holds for an LCSC number (or for a maker's number,
  looked up first): no download, no file dialog;
- ``kicad_models`` - a model in KiCad's own 3D library of the footprint's name;
- ``searches`` - the model sites that need a browser (and often a login), as searches for the
  maker's number: SnapMagic, Ultra Librarian, Component Search Engine (Mouser's models come
  from there), LCSC's and Mouser's own pages;
- ``newest_download`` - what the person just downloaded from one of them: the newest STEP or zip
  in the Downloads folder since the search was opened, a zip unpacked.

And ``plan_symbol_numbers``: when every board agrees on the part, its numbers written onto the
library symbol, so the next search does not depend on a board.
"""

from __future__ import annotations

import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote_plus

STEP_SUFFIXES = (".step", ".stp")


@dataclass
class Identity:
    """One part that uses the footprint: what it is, and where it was seen."""

    mpn: str = ""
    manufacturer: str = ""
    lcsc: str = ""
    value: str = ""
    where: list[str] = field(default_factory=list)  # "photogate D11", "symbol SK6812Side"

    @property
    def key(self) -> str:
        return re.sub(r"[^0-9a-z]", "", (self.mpn or self.lcsc or self.value).lower())

    @property
    def label(self) -> str:
        bits = [self.mpn or self.value or "?"]
        if self.manufacturer:
            bits.append(self.manufacturer)
        if self.lcsc:
            bits.append(f"LCSC {self.lcsc}")
        return ", ".join(bits)


def _bare(fpid: str) -> str:
    return fpid.split(":")[-1]


def identities(fpid: str, data: dict, lib: dict | None = None) -> list[Identity]:
    """Every part number seen on a footprint: the library's symbols that name it, and the
    placed parts on every board on the dashboard (component records). The ones with a maker's
    or LCSC number first."""
    found: dict[str, Identity] = {}

    def add(mpn: str, maker: str, lcsc: str, value: str, where: str) -> None:
        one = Identity(mpn.strip(), maker.strip(), lcsc.strip().upper(), value.strip())
        known = found.setdefault(one.key or f"?{value}", one)
        known.manufacturer = known.manufacturer or one.manufacturer
        known.lcsc = known.lcsc or one.lcsc
        if where not in known.where:
            known.where.append(where)

    for row in (lib or {}).get("symbols", []):
        named = row.get("footprint") or ""
        if named and (named == fpid or _bare(named) == _bare(fpid) and ":" not in named):
            add(row.get("mpn", ""), "", row.get("lcsc", ""), row.get("name", ""),
                f"library symbol {row.get('name', '')}")  # fmt: skip
    for p in data.get("projects", []):
        for c in p.get("components") or []:
            link = ((c.get("footprint") or {}).get("link") or {}).get("lib_id", "")
            if link != fpid:
                continue
            f = c.get("fields") or {}
            add(f.get("mpn", ""), f.get("manufacturer", ""), f.get("lcsc", ""),
                c.get("value", ""), f"{p['project']} {c.get('ref', '')}")  # fmt: skip
    numbered = [i for i in found.values() if i.mpn or i.lcsc]
    bare = [i for i in found.values() if not (i.mpn or i.lcsc)]
    if len(numbered) == 1:  # the library's symbol without numbers is that same part
        for i in bare:
            numbered[0].where += [w for w in i.where if w not in numbered[0].where]
        bare = []
    ranked = sorted(numbered, key=lambda i: (not i.lcsc, i.label))
    return ranked + sorted(bare, key=lambda i: i.label)


# -- sources ----------------------------------------------------------------------------


def lcsc_step(identity: Identity) -> tuple[Path | None, str]:
    """(the STEP LCSC / EasyEDA holds for this part, what happened in words)."""
    from . import rohs
    from .parts import lcsc

    number = identity.lcsc
    if not number and identity.mpn:
        number = rohs.find_by_mpn(identity.mpn)
        if not number:
            return None, f"LCSC does not know {identity.mpn}"
    if not number:
        return None, "no LCSC or maker's number to ask with"
    try:
        folder = lcsc.fetch(number)
    except lcsc.SourceError as e:
        return None, str(e)
    steps = sorted((p for p in folder.iterdir() if p.suffix.lower() in STEP_SUFFIXES),
                   key=lambda p: p.stat().st_size, reverse=True)  # fmt: skip
    if not steps:
        return None, f"LCSC has the part ({number}) but no 3D model for it"
    return steps[0], f"LCSC's model for {number}: {steps[0].name}"


def kicad_models(footprint_name: str, models_dir: Path | None) -> list[Path]:
    """Models in KiCad's own 3D library named like the footprint (``LED_0603_1608Metric``)."""
    if models_dir is None or not models_dir.is_dir():
        return []
    wanted = footprint_name.lower()
    out = []
    for folder in models_dir.glob("*.3dshapes"):
        for suffix in STEP_SUFFIXES:
            candidate = folder / f"{footprint_name}{suffix}"
            if candidate.is_file():
                out.append(candidate)
    if not out:  # case differs on a case-sensitive file system
        out = [p for p in models_dir.glob("*.3dshapes/*")
               if p.suffix.lower() in STEP_SUFFIXES and p.stem.lower() == wanted]  # fmt: skip
    return sorted(out)


def searches(identity: Identity) -> list[tuple[str, str]]:
    """(label, address) of the places worth looking, for the browser."""
    term = identity.mpn or identity.value
    out = []
    if identity.lcsc:
        out.append(("LCSC", f"https://www.lcsc.com/product-detail/{identity.lcsc}.html"))
    if term:
        q = quote_plus(term)
        out += [
            ("SnapMagic", f"https://www.snapeda.com/search/?q={q}"),
            ("Ultra Librarian", f"https://app.ultralibrarian.com/search?queryText={q}"),
            ("Component Search Engine (Mouser's models)",
             f"https://componentsearchengine.com/search?term={q}"),
            ("Mouser", f"https://www.mouser.com/c/?q={q}"),
        ]  # fmt: skip
    return out


def downloads_folder() -> Path:
    return Path.home() / "Downloads"


def newest_download(since: float, folder: Path | None = None,
                    unpack_to: Path | None = None) -> tuple[Path | None, str]:  # fmt: skip
    """The newest STEP, or zip holding one, in the Downloads folder changed after ``since``;
    a zip's STEP (the biggest) is unpacked into ``unpack_to``."""
    folder = folder or downloads_folder()
    if not folder.is_dir():
        return None, f"no Downloads folder at {folder}"
    fresh = [p for p in folder.iterdir()
             if p.is_file() and p.suffix.lower() in (*STEP_SUFFIXES, ".zip")
             and p.stat().st_mtime >= since - 2]  # fmt: skip
    if not fresh:
        return None, ("nothing new in Downloads since the search was opened - is the download "
                      "finished, or did it go somewhere else?")  # fmt: skip
    newest = max(fresh, key=lambda p: p.stat().st_mtime)
    if newest.suffix.lower() in STEP_SUFFIXES:
        return newest, f"{newest.name} from Downloads"
    try:
        with zipfile.ZipFile(newest) as z:
            inside = [i for i in z.infolist() if not i.is_dir()
                      and Path(i.filename).suffix.lower() in STEP_SUFFIXES]  # fmt: skip
            if not inside:
                return None, f"{newest.name} has no STEP file in it"
            pick = max(inside, key=lambda i: i.file_size)
            target_dir = unpack_to or folder
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / Path(pick.filename).name
            target.write_bytes(z.read(pick))
    except zipfile.BadZipFile:
        return None, f"{newest.name} is not a readable zip"
    return target, f"{target.name}, from {newest.name} in Downloads"


def now() -> float:
    return time.time()


# -- the part's numbers onto the library symbol ---------------------------------------------


def plan_symbol_numbers(lib: dict, fpid: str, identity: Identity):
    """The maker's number, maker and LCSC Part # written onto the library symbols that name this
    footprint and lack them - offered when every board agrees on the part. A FixPlan."""
    from . import sexpr
    from .fixes import Action, FixPlan
    from .replace import _add

    plan = FixPlan(project=Path(lib["path"]).name)
    fields = {"Manufacturer Part": identity.mpn, "Manufacturer": identity.manufacturer,
              "LCSC Part #": identity.lcsc}  # fmt: skip
    for row in lib.get("symbols", []):
        named = row.get("footprint") or ""
        if not named or (named != fpid and _bare(named) != _bare(fpid)):
            continue
        folder = Path(row["file"])
        file = folder / f"{row['name']}.kicad_sym" if folder.is_dir() else folder
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8")
        doc = sexpr.parse(text)
        node = next((s for s in doc.root.find_all("symbol") if s.arg(0) == row["name"]), None)
        if node is None:
            continue
        said = []
        for name, value in fields.items():
            if not value:
                continue
            present = {(p.arg(0) or "").lower(): p for p in node.find_all("property")}
            aliases = {
                "Manufacturer Part": ("manufacturer part", "mpn", "mfr part #"),
                "Manufacturer": ("manufacturer", "jlcpcb mfr"),
                "LCSC Part #": ("lcsc #", "lcsc", "lcsc part #", "jlcpcb part #"),
            }[name]
            if any((present.get(a) is not None and present[a].arg(1)) for a in aliases):
                continue  # it already says something: not overwritten
            _add(node, name, value)
            said.append(f"{name} {value}")
        if said:
            plan.edits[file] = (text, doc.dumps())
            plan.actions.append(Action("F-PARTNUMBERS", row["name"], "; ".join(said)))
    return plan
