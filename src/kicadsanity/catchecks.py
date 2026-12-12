"""Checks that need the whole picture: the catalogue of every library and every known board.

Duplicates by name and by content, matches to KiCad's own footprints, KiCad's library tables,
what no known board uses, sub-libraries with nothing left in them, and copies of old KiCad
stock libraries. All of it REPORTS. Nothing here removes anything, and "used by no board"
always means "no board the app knows about" - other boards exist.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from . import manifest as manifest_mod
from . import nicknames, sexpr, signatures
from .catalogue import FOOTPRINT, MODEL, SYMBOL, Catalogue, Entity
from .checks import ERROR, INFO, WARNING, Issue
from .kicadenv import KiCadEnv

_OLD_STOCK_VARS = re.compile(r"\$\{(KISYS3DMOD|KISYSMOD|KICAD_SYMBOL_DIR)\}")
KINDS = {SYMBOL: "symbol", FOOTPRINT: "footprint", MODEL: "3D model"}


def _place(e: Entity) -> str:
    nick = f" ({', '.join(e.nicknames)})" if e.nicknames else " (not registered in KiCad)"
    return f"{Path(e.root).name}/{e.sub_library}{nick}"


def _users(cat: Catalogue, e: Entity) -> str:
    text = cat.used_by_text(e)
    return f"used by {text}" if text else "used by no known board"


def _node(e: Entity) -> sexpr.SList | None:
    try:
        root = sexpr.load(Path(e.file)).root
    except (OSError, sexpr.SexprError, UnicodeDecodeError):
        return None
    if e.kind == FOOTPRINT:
        return root
    return next((s for s in root.find_all("symbol") if s.arg(0) == e.name), None)


def _compare(a: Entity, b: Entity) -> list[str]:
    na, nb = _node(a), _node(b)
    if na is None or nb is None:
        return []
    return signatures.compare(a.kind, na, nb)[1]


# -- duplicates --------------------------------------------------------------------------------


def duplicate_issues(cat: Catalogue) -> list[Issue]:
    found: list[Issue] = []
    for kind in (SYMBOL, FOOTPRINT, MODEL):
        for group in cat.same_name(kind):
            logicals = {e.logical for e in group}
            styles = {e.style for e in group}
            places = "; ".join(f"{_place(e)}: {_users(cat, e)}" for e in group)
            if len(logicals) == 1:
                style_note = "" if len(styles) == 1 else " (they differ only in style)"
                found.append(Issue(
                    "L-DUP-01", WARNING, f"{KINDS[kind]} {group[0].name}",
                    f"the same {KINDS[kind]} is kept in {len(group)} places{style_note}: "
                    f"{places}. One copy would do; which nickname a board uses decides which "
                    "copy it gets",
                    [], {"kind": kind, "verdict": "identical" if len(styles) == 1 else "style",
                         "places": [e.key for e in group]},
                ))  # fmt: skip
            else:
                a = group[0]
                b = next(e for e in group if e.logical != a.logical)
                notes = _compare(a, b) if kind != MODEL else ["different geometry"]
                found.append(Issue(
                    "L-DUP-03", WARNING, f"{KINDS[kind]} {group[0].name}",
                    f"two DIFFERENT {KINDS[kind]}s share this name: {places}. "
                    f"{_place(a)} vs {_place(b)}: {'; '.join(notes) or 'they differ'}. A board "
                    "gets one or the other depending on the nickname it uses, and 'Update from "
                    "library' can silently change it: rename one, or retire one",
                    [], {"kind": kind, "verdict": "logical", "notes": notes,
                         "places": [e.key for e in group]},
                ))  # fmt: skip
        for group in cat.same_thing(kind):
            names = sorted({e.name for e in group})
            if len(names) < 2:
                continue
            places = "; ".join(f"{e.name} in {_place(e)}: {_users(cat, e)}" for e in group)
            values = sorted({e.value for e in group if e.value})
            if kind == SYMBOL and len(values) > 1:
                advice = (
                    f"one symbol per part number ({', '.join(values[:4])}"
                    f"{' ...' if len(values) > 4 else ''}) is how they were imported; KiCad's "
                    "way is one symbol with the value set on each part in the schematic"
                )
            else:
                advice = "One name would do"
            found.append(Issue(
                "L-DUP-04", WARNING, f"{KINDS[kind]} {' = '.join(names)}",
                f"these are the same {KINDS[kind]} under {len(names)} names (no logical "
                f"difference): {places}. {advice}",
                [], {"kind": kind, "names": names, "values": values,
                     "places": [e.key for e in group]},
            ))  # fmt: skip
    return found


def stock_issues(cat: Catalogue, stock: dict[str, list[str]]) -> list[Issue]:
    """L-DUP-05: a footprint of yours that is, pad for pad, one of KiCad's own."""
    found: list[Issue] = []
    for e in cat.entities:
        if e.kind != FOOTPRINT or e.logical not in stock:
            continue
        same = stock[e.logical]
        found.append(Issue(
            "L-DUP-05", INFO, f"footprint {e.name}",
            f"{_place(e)}: identical (pads, courtyard, type) to KiCad's own "
            f"{', '.join(same[:3])}{' ...' if len(same) > 3 else ''}; {_users(cat, e)}. Boards "
            "could use KiCad's, which is maintained with every release",
            [], {"stock": same, "entity": e.key},
        ))  # fmt: skip
    return found


# -- KiCad's library tables ---------------------------------------------------------------------


def table_issues(cat: Catalogue, env: KiCadEnv) -> list[Issue]:
    found: list[Issue] = []
    users: dict[str, set[str]] = {}
    for u in cat.uses:
        nick = u.lib_id.split(":", 1)[0] if ":" in u.lib_id else ""
        if nick:
            users.setdefault(nick, set()).add(u.project_name)
    tables = env.global_tables()
    for kind, rows in (("symbol", tables.symbols), ("footprint", tables.footprints)):
        for nick, row in sorted(rows.items()):
            if row.is_stock:
                continue
            if row.path is None:
                why = f"uses the undefined variable(s) {', '.join(row.missing_vars)}"
            elif not row.path.exists():
                why = f"points at {row.path}, which does not exist"
            elif row.disabled:
                why = "is disabled"
            else:
                continue
            who = sorted(users.get(nick, ()))
            found.append(Issue(
                "L-REG-03", ERROR if who else WARNING, f"{kind} library '{nick}'",
                f"KiCad's {kind} library table ({row.table.name}) has an entry that {why}"
                + (f"; used by {', '.join(who)}" if who else "; no known board uses it")
                + ". Point it at the right folder, define the variable, or remove the entry "
                "(Preferences, Manage Libraries)",
                [], {"nickname": nick, "uri": row.uri, "table": str(row.table), "users": who},
            ))  # fmt: skip
    for pro in cat.projects:
        try:
            _, project_tables = env.for_project(Path(pro).parent)
        except Exception:
            continue
        for row in project_tables.shadowed:
            found.append(Issue(
                "L-DUP-02", WARNING, f"library '{row.nickname}'",
                f"{Path(pro).stem}: the project's own library table registers '{row.nickname}' "
                f"as well, hiding the global entry ({row.uri}). Fine if it is a deliberate "
                "project override; a trap if the two differ",
                [], {"project": pro, "nickname": row.nickname},
            ))  # fmt: skip
    return found


# -- per library: usage, empty, stock copies -------------------------------------------------------


def library_issues(cat: Catalogue, root: Path) -> list[Issue]:
    found: list[Issue] = []
    mine = [e for e in cat.entities if e.root == str(root)]
    unused = {e.key for e in cat.unused(str(root))}
    boards = len(cat.projects)
    twins: Counter = Counter(e.logical for e in cat.entities if e.logical)
    by_sub: dict[str, list[Entity]] = {}
    for e in mine:
        by_sub.setdefault(e.sub_library, []).append(e)
    for sub, entities in sorted(by_sub.items()):
        idle = [e for e in entities if e.key in unused]
        if idle:
            found.append(Issue(
                "L-ORPH-03", INFO, sub,
                f"{len(idle)} of {len(entities)} used by no board the app knows about "
                f"({boards} known); other boards exist - nothing is removed on this basis",
                [], {"unused": len(idle), "total": len(entities), "boards_known": boards},
            ))  # fmt: skip
        elsewhere = [e for e in idle if twins[e.logical] > 1]
        if entities and len(idle) == len(entities) and len(elsewhere) == len(entities):
            found.append(Issue(
                "L-EMPTY-01", INFO, sub,
                f"nothing here is used by a known board, and every one of its {len(entities)} "
                f"{KINDS[entities[0].kind]}s exists, identically, somewhere else - a candidate "
                "for retirement once every board is known (your decision)",
                [], {"entities": len(entities), "boards_known": boards},
            ))  # fmt: skip
    return found


def stock_copy_issues(cat: Catalogue, root: Path, stock: dict[str, list[str]]) -> list[Issue]:
    """L-STOCKCOPY-01: a .pretty that is a copy of an old KiCad stock library."""
    found: list[Issue] = []
    footprints = [e for e in cat.entities if e.root == str(root) and e.kind == FOOTPRINT]
    by_sub: dict[str, list[Entity]] = {}
    for e in footprints:
        by_sub.setdefault(e.sub_library, []).append(e)
    unused = {e.key for e in cat.unused(str(root), FOOTPRINT)}
    for sub, entities in sorted(by_sub.items()):
        old = {e.key for e in entities if any(_OLD_STOCK_VARS.search(m) for m in e.models)}
        old_refs = len(old)
        matched = [e for e in entities if e.logical in stock]
        telling = old | {e.key for e in matched}
        # a handful of footprints prove nothing; a third of a real folder does
        if len(entities) < 5 or len(telling) * 3 < len(entities):
            continue
        used = [e for e in entities if e.key not in unused]
        examples = "; ".join(f"{e.name} = {stock[e.logical][0]}" for e in matched[:3])
        found.append(Issue(
            "L-STOCKCOPY-01", INFO, sub,
            f"looks like a copy of an old KiCad stock library ({old_refs} of {len(entities)} "
            f"footprints point at KiCad-5 model paths; {len(matched)} are identical to a current "
            f"KiCad footprint{': ' + examples if examples else ''}). {len(used)} used by known "
            f"boards ({', '.join(e.name for e in used[:5])}{' ...' if len(used) > 5 else ''}). "
            "KiCad 10 ships the current versions; nothing is removed on this basis",
            [], {"old_refs": old_refs, "matched": len(matched), "used": [e.name for e in used],
                 "matches": {e.name: stock[e.logical] for e in matched}},
        ))  # fmt: skip
    return found


def _sub_library_path(e: Entity) -> Path:
    """The file or folder KiCad registers for the sub-library an entity is in: a single
    .kicad_sym file, or the folder for a .kicad_symdir (one symbol per file) or .pretty."""
    path = Path(e.file)
    if e.kind == SYMBOL and path.parent.suffix != ".kicad_symdir":
        return path
    return path.parent


def manifest_issues(cat: Catalogue, env: KiCadEnv, root: Path, m) -> list[Issue]:
    """L-LAY-01: a sub-library whose entities belong elsewhere by the manifest; L-DEP-01: a
    known board using a deprecated lib id."""
    found: list[Issue] = []
    by_sub: dict[str, list[Entity]] = {}
    for e in cat.entities:
        # a 3D model file is never moved: its footprint links a copy in the library's
        # .3dshapes folder (L-STR-04), and what is left is a loose file for a person
        if e.root == str(root) and e.kind != MODEL:
            by_sub.setdefault(e.sub_library, []).append(e)
    unused = {e.key for e in cat.unused(str(root))}
    for sub, entities in sorted(by_sub.items()):
        kind = entities[0].kind
        home = m.home_of(sub, kind)
        if home in ("", manifest_mod.KEEP, manifest_mod.LATER):
            continue
        if kind == SYMBOL and home == sub.removesuffix(".kicad_sym") + ".kicad_symdir":
            continue  # its own unpacked form: the split step (L-STR-02), not a move
        target = next((_sub_library_path(x)
                       for x in cat.entities if x.root == str(root) and x.sub_library == home), None)  # fmt: skip  # noqa: E501
        if target is None:
            target = root / home
        used = [e for e in entities if e.key not in unused]
        found.append(Issue(
            "L-LAY-01", INFO, sub,
            f"by the manifest, its {len(entities)} {KINDS[kind]}(s) belong in {home} "
            f"({len(used)} used by known boards). Consolidating moves them there and points "
            "every known board at the target",
            [], {"target": home, "target_path": str(target), "count": len(entities),
                 "used": [e.name for e in used]},
        ))  # fmt: skip
    for old, new in sorted(m.deprecated.items()):
        users = sorted({f"{u.project_name} ({u.ref})" for u in cat.uses if u.lib_id == old})
        if users:
            found.append(Issue(
                "L-DEP-01", WARNING, old,
                f"deprecated by the manifest (use {new} instead); still used by "
                f"{', '.join(users)}", [], {"replacement": new},
            ))  # fmt: skip
    return found


def policy_issues(cat: Catalogue, manifests: dict) -> list[Issue]:
    """L-USE-01: a known board uses a personal library's part when a base library holds the
    same thing - the base is where everyone should get it from."""
    found: list[Issue] = []
    roles = {root: (m.role if m else "personal") for root, m in manifests.items()}
    if "base" not in roles.values():
        return found
    base = {e.logical: e for e in cat.entities if roles.get(e.root) == "base" and e.logical}
    seen: set[str] = set()
    for u in cat.uses:
        if not u.entity or u.entity in seen:
            continue
        e = next((x for x in cat.entities if x.key == u.entity), None)
        if e is None or roles.get(e.root) == "base" or e.logical not in base:
            continue
        seen.add(u.entity)
        twin = base[e.logical]
        users = cat.used_by_text(e)
        found.append(Issue(
            "L-USE-01", WARNING, f"{KINDS[e.kind]} {e.name}",
            f"{users} use it from the personal library {_place(e)}, but the base library "
            f"{_place(twin)} holds the same thing ({twin.name}) - the base is where every "
            "board should get it from",
            [], {"kind": e.kind, "places": [twin.key, e.key]},
        ))  # fmt: skip
    return found


def check_catalogue(
    cat: Catalogue, env: KiCadEnv, roots: list[Path], stock: dict[str, list[str]] | None
) -> tuple[list[Issue], dict[str, list[Issue]]]:
    """(findings across libraries, findings per library root)."""
    manifests = {str(r): manifest_mod.read(r) for r in roots}
    across = duplicate_issues(cat) + table_issues(cat, env) + policy_issues(cat, manifests)
    if stock:
        across += stock_issues(cat, stock)
    per_root = {}
    by_nickname = nicknames.library_issues(cat, env, roots)
    for root in roots:
        mine = library_issues(cat, root) + by_nickname.get(str(root), [])
        if stock:
            mine += stock_copy_issues(cat, root, stock)
        m = manifests.get(str(root))
        if m is not None:
            mine += manifest_issues(cat, env, root, m)
        per_root[str(root)] = mine
    return across, per_root
