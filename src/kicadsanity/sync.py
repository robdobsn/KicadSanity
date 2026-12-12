"""Every part on a board synced with a library (PLAN-SYNC).

KiCad copies every part into a design and keeps of its source only a name, which may point at
a shared library, at a library inside the project folder, or at nothing. The rule here: every
placed symbol, footprint and 3D model comes from a shared library (one on the dashboard, or
KiCad's own), and a board never has a library of its own.

Y1 (this module so far) detects: the board libraries - rows of the project's own
``sym-lib-table`` / ``fp-lib-table`` whose files are inside the project folder - which
placed parts come from them, symbols with no library at all, footprints with no library
part, and 3D models read from the project folder. ``issues`` turns that into findings
(P-SYNC-01, -06, -10), ``block`` into the scan's ``sync`` summary. An archived board
(``[sync] archived = true`` in its ``kicadsanity.toml``, the user 2026-10-18) has no findings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .checks import WARNING, Issue
from .fixes import Action, FixPlan
from .kicadenv import KiCadEnv, LibRow, resolve_model
from .project import Project

SYMBOL, FOOTPRINT = "symbol", "footprint"
_PRJ_VARS = ("${KIPRJMOD}", "$(KIPRJMOD)")


@dataclass
class BoardLibrary:
    """A library the board has of its own: one row of its project table."""

    nickname: str
    kind: str  # SYMBOL | FOOTPRINT
    uri: str
    path: Path | None
    refs: list[str] = field(default_factory=list)  # placed parts that come from it

    @property
    def label(self) -> str:
        where = self.path.name if self.path is not None else self.uri
        return f"{self.kind} library '{self.nickname}' ({where})"


@dataclass
class Detection:
    """What on one board is not from a shared library (Y1)."""

    libraries: list[BoardLibrary] = field(default_factory=list)
    embedded_only: list[str] = field(default_factory=list)  # symbols with no library
    no_library: list[str] = field(default_factory=list)  # footprints with no library part
    project_models: list[tuple[str, str]] = field(default_factory=list)  # (ref, model)
    home: Path | None = None
    archived: str | None = None

    def from_board_library(self, kind: str) -> list[str]:
        return sorted({r for lib in self.libraries if lib.kind == kind for r in lib.refs},
                      key=_ref_key)  # fmt: skip

    @property
    def unsynced(self) -> int:
        """Placed parts (symbols and footprints counted apart) not from a shared library."""
        return (len(self.from_board_library(SYMBOL)) + len(self.from_board_library(FOOTPRINT))
                + len(self.embedded_only) + len(self.no_library))  # fmt: skip


def _ref_key(ref: str) -> tuple[str, int]:
    prefix = ref.rstrip("0123456789")
    digits = ref[len(prefix) :]
    return prefix, int(digits) if digits else 0


def is_board_library(row: LibRow, project_dir: Path) -> bool:
    """A row of the project's own table whose files are inside the project folder: by
    ``${KIPRJMOD}`` (or KiCad 5's ``$(KIPRJMOD)``), or by a path that resolves there."""
    if row.scope != "project":
        return False
    if any(v in row.uri for v in _PRJ_VARS):
        return True
    if row.path is None:
        return False
    try:
        row.path.resolve().relative_to(Path(project_dir).resolve())
    except ValueError:
        return False
    return True


def archived(project_dir: Path) -> str | None:
    """Why this board is left out of the sync rule, or None. 2026-10-18: archived
    boards - never built again - are the one exemption."""
    from .standards import project_notes

    sync = project_notes(project_dir).get("sync", {})
    if sync.get("archived"):
        return str(sync.get("reason") or "archived: not built again")
    return None


def plan_archive(project_dir: Path, on: bool, reason: str = "") -> FixPlan:
    """Write (or lift) ``[sync] archived = true`` in the project's kicadsanity.toml."""
    from .standards import PROJECT_FILE, notes_text, project_notes

    path = Path(project_dir) / PROJECT_FILE
    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    notes = project_notes(project_dir)
    if on:
        notes["sync"] = {"archived": True, "reason": reason or "archived: not built again"}
    else:
        notes.pop("sync", None)
    after = notes_text(notes) if notes else ""
    plan = FixPlan(project=Path(project_dir).name)
    if after == before:
        return plan
    if not after:
        plan.deletes.append(path)
    else:
        plan.edits[path] = (before, after)
    plan.actions.append(Action("F-ARCHIVE", path.name,
                               f"sync.archived = true: {notes['sync']['reason']}" if on
                               else "archived lifted: the board is back under the sync rule"))  # fmt: skip  # noqa: E501
    return plan


def detect(project: Project, env: KiCadEnv, home: Path | None = None) -> Detection:
    """What on this board does not come from a shared library."""
    found = Detection(home=home, archived=archived(project.dir))
    variables, tables = env.for_project(project.dir)
    own: dict[tuple[str, str], BoardLibrary] = {}
    for kind, rows in ((SYMBOL, tables.symbols), (FOOTPRINT, tables.footprints)):
        for nick, row in sorted(rows.items()):
            if is_board_library(row, project.dir):
                own[(kind, nick)] = BoardLibrary(nick, kind, row.uri, row.path)
    if project.schematic:
        for s in project.schematic.symbols:  # power symbols too: rescue libraries hold them
            nick = s.lib_id.split(":", 1)[0] if ":" in s.lib_id else ""
            if not nick:
                found.embedded_only.append(s.ref)
            elif (SYMBOL, nick) in own:
                own[(SYMBOL, nick)].refs.append(s.ref)
    if project.board:
        for fp in project.board.footprints:
            if not fp.nickname:
                found.no_library.append(fp.ref)
            elif (FOOTPRINT, fp.nickname) in own:
                own[(FOOTPRINT, fp.nickname)].refs.append(fp.ref)
            for m in fp.models:
                ref = resolve_model(m, variables, project.dir, fp.embedded)
                if ref.kind in ("embedded", "stock") or ref.path is None:
                    continue
                try:
                    ref.path.resolve().relative_to(project.dir.resolve())
                except ValueError:
                    continue
                found.project_models.append((fp.ref, m))
    found.libraries = list(own.values())
    found.embedded_only = sorted(set(found.embedded_only), key=_ref_key)
    found.no_library = sorted(set(found.no_library), key=_ref_key)
    return found


def _refs(refs: list[str], limit: int = 12) -> str:
    return ", ".join(refs[:limit]) + (f" ... ({len(refs)})" if len(refs) > limit else "")


def issues(found: Detection) -> list[Issue]:
    """P-SYNC-01 (placed parts not from a shared library), P-SYNC-06 (a board library,
    used or not), P-SYNC-10 (nowhere to move them to)."""
    if found.archived:
        return []
    out: list[Issue] = []
    for lib in found.libraries:
        used = (f"{len(lib.refs)} placed {lib.kind}(s) come from it" if lib.refs
                else "nothing placed comes from it any more")  # fmt: skip
        out.append(Issue("P-SYNC-06", WARNING, lib.label,
                         f"the board has a library of its own - {used}; its parts belong in a "
                         "shared library, and the board linked there",
                         ["F-ADOPT"], {"nickname": lib.nickname, "kind": lib.kind,
                                       "uri": lib.uri, "refs": lib.refs}))  # fmt: skip
        if lib.refs:
            out.append(Issue("P-SYNC-01", WARNING, _refs(lib.refs),
                             f"{lib.kind}(s) from the board's own library '{lib.nickname}', not "
                             "a shared one", ["F-ADOPT"],
                             {"nickname": lib.nickname, "kind": lib.kind, "refs": lib.refs}))  # fmt: skip  # noqa: E501
    if found.embedded_only:
        out.append(Issue("P-SYNC-01", WARNING, _refs(found.embedded_only),
                         "symbol(s) with no library at all - only the schematic's own copy",
                         ["F-ADOPT"], {"kind": SYMBOL, "refs": found.embedded_only}))  # fmt: skip
    if found.no_library:
        out.append(Issue("P-SYNC-01", WARNING, _refs(found.no_library),
                         "footprint(s) with no library part - only the board's own copy",
                         ["F-ADOPT"], {"kind": FOOTPRINT, "refs": found.no_library}))  # fmt: skip
    if found.project_models:
        refs = sorted({r for r, _ in found.project_models}, key=_ref_key)
        out.append(Issue("P-SYNC-01", WARNING, _refs(refs),
                         "3D model(s) read from the project folder, not from a library: "
                         + ", ".join(sorted({m for _, m in found.project_models})[:3]),
                         ["F-ADOPT"], {"kind": "model", "refs": refs}))  # fmt: skip
    if out and found.home is None:
        out.append(Issue("P-SYNC-10", WARNING, "home library",
                         "no home library is set for this board's folder, so its own parts have "
                         "nowhere to go - choose one ('kcs config set-home')", []))  # fmt: skip
    return out


def block(found: Detection) -> dict:
    """The scan's ``sync`` summary: the state and the counts behind it."""
    state = ("archived" if found.archived else
             "board library" if found.unsynced or found.libraries or found.project_models
             else "no board library")  # fmt: skip
    return {
        "state": state,
        "archived": found.archived or "",
        "libraries": [{"nickname": lib.nickname, "kind": lib.kind, "uri": lib.uri,
                       "used": len(lib.refs)} for lib in found.libraries],  # fmt: skip
        "symbols_from_board": len(found.from_board_library(SYMBOL)),
        "footprints_from_board": len(found.from_board_library(FOOTPRINT)),
        "embedded_only": len(found.embedded_only),
        "no_library": len(found.no_library),
        "project_models": len(found.project_models),
        "unsynced": found.unsynced,
        "home": str(found.home) if found.home else "",
    }


# -- Y2: the sync record and the three-way comparison ---------------------------------------
#
# The record (kicad-parts.lock, beside the .kicad_pro, in git with the board) holds for every
# library part the board uses a fingerprint of the LIBRARY's copy when the board took it - the
# library file is exact, so a hash of it is too - and where that copy can be read again: a
# local content cache, or the library's git history (commit + path). The BOARD's copy is never
# hashed: on a board, pads carry the part's rotation and rounding, so it is compared tolerantly
# (components.compare_symbol / compare_footprint, swap.library_difference) with the library
# now, or with the recorded version when the library has moved on.

LOCK = "kicad-parts.lock"
STOCK = "kicad"  # the library name recorded for KiCad's own libraries

IN_SYNC = "in sync"
STALE = "in sync, record behind"  # the board took the library's newer version (KiCad's Update)
BEHIND = "library moved on"
EDITED = "board copy edited"
BOTH = "both changed"
UNRECORDED = "not recorded"


@dataclass
class LibraryPart:
    """A library's copy of a part, and where it came from."""

    kind: str
    lib_id: str
    node: object  # sexpr.SList
    file: Path
    library: str  # the library's folder name, or STOCK
    commit: str  # the library's git commit ("+" when the file has uncommitted changes) / KiCad
    path: str  # the file inside the library's repository (posix), or inside KiCad's folder

    @property
    def stock(self) -> bool:
        return self.library == STOCK


@dataclass
class PartState:
    kind: str
    lib_id: str
    refs: list[str]
    state: str
    words: list[str] = field(default_factory=list)  # what differs, for a person
    mixed: list[str] = field(default_factory=list)  # copies that differ while others do not
    library: LibraryPart | None = None
    record: dict | None = None


def lock_path(project: Project) -> Path:
    return project.pro.with_name(LOCK)


def read_lock(project: Project) -> dict[str, dict]:
    import tomllib

    try:
        data = tomllib.loads(lock_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and " " in k}


def lock_text(entries: dict[str, dict], kicad: str, synced: str) -> str:
    import json

    out = ["# KiCadSanity: the library version of every part this board uses (PLAN-SYNC).",
           "# Written by `kcs sync record`; a person's notes go in kicadsanity.toml.", "",
           "[board]", f"synced = {json.dumps(synced)}", f"kicad = {json.dumps(kicad)}", ""]  # fmt: skip  # noqa: E501
    for key in sorted(entries):
        out.append(f"[{json.dumps(key)}]")
        for name, value in sorted(entries[key].items()):
            out.append(f"{name} = {json.dumps(value)}")
        out.append("")
    return "\n".join(out)


def _key(kind: str, lib_id: str) -> str:
    return f"{kind} {lib_id}"


def cache_home() -> Path:
    from .modelfetch import cache_dir

    return cache_dir().parent / "sync"


def _model_shas(node) -> list[str]:
    """The 3D models a footprint carries embedded, by content."""
    import hashlib

    from . import embed

    return sorted(hashlib.sha256(f.data).hexdigest()[:16] for f in embed.read_embedded(node)
                  if f.data and not f.is_stub)  # fmt: skip


def fingerprint(kind: str, node) -> dict[str, str]:
    """The library copy's fingerprint: logical and style signatures, the pins' positions (a
    placed symbol's wires reach for them), the embedded models' contents."""
    from . import signatures
    from .standards import pin_geometry

    logical, style = signatures.signatures(kind, node)
    extra = (signatures._digest(pin_geometry(node)) if kind == SYMBOL
             else signatures._digest(_model_shas(node)))  # fmt: skip
    return {"logical": logical, "style": style,
            "fingerprint": signatures._digest([logical, style, extra])}  # fmt: skip


def _repository(file: Path) -> tuple[Path | None, str]:
    from . import gitops

    done = gitops._git(file.parent, "rev-parse", "--show-toplevel")
    if done.returncode != 0:
        return None, ""
    root = Path(done.stdout.strip())
    commit = gitops.head(root)
    dirty = gitops._git(root, "status", "--porcelain", "--", str(file)).stdout.strip()
    return root, commit[:12] + ("+" if dirty else "")


def library_part(env: KiCadEnv, project: Project, tables, kind: str,
                 lib_id: str) -> LibraryPart | None:  # fmt: skip
    """The shared library's copy of ``lib_id`` as KiCad resolves it for this board; None when
    it is not found or comes from a board library (that is P-SYNC-01's)."""
    from . import components, sexpr

    nick, _, name = lib_id.partition(":")
    rows = tables.symbols if kind == SYMBOL else tables.footprints
    row = rows.get(nick) if name else None
    if row is None or row.path is None or row.disabled or is_board_library(row, project.dir):
        return None
    try:
        if kind == SYMBOL:
            node = components.library_symbol(row.path, name)
            file = row.path / f"{name}.kicad_sym" if row.path.is_dir() else row.path
        else:
            file = row.path / f"{name}.kicad_mod"
            node = sexpr.load(file).root if file.is_file() else None
    except (OSError, ValueError):
        return None
    if node is None:
        return None
    if row.is_stock:
        inside = f"{row.path.name}/{file.name}" if file != row.path else row.path.name
        return LibraryPart(kind, lib_id, node, file, STOCK, f"kicad {env.install.version}",
                           inside)  # fmt: skip
    root, commit = _repository(file)
    try:
        rel = file.resolve().relative_to(root.resolve()).as_posix() if root else file.name
    except ValueError:
        rel = file.name
    library = root.name if root else row.path.parent.name
    return LibraryPart(kind, lib_id, node, file, library, commit, rel)


def _store(part: LibraryPart, print_: str) -> None:
    """Keep the library copy's text by its fingerprint, so the version a board took can be
    read again after the library has moved on (machine-local; git is the fallback)."""
    home = cache_home()
    home.mkdir(parents=True, exist_ok=True)
    target = home / f"{print_}.{part.kind}"
    if not target.is_file():
        target.write_text(part.node.dumps(), encoding="utf-8")


def recorded_copy(entry: dict, kind: str, name: str):
    """The library copy a board took: from the cache, else from the library's git history."""
    from . import gitops, sexpr
    from .config import load

    cached = cache_home() / f"{entry.get('fingerprint', '')}.{kind}"
    if cached.is_file():
        try:
            return sexpr.parse(cached.read_text(encoding="utf-8")).root
        except ValueError:
            pass
    commit = str(entry.get("commit", ""))
    if entry.get("library") == STOCK or not commit or commit.endswith("+"):
        return None
    for root in load().libraries:
        if Path(root).name != entry.get("library"):
            continue
        done = gitops._git(Path(root), "show", f"{commit}:{entry.get('path', '')}")
        if done.returncode != 0:
            return None
        try:
            parsed = sexpr.parse(done.stdout).root
        except ValueError:
            return None
        if kind == FOOTPRINT:
            return parsed
        return next((s for s in parsed.find_all("symbol") if s.arg(0) == name), None)
    return None


def _board_copies(project: Project) -> dict[tuple[str, str], list[tuple[str, object]]]:
    """(kind, lib id) -> [(reference, the board's copy)]: one schematic copy per symbol (all
    its instances share it), one board copy per footprint."""
    from . import components, sexpr

    out: dict[tuple[str, str], list[tuple[str, object]]] = {}
    if project.schematic:
        nodes, lib_names = components._embedded_nodes(project)
        for s in project.schematic.symbols:
            if ":" not in s.lib_id:
                continue
            own = nodes.get(s.sheet_file, {})
            node = own.get(lib_names.get(s.uuid, "")) or own.get(s.lib_id)
            if node is not None:
                refs = out.setdefault((SYMBOL, s.lib_id), [])
                if s.ref not in {r for r, _ in refs}:
                    refs.append((s.ref, node))
    if project.board:
        root = sexpr.load(project.board.file).root
        for fp in root.find_all("footprint"):
            fpid = fp.arg(0) or ""
            if ":" in fpid:
                out.setdefault((FOOTPRINT, fpid), []).append((fp.prop("Reference") or "?", fp))
    return out


def _differs(kind: str, own, library) -> list[str]:
    """How a board's copy differs from a library copy, in words; [] when only by rounding."""
    from . import components

    if kind == SYMBOL:
        found = components.compare_symbol(own, library)
        if found.state == components.IDENTICAL:
            return []
        return found.differences or [found.state]
    found = components.compare_footprint(own, library)
    words = found.differences if found.state != components.IDENTICAL else []
    mine, theirs = _model_shas(own), _model_shas(library)
    if mine and theirs and mine != theirs:
        words = [*words, "3D model: a different file embedded"]
    elif theirs and not own.find_all("model"):  # J2 on thermocouple, 2026-10-18
        words = [*words, "3D model: the library's copy has one, the board's has none"]
    return words


def assess(project: Project, env: KiCadEnv) -> list[PartState]:
    """Every shared-library part the board uses, against the library now and the record."""
    _, tables = env.for_project(project.dir)
    lock = read_lock(project)
    out: list[PartState] = []
    for (kind, lib_id), copies in sorted(_board_copies(project).items()):
        lib = library_part(env, project, tables, kind, lib_id)
        if lib is None:
            continue  # a board library's part (P-SYNC-01), or not found (P-SYM-03 / DRC)
        refs = sorted((r for r, _ in copies), key=_ref_key)
        now = fingerprint(kind, lib.node)
        vs_library = {ref: _differs(kind, node, lib.node) for ref, node in copies}
        differing = sorted((r for r, w in vs_library.items() if w), key=_ref_key)
        mixed = differing if differing and len(differing) < len(copies) else []
        words = next((w for w in vs_library.values() if w), [])
        entry = lock.get(_key(kind, lib_id))
        state = PartState(kind, lib_id, refs, IN_SYNC, words, mixed, lib, entry)
        if entry is None:
            state.state = UNRECORDED
        elif entry.get("fingerprint") == now["fingerprint"]:
            state.state = EDITED if differing else IN_SYNC
        else:
            old = recorded_copy(entry, kind, lib_id.partition(":")[2])
            if not differing:
                state.state = STALE  # the board already has the library's newer version
            elif old is not None and not any(_differs(kind, n, old) for _, n in copies):
                state.state = BEHIND
                state.words = _differs(kind, old, lib.node) or ["the library's copy changed"]
            else:
                state.state = BOTH
        out.append(state)
    return out


def record_plan(project: Project, env: KiCadEnv, today: str) -> tuple[FixPlan, list[PartState]]:
    """F-RECORD: write the record for every shared-library part whose board copy equals the
    library's now; the others keep their entry (or have none) and are returned."""
    states = assess(project, env)
    lock = read_lock(project)
    entries = dict(lock)
    left: list[PartState] = []
    plan = FixPlan(project=project.name)
    for s in states:
        if s.state not in (IN_SYNC, STALE, UNRECORDED) or (s.state == UNRECORDED and s.words):
            left.append(s)
            continue
        lib = s.library
        print_ = fingerprint(s.kind, lib.node)
        entry = {"library": lib.library, "commit": lib.commit, "path": lib.path,
                 "logical": print_["logical"], "style": print_["style"],
                 "fingerprint": print_["fingerprint"], "refs": s.refs}  # fmt: skip
        old = lock.get(_key(s.kind, s.lib_id), {})
        same = {k: v for k, v in old.items() if k != "taken"} == entry
        entry["taken"] = old.get("taken", today) if same else today
        entries[_key(s.kind, s.lib_id)] = entry
        if not same:
            source = lib.commit if lib.stock else f"{lib.library} {lib.commit}"
            plan.actions.append(Action("F-RECORD", s.lib_id,
                                       f"{s.kind} recorded as taken from {source}"))  # fmt: skip
        _store(lib, print_["fingerprint"])
    if plan.actions:
        path = lock_path(project)
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        plan.edits[path] = (before, lock_text(entries, env.install.version, today))
    return plan, left


def record_issues(states: list[PartState]) -> list[Issue]:
    """P-SYNC-02 (library moved on), -03 (board copy edited), -04 (both), -05 (not recorded),
    -08 (copies of one footprint differ on the board)."""
    from .checks import INFO

    out: list[Issue] = []
    plain: list[PartState] = []  # not recorded, and the board's copy equals the library's
    for s in states:
        target = _refs(s.refs)
        what = f"{s.kind} {s.lib_id}"
        detail = "; ".join(s.words[:3])
        evidence = {"kind": s.kind, "lib_id": s.lib_id, "refs": s.refs, "state": s.state}
        if s.state == BEHIND:
            taken = (s.record or {}).get("taken", "")
            out.append(Issue("P-SYNC-02", INFO, target,
                             f"{what}: the library has moved on since the board took it "
                             f"({taken}): {detail}", ["F-REFRESH"], evidence))  # fmt: skip
        elif s.state == EDITED:
            out.append(Issue("P-SYNC-03", WARNING, _refs(s.mixed or s.refs),
                             f"{what}: the board's copy was changed since it was taken from the "
                             f"library: {detail}", [], evidence))  # fmt: skip
        elif s.state == BOTH:
            out.append(Issue("P-SYNC-04", WARNING, target,
                             f"{what}: both the board's copy and the library changed since the "
                             f"board took it: {detail}", [], evidence))  # fmt: skip
        elif s.state == UNRECORDED and not s.words:
            plain.append(s)
        elif s.state == UNRECORDED:
            out.append(Issue("P-SYNC-05", INFO, target,
                             f"{what}: not in the sync record; the board's copy differs from the "
                             f"library's: {detail}", [], evidence))  # fmt: skip
        if s.mixed and s.kind == FOOTPRINT:
            out.append(Issue("P-SYNC-08", WARNING, _refs(s.mixed),
                             f"{what}: these copies differ from the library while the board's "
                             f"other copies of it do not: {detail}", ["F-REFRESH"], evidence))  # fmt: skip  # noqa: E501
    if plain:
        # one finding, not one per part: a board never recorded has a line for every part it
        # uses, all saying the same (liquid-sensor: 90 of its 102 notes)
        kinds = {k: sum(s.kind == k for s in plain) for k in (SYMBOL, FOOTPRINT)}
        counted = " and ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in kinds.items() if n)
        names = ", ".join(s.lib_id for s in plain[:6]) + (" ..." if len(plain) > 6 else "")
        out.append(Issue("P-SYNC-05", INFO, counted,
                         f"{counted} not in the sync record yet ('kcs sync record' takes "
                         f"{'it' if len(plain) == 1 else 'them'}): "
                         f"{names}", [],
                         {"state": UNRECORDED, "lib_ids": [s.lib_id for s in plain],
                          "refs": sorted({r for s in plain for r in s.refs})}))  # fmt: skip
    return out


def record_counts(states: list[PartState]) -> dict[str, int]:
    from collections import Counter

    return dict(Counter(s.state for s in states))
