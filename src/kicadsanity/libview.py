"""A library as a person thinks of it: its parts (PLAN-LIBVIEW §3).

An entry is
- a symbol, with the footprint its Footprint field names (when that footprint is in this
  library) and that footprint's 3D model(s);
- a footprint no symbol of the library names, on its own;
- a 3D model file no footprint of the library refers to.

A footprint named by several symbols is in each of their entries, marked as shared - it is
never taken away with only one of them. Who uses what comes from the catalogue: the boards
KiCadSanity knows, nothing more.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import partfields
from .catalogue import FOOTPRINT, MODEL, SYMBOL, Catalogue, Entity
from .project import split_lib_id

PART, FOOTPRINT_ONLY, MODEL_ONLY = "part", "footprint", "model"


@dataclass
class Entry:
    kind: str  # part | footprint | model
    name: str
    symbol: str = ""  # the symbol's catalogue key
    symbol_file: str = ""
    symbol_library: str = ""  # its sub-library, e.g. Shared.kicad_symdir
    footprint: str = ""  # the footprint's catalogue key (when it is in this library)
    footprint_file: str = ""
    footprint_library: str = ""
    footprint_field: str = ""  # the symbol's Footprint field as written
    footprint_note: str = ""  # when the footprint is not one of this library's
    # ... and where KiCad finds it then (KiCad's own, or another library): for its picture
    # only - it is not part of this entry, and never removed with it
    footprint_elsewhere: str = ""
    shared_with: list[str] = field(default_factory=list)  # other symbols naming the footprint
    models: list[str] = field(default_factory=list)  # the footprint's model references
    model_file: str = ""  # for a model entry
    derives_from: str = ""  # the symbol `extends` another
    derived_by: list[str] = field(default_factory=list)  # symbols that `extend` this one
    value: str = ""
    description: str = ""
    part_numbers: dict[str, str] = field(default_factory=dict)
    symbol_users: str = ""  # 'sound-main (U1, U3); ...' - or ''
    footprint_users: str = ""
    boards_known: int = 0
    # its place in the standards list: "core" (always on the feeders), "kit", "retired" or ""
    standard: str = ""

    @property
    def used(self) -> bool:
        return bool(self.symbol_users or self.footprint_users)

    def to_dict(self) -> dict:
        return asdict(self) | {"used": self.used}


def _props(e: Entity) -> dict[str, str]:
    """A symbol's fields, read from its file (cached on size and time)."""
    from .components import library_symbol

    path = Path(e.file)
    node = library_symbol(path.parent if path.parent.suffix == ".kicad_symdir" else path, e.name)
    if node is None:
        return {}
    return {p.arg(0) or "": p.arg(1) or "" for p in node.find_all("property")}


def entries(cat: Catalogue, root: Path, env=None) -> list[Entry]:
    """Every part of the library at ``root``, as entries. ``env``: to find, for a symbol whose
    footprint is in another library (KiCad's own), where that footprint is."""
    rows = env.global_tables().footprints if env is not None else {}
    mine = [e for e in cat.entities if e.root == str(root)]
    symbols = [e for e in mine if e.kind == SYMBOL]
    footprints = [e for e in mine if e.kind == FOOTPRINT]
    models = [e for e in mine if e.kind == MODEL]

    def footprint_of(lib_id: str) -> Entity | None:
        """The library's footprint a Footprint field names: by a nickname KiCad has for its
        sub-library, else by the sub-library's folder name (not registered yet)."""
        nick, name = split_lib_id(lib_id)
        if not name:
            return None
        named = [f for f in footprints if f.name == name]
        found = (next((f for f in named if nick in f.nicknames), None)
                 or next((f for f in named if Path(f.sub_library).stem == nick), None)
                 or (named[0] if named and not nick else None))  # fmt: skip
        if found is None and env is not None and len(named) == 1 and nick and nick not in rows:
            # a nickname KiCad does not know, and this library has the one footprint of that
            # name: the field is out of date (a sub-library merged into another, say)
            stale[lib_id] = named[0]
            return named[0]
        return found

    stale: dict[str, Entity] = {}  # Footprint field -> the footprint it must mean
    named_by: dict[str, list[str]] = {}  # footprint key -> the symbols naming it
    linked: dict[str, Entity | None] = {}
    for s in symbols:
        f = footprint_of(s.footprint)
        linked[s.key] = f
        if f is not None:
            named_by.setdefault(f.key, []).append(s.name)
    derived: dict[str, list[str]] = {}
    for s in symbols:
        if s.extends:
            derived.setdefault(s.extends, []).append(s.name)

    from . import config, standards

    merged = standards.merge(list(dict.fromkeys([Path(root), *config.load().libraries])))

    def standing(name: str, props: dict[str, str]) -> str:
        mpn, lcsc = partfields.mpn(props), partfields.lcsc(props)
        found = merged.find_mpn(name) or merged.find_mpn(mpn) or merged.find_lcsc(lcsc)
        if found is not None:
            return found.tier
        return "retired" if merged.find_retired(mpn or name, lcsc) is not None else ""

    out: list[Entry] = []
    known = len(cat.projects)
    for s in sorted(symbols, key=lambda e: e.name.lower()):
        f = linked[s.key]
        props = _props(s)
        entry = Entry(
            PART, s.name, s.key, s.file, s.sub_library,
            footprint_field=s.footprint, value=props.get("Value", s.value),
            description=props.get("Description", "") or props.get("ki_description", ""),
            part_numbers={k: v for k, v in (
                ("MPN", partfields.mpn(props)), ("LCSC Part #", partfields.lcsc(props)),
                ("Mouser #", partfields.mouser(props)), ("Farnell #", partfields.farnell(props)),
                ("Manufacturer", partfields.manufacturer(props)),
            ) if v},
            symbol_users=cat.used_by_text(s), derives_from=s.extends,
            derived_by=sorted(derived.get(s.name, [])), boards_known=known,
            standard=standing(s.name, props),
        )  # fmt: skip
        if f is not None:
            entry.footprint, entry.footprint_file = f.key, f.file
            entry.footprint_library = f.sub_library
            entry.models = list(f.models)
            entry.shared_with = sorted(n for n in named_by[f.key] if n != s.name)
            entry.footprint_users = cat.used_by_text(f)
            if s.footprint in stale:
                nick = split_lib_id(s.footprint)[0]
                entry.footprint_note = (f"the symbol's Footprint field says {s.footprint}, but "
                                        f"KiCad knows no library '{nick}' - it is this library's "
                                        f"{f.sub_library}/{f.name}")  # fmt: skip
        elif s.footprint:
            nick, name = split_lib_id(s.footprint)
            entry.footprint_note = (f"{s.footprint} - not in this library" if nick else
                                    f"{s.footprint} - names no library")  # fmt: skip
            row = rows.get(nick)
            file = row.path / f"{name}.kicad_mod" if row is not None and row.path else None
            if file is not None and file.is_file():
                entry.footprint_elsewhere = str(file)
                entry.footprint_note = f"{s.footprint} - " + (
                    "one of KiCad's own" if row.is_stock else "in another library")
        else:
            entry.footprint_note = "no footprint named"
        out.append(entry)

    for f in sorted(footprints, key=lambda e: e.name.lower()):
        if f.key in named_by:
            continue
        out.append(Entry(
            FOOTPRINT_ONLY, f.name, footprint=f.key, footprint_file=f.file,
            footprint_library=f.sub_library, models=list(f.models),
            footprint_users=cat.used_by_text(f), boards_known=known,
        ))  # fmt: skip

    referred = {Path(m.replace("\\", "/")).name.lower() for f in footprints for m in f.models}
    for m in sorted(models, key=lambda e: e.name.lower()):
        if m.name.lower() not in referred:
            out.append(Entry(MODEL_ONLY, m.name, model_file=m.file, boards_known=known))
    return out


# -- removing parts a person chose (PLAN-LIBVIEW §6) -------------------------------------------

DELETE = "F-DELETE"


def plan_delete(cat: Catalogue, root: Path, chosen: list[Entry], boards_too: bool = False):
    """What removing the chosen entries takes away, and what it leaves and why. Writes
    nothing (``fixes.apply`` does, with an undo copy of every file)."""
    from .fixes import Action, FixPlan, _Docs
    from .libops import _remove

    plan = FixPlan(project=root.name)
    docs = _Docs()
    by_key = cat.by_key()
    # what really goes: not a part a board uses (unless asked), not one others derive from
    # that stays - so that a footprint is kept for what stays, not for what was only chosen
    used = {e.name for e in chosen if (e.symbol_users or e.footprint_users) and not boards_too}
    going = {e.name for e in chosen if e.kind == PART and e.name not in used}
    while True:
        held = {e.name for e in chosen if e.name in going
                and any(d not in going for d in e.derived_by)}  # fmt: skip
        if not held:
            break
        going -= held
    gone_footprints: set[str] = set()
    footprints = [e for e in cat.entities if e.root == str(root) and e.kind == FOOTPRINT]

    def drop_footprint(name: str, key: str, file: str, models: list[str]) -> None:
        if key in gone_footprints:
            return
        gone_footprints.add(key)
        plan.deletes.append(Path(file))
        embedded = any(m.startswith("kicad-embed://") for m in models)
        with_model = " (its 3D model with it: embedded)" if embedded else ""
        plan.actions.append(Action(DELETE, name, f"footprint removed: {Path(file).name}"
                                   + with_model))  # fmt: skip
        for ref in models:  # a model file of the library only this footprint refers to
            if ref.startswith(("kicad-embed://", "${", "$(")):
                continue
            target = (Path(file).parent / ref).resolve()
            same = target.name.lower()
            others = [f for f in footprints if f.key not in gone_footprints and any(
                Path(m.replace("\\", "/")).name.lower() == same for m in f.models)]  # fmt: skip
            if target.is_file() and root in target.parents and not others \
                    and target not in plan.deletes:  # fmt: skip
                plan.deletes.append(target)
                plan.actions.append(Action(DELETE, name, f"3D model file removed: {target.name}"))

    for e in chosen:
        users = "; ".join(u for u in (e.symbol_users, e.footprint_users) if u)
        if users and not boards_too:
            plan.skipped.append(Action(DELETE, e.name, f"used by {users} - left as it is (tick "
                                       "'also parts boards use' to remove it anyway)"))  # fmt: skip
            continue
        if users:
            plan.actions.append(Action(DELETE, e.name, f"note: used by {users} - those boards keep "
                                       "their own copies, but 'Update from library' will no "
                                       "longer find it"))  # fmt: skip
        if e.kind == PART:
            keeps = [d for d in e.derived_by if d not in going]
            if keeps:
                plan.skipped.append(Action(DELETE, e.name, f"kept: {', '.join(keeps)} derive(s) "
                                           "from it"))  # fmt: skip
                continue
            path = Path(e.symbol_file)
            if path.parent.suffix == ".kicad_symdir":
                plan.deletes.append(path)
                plan.actions.append(Action(DELETE, e.name, f"symbol removed: {path.name}"))
            elif e.symbol in by_key:
                _remove(docs, plan, DELETE, by_key[e.symbol])
            if e.footprint:
                others = [n for n in e.shared_with if n not in going]
                if others:
                    also = ", ".join(others)
                    plan.skipped.append(Action(DELETE, e.name, "its footprint is kept: it is "
                                               f"also the footprint of {also}"))  # fmt: skip
                elif e.footprint_users and not boards_too:
                    plan.skipped.append(Action(DELETE, e.name, "its footprint is kept: used by "
                                               f"{e.footprint_users}"))  # fmt: skip
                else:
                    drop_footprint(e.name, e.footprint, e.footprint_file, e.models)
        elif e.kind == FOOTPRINT_ONLY:
            drop_footprint(e.name, e.footprint, e.footprint_file, e.models)
        else:
            plan.deletes.append(Path(e.model_file))
            plan.actions.append(Action(DELETE, e.name, f"3D model file removed: {e.name}"))
    plan.edits = docs.edits()
    return plan
