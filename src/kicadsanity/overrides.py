"""Project overrides: a board's own version of a symbol or footprint from a base library.

When the base library's version does not suit one board, KiCad's own mechanism is a
project-local library: ``<project>/lib/<Project>.kicad_sym`` and ``.pretty``, registered in
the project's own ``sym-lib-table`` / ``fp-lib-table`` under the nickname ``Local``, so the
choice is explicit, versioned with the project, and editable in KiCad's own editors.

KiCadSanity adds: *override* (copy the base entity into the project library and point this
project at it), a ledger of why and of what the base looked like at the time
(``lib/kcs-overrides.toml``), a check that keeps the divergence visible (P-OVR-01: how the
override differs from the base, whether the base has changed since), and the two ways back -
*fold back* (the override becomes the base version, for every board) and *drop* (this
project returns to the base). All as Improvements: worked out, shown, then applied with undo.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from . import gitops, register, sexpr, signatures
from .checks import INFO, WARNING, Issue
from .fixes import Action, FixPlan, _Docs
from .kicadenv import KiCadEnv
from .project import Project, read_project, split_lib_id

NICK = "Local"
LEDGER = "kcs-overrides.toml"
_EMPTY_SYMBOL_LIB = (
    '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "kicadsanity")\n'
    '\t(generator_version "10.0")\n)\n'
)
SYMBOL, FOOTPRINT = "symbol", "footprint"


# -- where things are ------------------------------------------------------------------------------


def local_folder(project: Project) -> Path:
    return project.dir / "lib"


def local_file(project: Project, kind: str) -> Path:
    name = project.name.replace(" ", "_")
    return local_folder(project) / (f"{name}.kicad_sym" if kind == SYMBOL else f"{name}.pretty")


def ledger_path(project: Project) -> Path:
    return local_folder(project) / LEDGER


def read_ledger(project: Project) -> dict[str, dict]:
    path = ledger_path(project)
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def quoted(text: str) -> str:
    """A TOML basic string (json's escaping is a subset of TOML's)."""
    return json.dumps(text)


def ledger_text(entries: dict[str, dict]) -> str:
    out = ["# KiCadSanity: this project's overrides of base-library parts (why, and what the",
           "# base looked like when the override was taken). Machine paths are never stored.", ""]  # fmt: skip  # noqa: E501
    for lib_id, entry in sorted(entries.items()):
        out.append(f"[{quoted(lib_id)}]")
        for key, value in sorted(entry.items()):
            out.append(f"{key} = {quoted(str(value))}")
        out.append("")
    return "\n".join(out)


# -- finding the base --------------------------------------------------------------------------------  # noqa: E501


def base_node(env: KiCadEnv, project: Project, lib_id: str, kind: str):
    """(file, node) of the base entity ``Nick:Name`` as KiCad resolves it for this project
    (a project-table row hides a global one), or None."""
    nick, name = split_lib_id(lib_id)
    _, tables = env.for_project(project.dir)
    row = (tables.symbols if kind == SYMBOL else tables.footprints).get(nick)
    if row is None or row.path is None or not row.path.exists():
        return None
    if kind == FOOTPRINT:
        file = row.path / f"{name}.kicad_mod"
        if not file.is_file():
            return None
        return file, sexpr.load(file).root
    files = [row.path] if row.path.is_file() else sorted(row.path.glob("*.kicad_sym"))
    for file in files:
        root = sexpr.load(file).root
        node = next((s for s in root.find_all("symbol") if s.arg(0) == name), None)
        if node is not None:
            return file, node
    return None


def _relink_project(docs: _Docs, project: Project, kind: str, old_id: str, new_id: str,
                    keeper: sexpr.SList | None) -> list[str]:  # fmt: skip
    """This project's uses of ``old_id`` -> ``new_id``; the embedded copy becomes ``keeper``."""
    refs: list[str] = []
    if project.schematic:
        for sheet in project.schematic.sheets:
            root = docs.get(sheet).root
            newline = "\r\n" if "\r\n" in docs.before[sheet] else "\n"
            for inst in root.find_all("symbol"):
                if kind == SYMBOL and inst.get("lib_id") == old_id:
                    inst.find("lib_id").set_arg(0, new_id, quoted=True)
                    refs.append(inst.prop("Reference") or "?")
                elif kind == FOOTPRINT and inst.prop("Footprint") == old_id:
                    inst.set_prop("Footprint", new_id)
                    refs.append(inst.prop("Reference") or "?")
            lib_symbols = root.find("lib_symbols")
            if lib_symbols is None:
                continue
            if kind == FOOTPRINT:
                for s in lib_symbols.find_all("symbol"):
                    if s.prop("Footprint") == old_id:
                        s.set_prop("Footprint", new_id)
                continue
            old = next((s for s in lib_symbols.find_all("symbol") if s.arg(0) == old_id), None)
            if old is not None:
                if not any(s.arg(0) == new_id for s in lib_symbols.find_all("symbol")):
                    copy = (keeper if keeper is not None else old).clone().relayout(2, newline)
                    copy.set_arg(0, new_id, quoted=True)
                    lib_symbols.insert_after(copy, after=old)
                    copy.ws = old.ws
                lib_symbols.remove(old)
    if project.board and kind == FOOTPRINT:
        root = docs.get(project.board.file).root
        for fp in root.find_all("footprint"):
            if fp.arg(0) == old_id:
                fp.set_arg(0, new_id, quoted=True)
                refs.append(fp.prop("Reference") or "?")
    return sorted(set(refs))


def _ensure_table_row(docs: _Docs, plan: FixPlan, project: Project, kind: str) -> None:
    table = project.dir / ("sym-lib-table" if kind == SYMBOL else "fp-lib-table")
    head = "sym_lib_table" if kind == SYMBOL else "fp_lib_table"
    text = table.read_text(encoding="utf-8") if table.is_file() else ""
    if text and any(n.get("name") == NICK for n in sexpr.parse(text).root.find_all("lib")):
        return
    rel = local_file(project, kind).name
    after = register._add_row(text, head, NICK, f"${{KIPRJMOD}}/lib/{rel}")
    plan.edits[table] = (text, after)
    plan.actions.append(Action("F-OVERRIDE", table.name,
                               f"project library '{NICK}' registered in the project's own table"))  # fmt: skip  # noqa: E501


# -- the operations -----------------------------------------------------------------------------------  # noqa: E501


def plan_override(env: KiCadEnv, pro: Path, kind: str, lib_id: str, why: str = "") -> FixPlan:
    """Copy ``lib_id``'s base version into this project's library and use it from there."""
    project = read_project(pro)
    plan = FixPlan(project=project.name)
    docs = _Docs()
    nick, name = split_lib_id(lib_id)
    if nick == NICK:
        plan.skipped.append(Action("F-OVERRIDE", lib_id, "already this project's own version"))
        return plan
    found = base_node(env, project, lib_id, kind)
    if found is None:
        plan.skipped.append(Action("F-OVERRIDE", lib_id, "the base library's copy was not found"))
        return plan
    base_file, node = found
    new_id = f"{NICK}:{name}"
    target = local_file(project, kind)
    if kind == SYMBOL:
        if not target.is_file():
            docs.before[target] = ""
            docs.docs[target] = sexpr.parse(_EMPTY_SYMBOL_LIB)
        root = docs.get(target).root
        if any(s.arg(0) == name for s in root.find_all("symbol")):
            plan.skipped.append(Action("F-OVERRIDE", lib_id, f"{target.name} already has {name}"))
            return plan
        copy = node.clone().relayout(1, "\n")
        root.insert_after(copy)
        copy.ws = "\n\t"
        keeper = copy
    else:
        file = target / f"{name}.kicad_mod"
        if file.exists():
            plan.skipped.append(Action("F-OVERRIDE", lib_id, f"{file.name} is already there"))
            return plan
        with open(base_file, encoding="utf-8", newline="") as f:
            plan.edits[file] = ("", f.read())
        keeper = None
    plan.actions.append(Action("F-OVERRIDE", lib_id,
                               f"copied from {base_file.name} into the project's {target.name}"))  # fmt: skip  # noqa: E501
    _ensure_table_row(docs, plan, project, kind)
    refs = _relink_project(docs, project, kind, lib_id, new_id, keeper)
    plan.actions.append(Action("F-OVERRIDE", project.name,
                               f"{', '.join(refs) or 'no part yet'}: now {new_id}"))  # fmt: skip
    logical, style = signatures.signatures(kind, node)
    entries = read_ledger(project)
    entries[new_id] = {"kind": kind, "from": lib_id, "base_logical": logical,
                       "base_style": style, "why": why or ""}  # fmt: skip
    ledger = ledger_path(project)
    plan.edits[ledger] = (ledger.read_text(encoding="utf-8") if ledger.is_file() else "",
                          ledger_text(entries))  # fmt: skip
    plan.edits |= docs.edits()
    return plan


def _local_node(project: Project, kind: str, name: str):
    target = local_file(project, kind)
    if kind == FOOTPRINT:
        file = target / f"{name}.kicad_mod"
        return (file, sexpr.load(file).root) if file.is_file() else None
    if not target.is_file():
        return None
    root = sexpr.load(target).root
    node = next((s for s in root.find_all("symbol") if s.arg(0) == name), None)
    return (target, node) if node is not None else None


def plan_drop(env: KiCadEnv, pro: Path, local_id: str) -> FixPlan:
    """This project goes back to the base version; its own copy is removed."""
    project = read_project(pro)
    plan = FixPlan(project=project.name)
    docs = _Docs()
    entry = read_ledger(project).get(local_id)
    if entry is None:
        plan.skipped.append(Action("F-DROP-OVERRIDE", local_id, "not in the overrides ledger"))
        return plan
    kind, base_id = entry["kind"], entry["from"]
    found = base_node(env, project, base_id, kind)
    if found is None:
        plan.skipped.append(Action("F-DROP-OVERRIDE", local_id,
                                   f"the base {base_id} is no longer there: keep the override"))  # fmt: skip  # noqa: E501
        return plan
    _, keeper = found
    _, name = split_lib_id(local_id)
    refs = _relink_project(
        docs, project, kind, local_id, base_id, keeper if kind == SYMBOL else None
    )
    plan.actions.append(Action("F-DROP-OVERRIDE", project.name,
                               f"{', '.join(refs) or 'no part'}: back to {base_id}"))  # fmt: skip
    local = _local_node(project, kind, name)
    if local is not None:
        file, node = local
        if kind == SYMBOL:
            docs.get(file).root.remove(next(s for s in docs.get(file).root.find_all("symbol")
                                            if s.arg(0) == name))  # fmt: skip
            plan.actions.append(Action("F-DROP-OVERRIDE", name, f"removed from {file.name}"))
        else:
            plan.deletes.append(file)
            plan.actions.append(Action("F-DROP-OVERRIDE", name, f"{file.name} removed"))
    entries = read_ledger(project)
    entries.pop(local_id, None)
    ledger = ledger_path(project)
    plan.edits[ledger] = (ledger.read_text(encoding="utf-8"), ledger_text(entries))
    plan.edits |= docs.edits()
    return plan


def plan_fold_back(env: KiCadEnv, pro: Path, local_id: str) -> FixPlan:
    """The override becomes the base library's version (every board gets it), then this
    project drops the override. The base library's git rules apply."""
    project = read_project(pro)
    plan = FixPlan(project=project.name)
    entry = read_ledger(project).get(local_id)
    if entry is None:
        plan.skipped.append(Action("F-FOLD-BACK", local_id, "not in the overrides ledger"))
        return plan
    kind, base_id = entry["kind"], entry["from"]
    _, name = split_lib_id(local_id)
    found, local = base_node(env, project, base_id, kind), _local_node(project, kind, name)
    if found is None or local is None:
        plan.skipped.append(Action("F-FOLD-BACK", local_id, "base or override copy not found"))
        return plan
    base_file, base = found
    local_file_, mine = local
    branch = gitops.shared_default_branch(base_file.parent)
    if branch:
        plan.skipped.append(Action("F-FOLD-BACK", local_id,
                                   f"the base library is shared and on its default branch "
                                   f"'{branch}': make a branch first"))  # fmt: skip
        return plan
    verdict, notes = signatures.compare(kind, base, mine)
    if verdict == signatures.IDENTICAL:
        plan.skipped.append(Action("F-FOLD-BACK", local_id,
                                   "identical to the base already - just drop the override"))  # fmt: skip  # noqa: E501
        return plan
    docs = _Docs()
    if kind == SYMBOL:
        root = docs.get(base_file).root
        newline = "\r\n" if "\r\n" in docs.before[base_file] else "\n"
        old = next(s for s in root.find_all("symbol") if s.arg(0) == name)
        copy = mine.clone().relayout(1, newline)
        root.insert_after(copy, after=old)
        copy.ws = old.ws
        root.remove(old)
    else:
        with open(local_file_, encoding="utf-8", newline="") as f:
            text = f.read().replace(f'(footprint "{name}"', f'(footprint "{name}"', 1)
        with open(base_file, encoding="utf-8", newline="") as f:
            before = f.read()
        plan.edits[base_file] = (before, text)
    plan.actions.append(Action("F-FOLD-BACK", base_id,
                               f"{base_file.name} now holds this project's version ({verdict} "
                               f"difference: {'; '.join(notes)})"))  # fmt: skip
    plan.edits |= docs.edits()
    drop = plan_drop(env, pro, local_id)
    plan.actions += drop.actions
    plan.skipped += drop.skipped
    plan.deletes += drop.deletes
    for path, (before, after) in drop.edits.items():
        plan.edits[path] = (plan.edits[path][0], after) if path in plan.edits else (before, after)
    return plan


# -- the check ----------------------------------------------------------------------------------------  # noqa: E501


def check_overrides(env: KiCadEnv, project: Project) -> list[Issue]:
    """P-OVR-01: every override this project holds, and how it stands to the base now."""
    found: list[Issue] = []
    for local_id, entry in sorted(read_ledger(project).items()):
        kind, base_id = entry.get("kind", SYMBOL), entry.get("from", "")
        _, name = split_lib_id(local_id)
        base = base_node(env, project, base_id, kind)
        local = _local_node(project, kind, name)
        why = f" ({entry['why']})" if entry.get("why") else ""
        if local is None:
            found.append(Issue("P-OVR-01", WARNING, name,
                               f"listed as an override of {base_id}{why}, but the project's "
                               "copy is gone - drop the override or put it back",
                               ["F-DROP-OVERRIDE"], {"local_id": local_id, "state": "missing"}))  # fmt: skip  # noqa: E501
            continue
        if base is None:
            found.append(Issue("P-OVR-01", INFO, name,
                               f"overrides {base_id}{why}; the base copy no longer exists, so "
                               "this is the only version", [], {"local_id": local_id}))  # fmt: skip
            continue
        verdict, notes = signatures.compare(kind, base[1], local[1])
        b_logical, b_style = signatures.signatures(kind, base[1])
        drifted = b_logical != entry.get("base_logical") or b_style != entry.get("base_style")
        if verdict == signatures.IDENTICAL:
            text = f"overrides {base_id}{why} but is identical to it now - the override could be dropped"  # noqa: E501
            severity = INFO
        else:
            text = f"overrides {base_id}{why}: {verdict} difference - {'; '.join(notes)}"
            severity = INFO
        if drifted:
            text += ". The BASE has changed since the override was taken: look at both"
            severity = WARNING
        found.append(Issue("P-OVR-01", severity, name, text,
                           ["F-FOLD-BACK", "F-DROP-OVERRIDE"],
                           {"local_id": local_id, "verdict": verdict, "drifted": drifted}))  # fmt: skip  # noqa: E501
    return found
