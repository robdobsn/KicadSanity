"""NiceGUI dashboard. A thin view over ``scan.overview()``; all logic lives in the engine.

Local, single-user app: one shared ``State`` holds the latest scan for every browser tab.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from nicegui import background_tasks, ui

from . import (
    cascade,
    config,
    fixes,
    gitops,
    kicadenv,
    launch,
    libtext,
    nicknames,
    promote,
    standards,
    ui_components,
    ui_jobs,
    ui_libops,
    ui_libview,
    ui_manifest,
    ui_overrides,
    ui_parts,
    ui_rename,
    ui_restructure,
    ui_rohs,
    ui_settings,
    ui_standards,
    uitask,
    undo,
    upgrade,
    wizard,
)
from . import jobs as jobs_mod
from . import state as sanity_state
from .scan import overview

GOOD, WARN, BAD, MUTED = "positive", "warning", "negative", "grey-6"
KIND_COLOR = {
    "library": GOOD, "stock": GOOD, "ok": GOOD,
    "local": WARN, "external": WARN, "embedded": WARN, "unregistered": WARN,
    "missing": BAD, "none": BAD, "empty": BAD, "unreadable": BAD,
    "exempt": MUTED, "": MUTED,
}  # fmt: skip
LAMP_COLOR = {"green": GOOD, "amber": WARN, "red": BAD, "grey": MUTED}
SEVERITY_COLOR = {"error": BAD, "warning": WARN, "info": "info"}
SOURCE_ORDER = ("library", "stock", "embedded", "local", "external", "missing", "none")
PROMOTE_DESCRIPTIONS = promote.DESCRIPTIONS
# KiCad DRC violation types the dashboard never offers to accept: they are not a matter of
# margins, the board would not work
NEVER_ACCEPT = {"shorting_items", "tracks_crossing", "hole_clearance"}


@dataclass
class State:
    data: dict | None = None
    scanned_at: str = ""
    busy: str = ""  # description of the running job, "" when idle
    rules: bool = False
    error: str = ""
    open_tabs: list[str] = field(default_factory=list)  # "lib:<path>" / "pro:<path>"
    plans: dict = field(default_factory=dict)  # project path -> FixPlan awaiting a decision
    # project path -> how that plan was asked for: {"title", "library", "swap_targets",
    # "allow_drc"} - so it can be made again (narrower, or accepting a DRC violation)
    plan_args: dict = field(default_factory=dict)
    fix_results: dict = field(default_factory=dict)  # project path -> last apply/verify result
    stamps: dict = field(default_factory=dict)  # block path -> disk_stamp() when last scanned
    stale_libs: list[str] = field(default_factory=list)  # libraries changed on disk since
    refreshed: str = ""  # what was last re-read by itself, and when
    parts: dict = field(default_factory=dict)  # library path -> ui_parts.ModelJob in progress
    # fold-out panels that are open (the page is redrawn often; they must not snap shut)
    folds: dict = field(default_factory=dict)
    filters: dict = field(default_factory=dict)  # table -> its filter text (a model's footprint)
    warnings_too: bool = False  # hold a footprint change back for a new DRC warning too
    lib_notes: dict = field(default_factory=dict)
    # the last full scan's catalogue and KiCad footprint index ("catalogue", "stock"): one
    # project is scanned again with them (PLAN-COMPONENTS: where else each part is)
    parts_index: dict = field(default_factory=dict)
    # a library's entries (PLAN-LIBVIEW), with the catalogue they were made from, and the
    # making of its pictures in the background: path -> (catalogue, entries) / progress
    lib_entries: dict = field(default_factory=dict)
    picture_jobs: dict = field(default_factory=dict)  # library path -> (ok, what just happened)
    # improvements being worked out / made: they live here, not in a dialog (jobs.py)
    jobs: jobs_mod.Jobs = field(default_factory=jobs_mod.Jobs)
    rohs: dict = field(default_factory=dict)  # project path -> the RoHS check in hand / last
    code_changed: bool = False  # KiCadSanity's code on disk is not what this process runs
    # bumped whenever what every tab shows has changed (a scan finished, a project re-read):
    # each open tab redraws when it sees a new one (Dashboard.tick)
    version: int = 0


async def scan_everything(state: State) -> None:
    """Every library and project, into ``state`` - for all the tabs open on it."""
    try:
        cfg = config.load()
        data = await uitask.io_bound(
            overview,
            cfg.libraries,
            config.discover_projects(cfg),
            state.rules,
            True,
            True,
            state.parts_index,
        )
        state.data = data
        state.scanned_at = f"{datetime.now():%H:%M:%S}"
        state.error = ""
        blocks = data["libraries"] + data["projects"]
        state.stamps = {b["path"]: disk_stamp(b) for b in blocks}
        state.stale_libs.clear()
        state.refreshed = ""
    except asyncio.CancelledError:  # the app is stopping
        raise
    except Exception as e:  # show, don't crash the page - and say where, in the console
        import traceback

        traceback.print_exc()
        state.error = (f"{type(e).__name__}: {e} (the full report is in the window kcs ui "
                       "runs in)")  # fmt: skip
    finally:
        state.busy = ""
        state.version += 1


# -- presentation helpers -----------------------------------------------------------


def git_label(git: dict) -> str:
    """'branch · state' for the Git column (the block carries both, so a scan made before
    the label existed still shows something)."""
    if git.get("label"):
        return git["label"]
    return f"{git['branch']} · {git['summary']}" if git.get("branch") else git["summary"]


def pct_color(value: int | None) -> str:
    if value is None:
        return MUTED
    return GOOD if value >= 100 else WARN if value >= 80 else BAD


def sources_text(counts: dict[str, int]) -> str:
    return ", ".join(f"{k} {counts[k]}" for k in SOURCE_ORDER if counts.get(k)) or "–"


def sources_color(counts: dict[str, int]) -> str:
    if not counts:
        return MUTED
    if counts.get("missing") or counts.get("none"):
        return BAD
    return WARN if counts.get("local") or counts.get("external") or counts.get("embedded") else GOOD


def severities(summary: dict) -> tuple[int, int, int]:
    s = summary.get("by_severity", {})
    return s.get("error", 0), s.get("warning", 0), s.get("info", 0)


ROW_CHOICES = [100, 200, 500, 0]  # rows shown per table page; 0 is Quasar's "All"
_rows = {"shown": ROW_CHOICES[0]}


def rows_shown() -> int:
    return _rows["shown"]


def paged(table: ui.table) -> ui.table:
    """The rows-per-page choices, the same for every table - and a choice made in one table
    holds for all of them, and across the page's redraws (until the dashboard is restarted)."""

    def remember(e) -> None:
        chosen = (e.args or {}).get("rowsPerPage") if isinstance(e.args, dict) else None
        if chosen in ROW_CHOICES:
            _rows["shown"] = chosen

    table.props(f":rows-per-page-options='{ROW_CHOICES}'")
    table.on("update:pagination", remember)
    return table


WATCH_SECONDS = 4.0  # how often the files on disk are compared with what was scanned


def code_now() -> str:
    """KiCadSanity's own code as it is on disk (sizes and times of its files)."""
    from . import scancache

    return scancache.code_stamp()


# the code this dashboard is running: KiCadSanity updated on disk while 'kcs ui' runs is not
# what the page shows (2026-10-21: the Library tab's new Standard column was missing -
# the window had been started an hour before it was added)
CODE_STARTED = code_now()


def disk_stamp(block: dict) -> tuple:
    """A cheap fingerprint of what a project or library looks like on disk right now: its
    KiCad files (edited in KiCad?) and its git state (committed? switched branch?).
    Differs from the one taken at scan time = what the dashboard shows is out of date."""
    folder = Path(block.get("dir") or block.get("path", ""))
    stamp: list = []
    try:
        if "dir" in block:  # a project: its own files
            files = [f for f in folder.iterdir()
                     if f.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb")]  # fmt: skip
        else:  # a library: its symbol files and footprint folders
            kinds = (".kicad_sym", ".kicad_symdir", ".pretty", ".lib", ".toml")
            files = [f for f in folder.iterdir() if f.suffix in kinds]
        root = block.get("git", {}).get("root")
        if root:
            files += [Path(root, ".git", name) for name in ("HEAD", "index")]
        for f in sorted(files):
            try:
                info = f.stat()
                stamp.append((str(f), info.st_mtime_ns, info.st_size))
            except OSError:
                stamp.append((str(f), 0, 0))
    except OSError:
        pass
    return tuple(stamp)


# findings with no automatic fix: where a person does it
_BY_HAND = {
    "P-3D-02": "library tab → Footprints → 'Add a 3D model to a footprint'",
    "P-3D-01": "library tab → Footprints → 'Add a 3D model to a footprint'",
    "P-SYM-05": "harmless; by hand in KiCad's symbol editor if it bothers you",
    "P-TBL-01": "remove the entry - KiCad, with this project open: Preferences → Manage "
                "Footprint (or Symbol) Libraries → Project Specific Libraries",
    "P-TBL-02": "if the board should use KiCad's library of that name, remove the board's own "
                "entry - KiCad: Preferences → Manage Footprint (or Symbol) Libraries → Project "
                "Specific Libraries",
    "L-NICK-01": "the library's Restructure step 'Register every sub-library in KiCad under "
                 "its folder name' does it",
    "L-NICK-02": "keep one - KiCad: Preferences → Manage Footprint (or Symbol) Libraries",
}  # fmt: skip


def way_to_fix(issue: dict) -> str:
    """For one finding, in plain words: what fixes it and where that is done."""
    if issue["evidence"].get("accepted"):
        return "You chose to leave this as it is (Decisions tab, to think again)."
    if issue["evidence"].get("decision"):
        return "Needs your choice - 'Go to Decisions' below shows the options."
    built = built_fixers(issue["fixers"])
    if built:
        every = fixes.DESCRIPTIONS | promote.DESCRIPTIONS
        what = "; or: ".join(every[name].split(":")[0].split(" (")[0] for name in built)
        return f"KiCadSanity can do it - {what}. 'Go to Improvements' below."
    return "No automatic fix: " + _BY_HAND.get(issue["check"], "by hand, in KiCad") + "."


def built_fixers(names: list[str]) -> list[str]:
    """Of the fixers a finding names, the ones that exist. The catalogue names fixers that are
    planned but not built yet; the dashboard must not promise those."""
    built = set(fixes.DESCRIPTIONS) | set(promote.DESCRIPTIONS)
    return [n for n in names if n in built]


def library_job_files(lib: dict, job: dict) -> list[Path]:
    """The files a library-wide improvement (``Dashboard.LIBRARY_JOBS``) works on."""
    mine = [i for i in lib.get("issues", []) if i["check"] == job["check"]]
    if job["rows"] != "footprints":
        return sorted(
            {Path(s["path"]) for s in lib.get("sub_libraries", []) if s["kind"] == "symbols"}
        )
    names = {i["target"].split(":")[-1] for i in mine}
    names |= {n for i in mine for n in i["evidence"].get("footprints", [])}
    return sorted({Path(f["file"]) for f in lib.get("footprints", []) if f["name"] in names})


def decisions(project: dict, accepted: bool = False) -> list[dict]:
    """Findings only a person can settle (they carry a decision key): open ones, or the ones
    already accepted as they are."""
    return [
        i
        for i in project.get("issues", [])
        if i.get("evidence", {}).get("decision") and bool(i["evidence"].get("accepted")) == accepted
    ]


def decision_cards(project: dict) -> list[dict]:
    """The open decisions as the things a person sees: one card per blocked part (together
    with the 'same part, different footprints' finding it explains), then the rest."""
    todo = decisions(project)
    groups = [i for i in todo if "footprints" in i["evidence"]]
    cards, explained = [], set()
    for issue in todo:
        ev = issue["evidence"]
        if ev.get("blocked") != "drc":
            continue
        group = next(
            (g for g in groups
             if issue["target"] in g["evidence"]["footprints"].get(ev["current"], [])
             and ev["wanted"] in g["evidence"]["footprints"]),
            None,
        )  # fmt: skip
        if group is not None:
            explained.add(group["evidence"]["decision"])
        cards.append({"blocked": issue, "group": group})
    cards += [
        {"blocked": None, "group": g} for g in groups if g["evidence"]["decision"] not in explained
    ]
    cards += [
        {"blocked": None, "group": None, "library": i}
        for i in todo
        if "differences" in i["evidence"]
    ]
    return cards


def library_rows(data: dict) -> list[dict]:
    rows = []
    for lib in data["libraries"]:
        c, comp = lib.get("counts", {}), lib.get("completeness", {})
        e, w, i = severities(lib["summary"])
        rows.append(
            {
                "key": "lib:" + lib["path"],
                "name": lib["library"],
                "present": "yes" if lib["present"] else "MISSING",
                "present_color": GOOD if lib["present"] else BAD,
                "git": git_label(lib["git"]),
                "git_color": LAMP_COLOR[lib["git"]["lamp"]],
                "registered": f"{c.get('registered', 0)}/{c.get('sub_libraries', 0)}",
                "registered_color": GOOD
                if c.get("registered") == c.get("sub_libraries")
                else WARN
                if c.get("registered")
                else BAD,
                # the names boards use to reach it (PLAN-COMPONENTS §6)
                "nicknames": " · ".join(
                    f"{nick} ({what})" for nick, what in nicknames.library_nicknames(lib)
                )
                or "none registered",
                "symbols": c.get("symbols", 0),
                "footprints": c.get("footprints", 0),
                "sym_pct": "–" if comp.get("symbols_pct") is None else f"{comp['symbols_pct']}%",
                "sym_pct_color": pct_color(comp.get("symbols_pct")),
                "fp_pct": "–"
                if comp.get("footprints_pct") is None
                else f"{comp['footprints_pct']}%",
                "fp_pct_color": pct_color(comp.get("footprints_pct")),
                "errors": e,
                "warnings": w,
                "infos": i,
            }  # fmt: skip
        )
    return rows


def updates_label(block: dict | None) -> tuple[str, str]:
    """The KiCad updates cell: what Update Symbols from Library / Update PCB from Schematic
    would change (kicadupdates). Nothing on a finished board."""
    if not block:
        return "–", MUTED
    text = block.get("label", "")
    if text == "nothing to change":
        return text, GOOD
    real = (block.get("symbols") or []) + [c for c in (block.get("board") or [])
                                           if not c.get("notes")]  # fmt: skip
    return text, WARN if real or block.get("board") is None else MUTED


def sync_label(block: dict) -> tuple[str, str]:
    """The Sync cell (PLAN-SYNC): does every part come from a shared library?"""
    if block.get("state") == "archived":
        return "archived", MUTED
    parts = block.get("parts") or {}
    if block.get("state") == "no board library":
        changed = parts.get("board copy edited", 0) + parts.get("both changed", 0)
        if changed:
            return f"{changed} board copy(ies) changed since taken", WARN
        if parts.get("library moved on"):
            return f"{parts['library moved on']} behind the library", MUTED
        if parts.get("not recorded"):
            return f"{parts['not recorded']} not recorded", MUTED
        return "synced", GOOD
    n = block.get("unsynced", 0)
    if n:
        return f"{n} part(s) not from a shared library", WARN
    if block.get("libraries"):
        return "unused board library", WARN
    return f"{block.get('project_models', 0)} 3D model(s) from the project folder", WARN


def project_rows(data: dict) -> list[dict]:
    rows = []
    for p in data["projects"]:
        row = {"key": "pro:" + p["path"], "name": p["project"], "status": "", "parts": "",
               "symbols": "–", "footprints": "–", "models": "–", "erc": "–", "drc": "–",
               "symbols_color": MUTED, "footprints_color": MUTED, "models_color": MUTED,
               "git": "", "git_color": MUTED, "errors": 0, "warnings": 0, "infos": 0,
               "decide": "–", "decide_color": MUTED, "rohs": "–", "rohs_color": MUTED,
               "feeders": "–", "feeders_color": MUTED, "sync": "–", "sync_color": MUTED,
               "loaded": "–",
               "updates": "–", "updates_color": MUTED}  # fmt: skip
        if "error" in p:
            row.update(status=p["error"], status_color=BAD)
        else:
            row.update(git=git_label(p["git"]), git_color=LAMP_COLOR[p["git"]["lamp"]])
            if p["needs_upgrade"]:
                row.update(status="needs KiCad upgrade", status_color=WARN)
            else:
                s = p["sources"]
                e, w, i = severities(p["summary"])
                row.update(
                    status="ok" if not e else "problems",
                    status_color=GOOD if not e else BAD,
                    parts=p["part_count"],
                    symbols=sources_text(s.get("symbols", {})),
                    symbols_color=sources_color(s.get("symbols", {})),
                    footprints=sources_text(s.get("footprints", {})),
                    footprints_color=sources_color(s.get("footprints", {})),
                    models=sources_text(s.get("models", {})),
                    models_color=sources_color(s.get("models", {})),
                    errors=e, warnings=w, infos=i,
                )  # fmt: skip
                if p.get("components") and "error" not in p["components"][0]:
                    cells = ui_components.project_cells(p)  # counts of parts, by library
                    row.update(parts=len(p["components"]), symbols_chips=cells["symbols"],
                               footprints_chips=cells["footprints"],
                               models_chips=cells["models"])  # fmt: skip
                    std = p.get("standards") or {}
                    if std.get("exempt"):
                        row.update(feeders="exempt", feeders_chips=[], feeders_color=MUTED)
                    elif std.get("listed"):  # distinct part numbers = pick-and-place feeders
                        row.update(feeders=std["feeders"], feeders_chips=cells["feeders"],
                                   feeders_color=MUTED)  # fmt: skip
                        if std.get("placed"):  # against the always-loaded set
                            share = round(100 * std["on_loaded"] / std["placed"])
                            row["loaded"] = f"{share}% · +{std.get('extra', 0)}"
                if p.get("sync"):
                    text, color = sync_label(p["sync"])
                    row.update(sync=text, sync_color=color)
                if p.get("kicad_updates"):
                    text, color = updates_label(p["kicad_updates"])
                    row.update(updates=text, updates_color=color)
                if decision_cards(p):
                    row.update(decide=f"{len(decision_cards(p))} to decide", decide_color=WARN)
                if p.get("rohs"):
                    row.update(rohs=p["rohs"]["label"],
                               rohs_color=LAMP_COLOR[p["rohs"]["lamp"]])  # fmt: skip
                if p.get("erc", {}).get("ok"):
                    row["erc"] = p["erc"]["total"]
                if p.get("drc", {}).get("ok"):
                    row["drc"] = f"{p['drc']['total']} (+{p['drc']['parity_total']})"
        rows.append(row)
    return rows


def _col(name: str, label: str, align: str = "left", sortable: bool = True) -> dict:
    return {"name": name, "label": label, "field": name, "align": align, "sortable": sortable}


def _badge_slot(table: ui.table, column: str, color_field: str | None = None) -> None:
    color = color_field or f"{column}_color"
    table.add_slot(
        f"body-cell-{column}",
        f'<q-td :props="props"><q-badge :color="props.row.{color}" '
        f'class="q-pa-xs" style="white-space: normal">{{{{ props.value }}}}</q-badge></q-td>',
    )


def _parts_chips_slot(table: ui.table, column: str) -> None:
    """A Projects-table cell of counts of parts (PLAN-COMPONENTS C4): one chip per library,
    each opening the project's Parts tab at just those parts; a project without the record
    (an old KiCad format) keeps the plain badge."""
    table.add_slot(
        f"body-cell-{column}",
        f'<q-td :props="props"><template v-if="props.row.{column}_chips">'
        f'<q-chip v-for="c in props.row.{column}_chips" :key="c.text" dense clickable outline '
        ':color="c.color" class="q-ma-none q-mr-xs" '
        "@click.stop=\"$parent.$emit('pick', props.row.key, c.field, c.value)\">"
        "{{ c.text }}</q-chip></template>"
        f'<q-badge v-else :color="props.row.{column}_color" class="q-pa-xs">'
        "{{ props.value }}</q-badge></q-td>",
    )


def feeders_line(blocks: dict[str, tuple[str, dict]], selected: list[dict],
                 slots: int | None = None) -> str:  # fmt: skip
    """The words under the Projects table for the ticked boards: the feeders a run of them
    needs together, what they share, what each adds."""
    chosen = [blocks[r["key"]] for r in selected if r.get("key") in blocks]
    chosen = [(name, b) for name, b in chosen if b.get("listed") and not b.get("exempt")]
    if len(chosen) < 2:
        return "Tick two or more boards to see the feeders a run of them needs together."
    together = standards.feeders_together(chosen)
    adds = "; ".join(f"{name} adds {len(only)}" for name, only in together["only"].items())
    text = (f"{', '.join(n for n, _ in chosen)} together: {together['feeders']} feeders "
            f"({together['shared']} shared by all; {adds}); "
            f"{together['beyond_loaded']} to load beyond the always-loaded "
            "standard parts")  # fmt: skip
    slots = slots if slots is not None else config.load().feeder_slots
    if slots:
        merged = standards.merge(config.load().libraries)
        core = standards.budget(merged, slots)["core"]
        room = slots - core
        text += (f". The machine holds {slots}: {core} kept loaded, {room} free - "
                 + ("enough for the run" if together["beyond_loaded"] <= room else
                    f"{together['beyond_loaded'] - room} too few, so a feeder change part-way"))
    return text


def _feeders_slot(table: ui.table) -> None:
    """The Feeders cell: the count of distinct part numbers, then a chip per state (standard /
    non-standard / special / retired), each opening the Parts tab at those parts."""
    table.add_slot(
        "body-cell-feeders",
        '<q-td :props="props"><span class="q-mr-xs">{{ props.value }}</span>'
        '<template v-if="props.row.feeders_chips">'
        '<q-chip v-for="c in props.row.feeders_chips" :key="c.text" dense clickable outline '
        ':color="c.color" class="q-ma-none q-mr-xs" '
        "@click.stop=\"$parent.$emit('pick', props.row.key, c.field, c.value)\">"
        "{{ c.text }}</q-chip></template></q-td>",
    )


def _issue_count_slot(table: ui.table) -> None:
    table.add_slot(
        "body-cell-issues",
        '<q-td :props="props">'
        '<q-badge v-if="props.row.errors" color="negative" class="q-mr-xs">'
        "{{ props.row.errors }}<q-tooltip>errors: something will go wrong</q-tooltip></q-badge>"
        '<q-badge v-if="props.row.warnings" color="warning" class="q-mr-xs">'
        "{{ props.row.warnings }}<q-tooltip>warnings: worth fixing</q-tooltip></q-badge>"
        '<q-badge v-if="props.row.infos" color="info">{{ props.row.infos }}'
        "<q-tooltip>notes: for your information, nothing needs doing</q-tooltip></q-badge>"
        '<span v-if="!props.row.errors && !props.row.warnings && !props.row.infos">–</span>'
        "</q-td>",
    )


def colour_key() -> None:
    """What the colours and the little numbers mean - the same everywhere in the dashboard."""
    with ui.expansion("What the colours mean", icon="palette").classes("w-full text-grey-8"):
        rows = (
            (GOOD, "green", "as it should be: from a library, has its 3D model, committed and "
                            "up to date"),
            (WARN, "amber", "works, but worth tidying: a copy that lives only in the project, "
                            "uncommitted changes, a library KiCad has not been told about"),
            (BAD, "red", "missing or wrong: a part or file that cannot be found, no 3D model "
                         "where one is expected, behind the git remote"),
            (MUTED, "grey", "does not apply: no git remote, a mounting hole needs no 3D model …"),
        )  # fmt: skip
        for colour, name, meaning in rows:
            with ui.row().classes("items-center no-wrap"):
                ui.badge(name, color=colour).style("width: 4.5em; justify-content: center")
                ui.label(meaning).classes("text-caption")
        ui.label("The numbers in the Issues column count findings:").classes("text-caption q-mt-sm")
        with ui.row().classes("items-center no-wrap"):
            ui.badge("2", color=BAD)
            ui.label("errors - something will go wrong (e.g. Update PCB from Schematic would "
                     "delete footprints)").classes("text-caption")  # fmt: skip
        with ui.row().classes("items-center no-wrap"):
            ui.badge("5", color=WARN)
            ui.label("warnings - worth fixing").classes("text-caption")
        with ui.row().classes("items-center no-wrap"):
            ui.badge("3", color="info")
            ui.label("notes (blue) - for your information, nothing needs doing").classes(
                "text-caption"
            )
        ui.label("'Your call' - findings where only you can say which way is right; open the "
                 "project and look under Decisions.").classes("text-caption q-mt-sm")  # fmt: skip
        ui.label(
            "Symbols, Footprints, 3D models - every number counts parts. 'Shared 16 (2 "
            "differ)': 16 parts take it from the library 'Shared', and for 2 of them the "
            "board's copy is not the same as the library's. Click a number to see those parts."
        ).classes("text-caption q-mt-sm")
        for term, meaning in (
            ("KiCad", "one of KiCad's own libraries"),
            ("(this board's own)", "the board's own library table gives the name another meaning"),
            ("not linked", "the link leads nowhere: the board works from its own copy only"),
            ("not in X", "the library X has no part of that name"),
            ("same as library", "the board's copy is the library's (text position and rounding "
                                "aside)"),
            ("drawing / pin types / attributes differ", "the same part, other details - "
                                                        "worth knowing"),
            ("pins / pads differ", "what is connected differs - look at it"),
            ("KiCad's / embedded / file on this PC", "where a 3D model is: KiCad's own models, "
                                                     "inside the footprint, or a file here"),
        ):  # fmt: skip
            with ui.row().classes("items-start no-wrap q-ml-md"):
                ui.label(term).classes("text-caption text-weight-medium").style("width: 16em")
                ui.label(meaning).classes("text-caption")


def issues_table(issues: list[dict], on_pick=None) -> None:
    """``on_pick(target)``: called when a finding is clicked (a project's findings lead to the
    part they are about)."""
    if not issues:
        ui.label("No issues.").classes("text-positive q-pa-md")
        return
    rows = [
        {"id": n, "check": i["check"], "severity": i["severity"], "target": i["target"],
         "message": i["message"],
         "fix": ("left as it is (your decision)" if i.get("evidence", {}).get("accepted")
                 else "your call: see the Decisions tab" if i.get("evidence", {}).get("decision")
                 else ", ".join(built_fixers(i["fixers"])) or _BY_HAND.get(i["check"],
                                                                         "by hand, in KiCad")),
         "severity_color": SEVERITY_COLOR.get(i["severity"], MUTED)}
        for n, i in enumerate(issues)
    ]  # fmt: skip
    order = {"error": 0, "warning": 1, "info": 2}
    rows.sort(key=lambda r: (order.get(r["severity"], 3), r["check"], r["target"]))
    columns = [_col("severity", "Severity"), _col("check", "Check"), _col("target", "Affects"),
               _col("message", "Finding"), _col("fix", "Available fix")]  # fmt: skip
    search = (
        ui.input(placeholder="Filter issues…").props("dense clearable outlined").classes("w-96")
    )
    table = paged(
        ui.table(columns=columns, rows=rows, row_key="id", pagination=rows_shown())
    ).classes("w-full")
    table.props("dense flat wrap-cells").mark("issues")
    if on_pick is not None:
        table.classes("cursor-pointer")
        table.on("rowClick", lambda e: on_pick(e.args[1]["target"]))
        ui.label("Click a finding to go to the part it is about.").classes(
            "text-caption text-grey-7"
        )
    table.bind_filter_from(search, "value")
    _badge_slot(table, "severity")


# -- the page -----------------------------------------------------------------------


class Dashboard:
    def __init__(self, state: State):
        self.state = state
        self._env: kicadenv.KiCadEnv | None = None
        self.sub_tab: dict[str, str] = {}  # remembered inner tab per open project/library
        # a project's Parts tab opened from a number on the Projects table: what to show
        self.parts_filter: dict[str, tuple] = {}
        self.settings = ui_settings.SettingsDialog(self)

    @property
    def env(self) -> kicadenv.KiCadEnv:
        """Found on first use, so the page still renders on a machine without KiCad."""
        if self._env is None:
            self._env = kicadenv.discover()
        return self._env

    def env_reset(self) -> None:
        """KiCad's library list changed: read it again on next use."""
        self._env = None

    # .. actions ..

    async def rescan(self, rules: bool | None = None) -> None:
        state = self.state
        if state.busy:
            return
        if rules is not None:
            state.rules = rules
        state.busy = "Scanning with KiCad ERC/DRC…" if state.rules else "Scanning…"
        state.version += 1
        self.redraw()
        # the scan is everyone's: it runs on its own, not as this tab's task, so closing this
        # tab does not stop it half-way (2026-10-21: the data became None)
        task = background_tasks.create(scan_everything(state), name="full scan")
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            return  # this tab closed: the scan goes on, and the other tabs show it
        self.redraw()

    async def undo_last(self) -> None:
        """Ask, then put back what the last change replaced, and read everything again."""
        changes = undo.history()
        if not changes:
            ui.notify("There is nothing to undo.")
            return
        last = changes[0]
        with ui.dialog() as dialog, ui.card():
            ui.label("Undo the last change?").classes("text-h6")
            ui.label(f"{last.label}  ·  {last.when}")
            for entry in last.files:
                ui.label(f"• {entry['path']}").classes("text-caption")
            if len(changes) > 1:
                ui.label(f"({len(changes) - 1} earlier change(s) can be undone after this one.)"
                         ).classes("text-caption text-grey-7")  # fmt: skip
            with ui.row():
                ui.button("Undo it", on_click=lambda: dialog.submit(True)).props("no-caps")
                ui.button("Keep it", on_click=lambda: dialog.submit(False)).props("outline no-caps")
        if not await dialog:
            return
        _, problems = await uitask.io_bound(undo.undo_last)
        if problems:
            ui.notify("Not undone: " + "; ".join(problems), type="warning", multi_line=True)
            return
        self.state.plans.clear()
        self.state.plan_args.clear()
        self.state.fix_results.clear()
        ui.notify(f"Undone: {last.label}")
        await self.rescan()

    async def fetch_all(self) -> None:
        state = self.state
        if state.busy or not state.data:
            return
        roots = {b["git"]["root"] for b in state.data["libraries"] + state.data["projects"]
                 if b.get("git", {}).get("root") and b["git"].get("remote")}  # fmt: skip
        state.busy = f"Fetching {len(roots)} git repositories…"
        self.redraw()
        failed = []
        for root in sorted(roots):
            ok, message = await uitask.io_bound(gitops.fetch, Path(root))
            if not ok:
                failed.append(f"{Path(root).name}: {message}")
        state.busy = ""
        if failed:
            ui.notify("Fetch failed: " + "; ".join(failed), type="warning", multi_line=True)
        await self.rescan()

    async def run_rules(self, pro_path: str) -> None:
        state = self.state
        if state.busy:
            return
        state.busy = f"Running KiCad ERC/DRC on {Path(pro_path).stem}…"
        self.redraw()
        try:
            result = await uitask.io_bound(self.scan_one, Path(pro_path), True)
            projects = state.data["projects"]
            projects[[p["path"] for p in projects].index(pro_path)] = result
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative")
        finally:
            state.busy = ""
            self.redraw()

    def launch(self, action, *args) -> None:
        """Run a launcher; ``"env"`` in args is replaced by the KiCad environment."""
        try:
            action(*[self.env if a == "env" else a for a in args])
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative")

    def open_file(self, path: str) -> None:
        self.launch(launch.open_in_kicad, "env", Path(path))

    def reveal(self, path: str) -> None:
        self.launch(launch.reveal, Path(path))

    def open_parts(self, key: str, field: str, value) -> None:
        """A number on the Projects table: the project's Parts tab, showing just those parts."""
        self.parts_filter[key] = (field, tuple(value) if isinstance(value, list) else value)
        self.sub_tab[key] = "parts"
        self.open_tab(key)

    def open_tab(self, key: str) -> None:
        if key not in self.state.open_tabs:
            self.state.open_tabs.append(key)
        self.active = key
        self.redraw()

    def close_tab(self, key: str) -> None:
        if key in self.state.open_tabs:
            self.state.open_tabs.remove(key)
        self.active = "dashboard"
        self.redraw()

    # .. layout ..

    def redraw(self) -> None:
        """Draw the page again - unless its tab has gone (nothing to draw on)."""
        self._version_seen = self.state.version
        if not self.gone:
            self.body.refresh()

    @property
    def gone(self) -> bool:
        """The browser tab this page was drawn for has closed or reloaded: its timers may
        still be half-way through a scan, but there is nothing left to draw on."""
        client = getattr(self, "client", None)
        return client is not None and client.is_deleted

    def build(self) -> None:
        self.client = ui.context.client
        self.active = "dashboard"
        ui.colors(primary="#2f5d8a")
        with ui.header().classes("items-center q-py-xs"):
            ui.icon("developer_board", size="md")
            ui.label("KiCadSanity").classes("text-h6")
            ui.space()
            ui.button("Rescan", icon="refresh", on_click=lambda: self.rescan(False)).props(
                "flat color=white"
            ).tooltip(
                "Read every library and project again. Projects are also re-read by themselves "
                "when their files or git state change."
            )
            ui.button("Rescan + ERC/DRC", icon="rule", on_click=lambda: self.rescan(True)).props(
                "flat color=white"
            ).tooltip("The same, and run KiCad's own electrical and design-rule checks (slower)")
            ui.button("Git fetch", icon="cloud_sync", on_click=self.fetch_all).props(
                "flat color=white"
            ).tooltip("Ask the git remotes whether anything is newer there, then rescan")
            ui.button("Undo last change", icon="undo", on_click=self.undo_last).props(
                "flat color=white"
            ).tooltip(
                "Take back the last thing KiCadSanity wrote (it keeps a copy of every file "
                "before changing it). Press again for the change before that."
            )
            ui.button("Settings", icon="settings", on_click=self.settings.open).props(
                "flat color=white"
            ).tooltip(
                "Which library folders and project folders KiCadSanity looks at. Changes are "
                "saved at once and everything is scanned again."
            )
            self.setup_badge()
        # dialogs that must survive a redraw of the page are put here, outside ``body``
        self.overlay = ui.element("div")
        self._jobs_seen = -1
        self.body()
        if self.state.data is None and not self.state.busy:
            ui.timer(0.1, lambda: self.rescan(), once=True)
        ui.timer(WATCH_SECONDS, self.check_disk)
        ui.timer(1.0, self.tick)
        ui.timer(0.5, self.check_setup, once=True)

    async def check_setup(self) -> None:
        """The quick setup check (kcs doctor --quick) once the page is up: a badge in the
        header when something in the KiCad setup needs a look."""
        from . import doctor

        self.settings.report = await uitask.io_bound(doctor.check, False)
        self.setup_badge.refresh()

    @ui.refreshable_method
    def setup_badge(self) -> None:
        from . import doctor

        report = getattr(self.settings, "report", None)
        if report is None or report.worst not in (doctor.WARN, doctor.FAIL):
            return
        fails, warns = report.count(doctor.FAIL), report.count(doctor.WARN)
        text = f"Setup: {fails} to fix" if fails else f"Setup: {warns} to look at"
        ui.button(text, icon="health_and_safety", on_click=self.settings.open).props(
            f"flat dense no-caps color={'red-3' if fails else 'amber-3'}"
        ).mark("setup-badge").tooltip(
            "The KiCad setup check found something that can make results differ from another "
            "computer's. Settings > KiCad setup lists it, with what to do."
        )

    @ui.refreshable_method
    def jobs_card(self, scope: str) -> None:
        """The improvements in hand for one library / project: what stage each is at."""
        ui_jobs.JobViews(self).card(scope)

    async def tick(self) -> None:
        """Every second: show a job that moved on; scan again after one was made."""
        if self.state.version != getattr(self, "_version_seen", self.state.version):
            self.redraw()  # another tab's scan, or a re-read, changed what is shown
        jobs = self.state.jobs
        if jobs.version != self._jobs_seen:
            self._jobs_seen = jobs.version
            self.jobs_card.refresh()
        if jobs.rescan_wanted and not self.state.busy:
            jobs.rescan_wanted = False
            await self.rescan()

    @ui.refreshable_method
    def body(self) -> None:
        state = self.state
        if state.busy:
            with ui.row().classes("items-center q-pa-sm"):
                ui.spinner(size="sm")
                ui.label(state.busy)
        if state.error:
            ui.label(state.error).classes("text-negative q-pa-sm")
        if state.code_changed:
            with ui.row().classes("items-center q-pa-sm bg-blue-1 w-full"):
                ui.icon("system_update", color="primary")
                ui.label(
                    "KiCadSanity has been updated since this window was started, so some of "
                    "what is new is not shown. Restart it: Ctrl-C in the window 'kcs ui' runs "
                    "in, then kcs ui again."
                )
        if state.stale_libs and not state.busy:
            with ui.row().classes("items-center q-pa-sm bg-orange-1 w-full"):
                ui.icon("update", color=WARN)
                ui.label(
                    f"Changed on disk since the last scan: {', '.join(state.stale_libs)} - what "
                    "is shown for it (and for projects that use it) may be out of date."
                )
                ui.button("Rescan now", icon="refresh", on_click=lambda: self.rescan()).props(
                    "flat dense no-caps"
                )
        if state.data is None:
            if not state.busy:
                ui.label("No scan yet.").classes("q-pa-md")
            return
        data = state.data
        blocks = {"lib:" + b["path"]: b for b in data["libraries"]}
        blocks |= {"pro:" + b["path"]: b for b in data["projects"]}
        state.open_tabs[:] = [k for k in state.open_tabs if k in blocks]
        if self.active != "dashboard" and self.active not in blocks:
            self.active = "dashboard"

        with ui.tabs().props("dense align=left").classes("w-full") as tabs:
            ui.tab("dashboard", label="Dashboard", icon="dashboard")
            for key in state.open_tabs:
                block = blocks[key]
                is_lib = key.startswith("lib:")
                ui.tab(key, label=block["library"] if is_lib else block["project"],
                       icon="folder_special" if is_lib else "memory")  # fmt: skip
        tabs.on_value_change(lambda e: setattr(self, "active", e.value))
        with ui.tab_panels(tabs, value=self.active).classes("w-full"):
            with ui.tab_panel("dashboard"):
                self.dashboard_panel(data)
            for key in state.open_tabs:
                with ui.tab_panel(key):
                    if key.startswith("lib:"):
                        self.library_panel(key, blocks[key])
                    else:
                        self.project_panel(key, blocks[key])

    def dashboard_panel(self, data: dict) -> None:
        cfg = config.load()
        ui.label(
            f"KiCad {data['kicad']['version']} · everything scanned at {self.state.scanned_at}"
            f"{' · with ERC/DRC' if self.state.rules else ''}"
            f"{' · ' + self.state.refreshed if self.state.refreshed else ''}"
            f" · watching for changes on disk · config: {cfg.path}"
        ).classes("text-caption text-grey-7")

        colour_key()
        ui.label("Libraries").classes("text-subtitle1 q-mt-sm")
        columns = [_col("name", "Library"), _col("present", "Present"), _col("git", "Git"),
                   _col("registered", "Registered in KiCad"), _col("nicknames", "Nicknames"),
                   _col("symbols", "Symbols", "right"),
                   _col("footprints", "Footprints", "right"),
                   _col("sym_pct", "Symbols with footprint"), _col("fp_pct", "Footprints with 3D"),
                   _col("issues", "Issues", sortable=False)]  # fmt: skip
        table = ui.table(columns=columns, rows=library_rows(data), row_key="key").classes("w-full")
        table.props("dense flat").classes("cursor-pointer")
        for column in ("present", "git", "registered", "sym_pct", "fp_pct"):
            _badge_slot(table, column)
        _issue_count_slot(table)
        table.on("rowClick", lambda e: self.open_tab(e.args[1]["key"]))
        if not data["libraries"]:
            with ui.row().classes("items-center"):
                ui.label("No library folders yet.").classes("text-grey-7")
                ui.button("Add one in Settings", icon="settings", on_click=self.settings.open
                          ).props("flat dense no-caps")  # fmt: skip

        if data["cross_library_issues"]:
            with ui.expansion(
                f"Across libraries: {len(data['cross_library_issues'])} findings "
                "(duplicates, matches to KiCad's own parts, KiCad's library list)",
                icon="warning",
            ).classes("w-full"):
                across = data["cross_library_issues"]
                resolvable = [i for i in across if i["check"] in ui_libops.RESOLVABLE]
                if resolvable:
                    ui.label(
                        "Click a duplicate or library-list finding to resolve it: choose which "
                        "copy to keep (or a new name), see exactly what would change and which "
                        "boards are pointed at it, then make it. Only boards this dashboard "
                        "knows are relinked."
                    ).classes("text-caption text-grey-8")
                by_target = {i["target"]: i for i in across}

                def pick(target: str) -> None:
                    issue = by_target.get(target)
                    if issue and issue["check"] in ui_libops.RESOLVABLE:
                        ui_libops.Resolver(self).open(issue)

                issues_table(across, on_pick=pick)

        ui.label("Projects").classes("text-subtitle1 q-mt-md")
        columns = [_col("name", "Project"), _col("status", "Status"), _col("git", "Git"),
                   _col("parts", "Parts", "right"), _col("symbols", "Symbols"),
                   _col("footprints", "Footprints"), _col("models", "3D models"),
                   _col("erc", "ERC", "right"), _col("drc", "DRC (+parity)", "right"),
                   _col("issues", "Issues", sortable=False),
                   _col("decide", "Your call"), _col("rohs", "RoHS"),
                   _col("feeders", "Feeders", "right"),
                   _col("loaded", "On loaded feeders", "right"), _col("sync", "Sync"),
                   _col("updates", "KiCad updates")]  # fmt: skip
        listed = any((p.get("standards") or {}).get("listed") for p in data["projects"])
        table = paged(
            ui.table(
                columns=columns,
                rows=project_rows(data),
                row_key="key",
                pagination=rows_shown(),
                selection="multiple" if listed else None,
            )
        ).classes("w-full cursor-pointer")
        table.props("dense flat").mark("projects")
        for column in ("status", "git", "decide", "rohs", "sync", "updates"):
            _badge_slot(table, column)
        for column in ("symbols", "footprints", "models"):
            _parts_chips_slot(table, column)
        _feeders_slot(table)
        _issue_count_slot(table)
        table.on("rowClick", lambda e: self.open_tab(e.args[1]["key"]))
        table.on("pick", lambda e: self.open_parts(*e.args))
        if listed:
            self._feeders_together(table, data)
            ui_standards.section(data)
        if not data["projects"]:
            with ui.row().classes("items-center"):
                ui.label("No projects found yet.").classes("text-grey-7")
                ui.button("Add a project folder in Settings", icon="settings",
                          on_click=self.settings.open).props("flat dense no-caps")  # fmt: skip

    def _feeders_together(self, table: ui.table, data: dict) -> None:
        """Tick boards on the Projects table: the feeder slots a run of all of them needs
        (PLAN-STANDARDS S5) - the union of their part numbers, and what each adds."""
        blocks = {"pro:" + p["path"]: (p["project"], p.get("standards") or {})
                  for p in data["projects"]}  # fmt: skip
        line = ui.label(feeders_line(blocks, [])).classes("text-caption text-grey-7")
        line.mark("feeders-together")
        table.on("selection", lambda _e: line.set_text(feeders_line(blocks, table.selected)))

    def _panel_header(self, key: str, title: str, path: str, git: dict | None) -> None:
        with ui.row().classes("items-center w-full"):
            ui.label(title).classes("text-h6")
            if git:
                ui.badge(git_label(git), color=LAMP_COLOR[git["lamp"]])
                if git.get("remote"):
                    ui.label(git["remote"]).classes("text-caption text-grey-7")
            ui.space()
            ui.button(icon="close", on_click=lambda: self.close_tab(key)).props("flat round dense")
        ui.label(path).classes("text-caption text-grey-7")

    def updates_card(self, p: dict) -> None:
        """What KiCad's Update Symbols from Library and Update PCB from Schematic would change:
        KiCad lists every symbol it touches and marks the files modified either way, so this
        says it plainly (2026-10-19)."""
        block = p.get("kicad_updates")
        if not block:
            return
        text, color = updates_label(block)
        with ui.row().classes("items-center q-mt-sm").mark("kicad-updates"):
            ui.label("KiCad's Update Symbols from Library / Update PCB from Schematic:")
            ui.badge(text, color=color)
        symbols, board = block.get("symbols") or [], block.get("board") or []
        if not symbols and not board:
            ui.label("Running them changes nothing; KiCad still marks the files modified - "
                     "saving writes the same content back.").classes("text-caption text-grey-7")
            return
        with ui.expansion("What they would change", icon="sync_problem").classes("w-full"):
            for title, rows in (
                ("Update Symbols from Library", symbols),
                ("Update PCB from Schematic", [c for c in board if not c.get("notes")]),
                ("Update PCB from Schematic - KiCad's notes on footprints only (nothing that "
                 "is made changes)", [c for c in board if c.get("notes")]),
            ):  # fmt: skip
                if not rows:
                    continue
                ui.label(title).classes("text-subtitle2 q-mt-sm")
                for c in rows[:60]:
                    ui.label(f"{c['ref']}: {c['what']}").classes("text-caption")
                if len(rows) > 60:
                    ui.label(f"... and {len(rows) - 60} more").classes("text-caption text-grey-7")

    def project_panel(self, key: str, p: dict) -> None:
        self._panel_header(key, p["project"], p["path"], p.get("git"))
        if "error" in p:
            ui.label(p["error"]).classes("text-negative")
            return
        self.jobs_card(p["path"])
        with ui.row().classes("q-gutter-sm q-my-sm"):
            ui.button("Open in KiCad", icon="launch", on_click=lambda: self.open_file(p["path"]))
            if p["schematic"]:
                button = ui.button("Schematic", icon="schema")
                button.props("outline").on_click(lambda: self.open_file(p["schematic"]))
            if p["board"]:
                button = ui.button("Board", icon="developer_board")
                button.props("outline").on_click(lambda: self.open_file(p["board"]))
            button = ui.button("Folder", icon="folder_open")
            button.props("outline").on_click(lambda: self.reveal(p["dir"]))
            button = ui.button("Rename / move…", icon="drive_file_rename_outline")
            button.props("outline").mark("rename").on_click(
                lambda: ui_rename.RenameDialog(self).open(p)
            )
        if p["needs_upgrade"]:
            with ui.card().classes("bg-orange-1 w-full"):
                ui.label(
                    "This project is in a pre-KiCad-10 file format, so it is not analysed yet."
                ).classes(  # noqa: E501
                    "text-subtitle2"
                )
                what, why = upgrade.IMPROVEMENT
                ui.label(why).classes("text-caption text-grey-8")
                ui.label("Or open it in KiCad and save it - the result is the same.").classes(
                    "text-caption text-grey-7"
                )
                ui.button(what, icon="upgrade", on_click=lambda: self.upgrade_project(p)).props(
                    "no-caps"
                ).mark("upgrade")
            return
        with ui.row().classes("q-gutter-sm"):
            ui.badge(f"{p['part_count']} parts", color="primary")
            for group, label in (("symbols", "symbols"), ("footprints", "footprints"),
                                 ("models", "3D")):  # fmt: skip
                counts = p["sources"].get(group, {})
                ui.badge(f"{label}: {sources_text(counts)}", color=sources_color(counts))

        self.updates_card(p)
        undecided = decision_cards(p)
        if undecided:
            with ui.row().classes("items-center q-mt-sm q-pa-sm bg-orange-1 rounded-borders"):
                ui.icon("rule_folder", color=WARN)
                ui.label(
                    f"{len(undecided)} finding(s) need you: a standard footprint could not be "
                    "used, or the same part sits on different footprints."
                )
                ui.button("Decide", on_click=lambda: self.show_sub_tab(key, "decisions")).props(
                    "flat dense"
                )

        with ui.tabs().props("dense align=left") as sub:
            ui.tab("parts", label=f"Parts ({len(p.get('components') or p.get('parts', []))})")
            ui.tab("issues", label=f"Issues ({len(p['issues'])})")
            ui.tab("decisions", label=f"Decisions ({len(undecided)})", icon="rule_folder")
            ui.tab("fixes", label="Improvements", icon="build")
            ui.tab("rules", label="KiCad ERC / DRC")
            ui.tab("rohs", label="RoHS", icon="verified")
        start = self.sub_tab.get(key, "parts")
        sub.on_value_change(lambda e: self.sub_tab.__setitem__(key, e.value))
        with ui.tab_panels(sub, value=start).classes("w-full"):
            with ui.tab_panel("decisions"):
                self.decisions_panel(key, p)
            with ui.tab_panel("fixes"):
                self.fixes_panel(p)
            with ui.tab_panel("parts"):
                if p.get("components"):  # one record per component (PLAN-COMPONENTS)
                    ui_components.PartsTab(self).panel(key, p)
                else:
                    self.old_parts_table(key, p)
            with ui.tab_panel("issues"):

                def pick(target: str) -> None:
                    refs = [t.strip() for t in target.split(",")]
                    row = next((r for r in p.get("parts", []) if r["ref"] in refs), None)
                    record = next((c for c in p.get("components", []) if c.get("ref") in refs),
                                  None)  # fmt: skip
                    if row is not None or record is not None:
                        ui_components.PartsTab(self).open(key, p, (row or record)["ref"])
                    else:
                        ui.notify("This finding is about the project as a whole, not one part.")

                issues_table(p["issues"], on_pick=pick)
            with ui.tab_panel("rohs"):
                ui_rohs.RohsTab(self).panel(p)
            with ui.tab_panel("rules"):
                self.rules_panel(p)

    def old_parts_table(self, key: str, p: dict) -> None:
        """The Parts table of before the component record (a project that is not read in
        detail, e.g. one in an old KiCad format)."""
        columns = [_col("ref", "Ref"), _col("value", "Value"), _col("symbol", "Symbol"),
                   _col("symbol_source", "Symbol source"), _col("footprint", "Footprint"),
                   _col("footprint_source", "Footprint source"), _col("model", "3D model"),
                   _col("mpn", "MPN"), _col("lcsc", "LCSC"),
                   _col("issues", "Issues", "right")]  # fmt: skip
        rows = [
            r | {"symbol_source_color": KIND_COLOR.get(r["symbol_kind"], MUTED),
                 "footprint_source_color": KIND_COLOR.get(r["footprint_kind"], MUTED),
                 "model_color": KIND_COLOR.get(r["model_kind"], MUTED),
                 # a mounting hole, test point, logo ...: nothing to show in 3D
                 "model": "not needed" if r["model_kind"] == "exempt" else r["model"]}
            for r in p.get("parts", [])
        ]  # fmt: skip
        search = ui.input(placeholder="Filter parts…").props("dense clearable outlined")
        table = paged(ui.table(columns=columns, rows=rows, row_key="ref", pagination=rows_shown()))
        table.classes("w-full cursor-pointer").props("dense flat").mark("parts")
        table.bind_filter_from(search, "value")
        for column in ("symbol_source", "footprint_source", "model"):
            _badge_slot(table, column)
        table.on("rowClick", lambda e: self.part_dialog(key, p, e.args[1]))
        ui.label(
            "Click a part to see what is wrong with it and go to where it gets fixed."
        ).classes("text-caption text-grey-7")

    def rules_panel(self, p: dict) -> None:
        """KiCad's own ERC / DRC: run them, and their counts."""
        ui.button("Run ERC / DRC now", icon="rule",
                  on_click=lambda: self.run_rules(p["path"])).props("outline")  # fmt: skip
        for tool in ("erc", "drc"):
            report = p.get(tool)
            if not report:
                continue
            if not report["ok"]:
                ui.label(f"{tool.upper()} failed: {report['error']}").classes("text-negative")
                continue
            extra = (
                f", {report['parity_total']} schematic-parity issues, "
                f"{report['unconnected']} unconnected"
                if tool == "drc"
                else ""
            )
            ui.label(f"{tool.upper()}: {report['total']} violations{extra}").classes(
                "text-subtitle2 q-mt-sm"
            )
            by_type = dict(report["by_type"])
            for name, n in report.get("parity_by_type", {}).items():
                by_type[f"parity: {name}"] = n
            ui.table(
                columns=[_col("type", "Type"), _col("count", "Count", "right")],
                rows=[{"type": t, "count": n} for t, n in by_type.items()],
                row_key="type",
            ).props("dense flat").classes("w-96")

    # .. from a part to where it gets fixed ..

    def library_holding(self, fpid: str) -> dict | None:
        """The configured library that holds footprint ``Nick:Name`` (None: KiCad's own, or a
        library that is not on the dashboard)."""
        nick, _, name = fpid.partition(":")
        for lib in self.state.data.get("libraries", []):
            for row in lib.get("footprints", []):
                if row.get("name") == name and row.get("library") == nick:
                    return lib
        return None

    def go_add_model(self, lib: dict, fpid: str, origin: str = "") -> None:
        """Open the library at '3D model for <footprint>': the part it is for, the sources,
        and the footprint list filtered to it (2026-10-19)."""
        job = ui_parts.ModelAdder(self).job(lib["path"])
        job.footprint, job.look, job.plan, job.done, job.error = (
            fpid.split(":")[-1],
            None,
            None,
            "",
            "",
        )
        job.fpid, job.origin, job.found, job.since = fpid, origin, "", 0.0
        job.step_file, job.pictures = None, []
        self.state.filters["footprints:" + lib["path"]] = fpid.split(":")[-1]
        key = "lib:" + lib["path"]
        self.sub_tab[key] = "footprints"
        self.state.folds["model:" + lib["path"]] = True
        self.open_tab(key)

    async def update_from_library(self, key: str, p: dict, ref: str, fpid: str) -> None:
        """One part's footprint, fresh from its library - written now (see ``change_now``)."""
        blockers = await self.change_now(
            key, p["path"], {ref: fpid},
            f"{ref}: fresh copy of {fpid.split(':')[-1]} from its library",
        )  # fmt: skip
        if blockers:
            self.state.fix_results[p["path"]] = {
                "refused": [
                    b + " - close the board in KiCad's PCB editor (the rest of KiCad can stay "
                    "open), then try again"
                    for b in blockers
                ]
            }
        self.sub_tab[key] = "fixes"  # the result, or the reason, is shown there
        self.redraw()

    def override_buttons(self, key: str, p: dict, row: dict, mine: list[dict]) -> None:
        """A project's own version of this part's symbol / footprint: take one, or, for an
        override this project holds, fold it back or drop it."""
        pro = p["path"]
        dialog = ui_overrides.OverrideDialog(self)
        held = [i for i in mine if i["check"] == "P-OVR-01"]
        with ui.row().classes("q-gutter-sm items-center"):
            for issue in held:
                lid = issue["evidence"].get("local_id", "")
                ui.button(f"Make {lid} the base version", icon="upload",
                          on_click=lambda lid=lid: dialog.open(pro, "F-FOLD-BACK", "", lid)
                          ).props("outline dense no-caps")  # fmt: skip
                ui.button(f"Drop the override of {lid}", icon="undo",
                          on_click=lambda lid=lid: dialog.open(pro, "F-DROP-OVERRIDE", "", lid)
                          ).props("outline dense no-caps")  # fmt: skip
            for kind, lib_id, source in (
                ("symbol", row.get("symbol", ""), row.get("symbol_kind", "")),
                ("footprint", row.get("footprint", ""), row.get("footprint_kind", "")),
            ):
                if source == "library" and ":" in lib_id and not lib_id.startswith("Local:"):
                    nick = lib_id.split(":", 1)[0]
                    ui.button(f"Change the {kind} for this board only…", icon="call_split",
                              on_click=lambda k=kind, lid=lib_id: dialog.open(pro, "F-OVERRIDE", k, lid)  # noqa: E501
                              ).props("flat dense no-caps").tooltip(
                        f"Only if this board needs the {kind} to differ from the library's. A "
                        f"copy of it goes into a library inside this project, for you to edit "
                        f"in KiCad; '{nick}' and every other board stay as they are. Shown "
                        "first, undoable - and later you can make your version the library's, "
                        "or go back to the library's.")  # fmt: skip

    def part_dialog(self, key: str, p: dict, row: dict, record: dict | None = None) -> None:
        """The part's record (``record``: PLAN-COMPONENTS), what is wrong with it, and the way
        to where each thing gets fixed."""
        ref = row["ref"]
        mine = [i for i in p["issues"] if ref in [t.strip() for t in i["target"].split(",")]]
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 820px"):
            ui.label(f"{ref}  ·  {row.get('value', '')}").classes("text-h6")
            if record is not None:
                ui_components.record_view(record)
                ui.separator()
            else:
                what = (f"symbol {row.get('symbol') or '–'}  ·  "
                        f"footprint {row.get('footprint') or '–'}")  # fmt: skip
                ui.label(what).classes("text-caption text-grey-7")
            if mine:
                ui.label(f"Findings ({len(mine)})").classes("text-subtitle2")
            elif row.get("model_kind") not in ("none", "missing"):
                ui.label("No findings for this part.").classes("text-positive")
            for issue in mine:
                with ui.row().classes("items-start no-wrap"):
                    ui.badge(issue["severity"], color=SEVERITY_COLOR.get(issue["severity"], MUTED))
                    with ui.column().classes("q-gutter-none"):
                        ui.label(issue["message"]).classes("text-caption")
                        ui.label(way_to_fix(issue)).classes("text-caption text-grey-7")

            def go(action) -> None:
                dialog.close()
                action()

            ui.separator()
            fpid = row.get("footprint", "")
            lacking = row.get("model_kind") in ("none", "missing")
            lib = self.library_holding(fpid) if fpid else None
            if lib is None and fpid and row.get("model_kind") in ("none", "missing"):
                # a footprint in the board's own library: no shared library to add a model to
                ui.label(
                    f"{fpid} comes from this board's own library, not a shared one, so a 3D "
                    "model cannot be added to it here. 'kcs sync adopt' moves the board's own "
                    "parts into the shared library (docs/GUIDELINES.md); then the model can be "
                    "added there."
                ).classes("text-caption")
            if lib is not None and row.get("model_kind") != "exempt":
                # the way in is always there: to add a model, or to put a better one in its place
                ui.label(
                    ("It has no 3D model. " if lacking else f"3D model: {row.get('model')}. ")
                    + f"The model belongs to the footprint, in the library '{lib['library']}' - "
                    "every board that uses the footprint gets it from there."
                ).classes("text-caption")
                fields = (record or {}).get("fields") or {}
                part = fields.get("mpn") or ""
                if fields.get("lcsc"):
                    part = f"{part} (LCSC {fields['lcsc']})" if part else f"LCSC {fields['lcsc']}"
                what = part or fpid.split(":")[-1]
                ui.button(
                    (f"Find a 3D model for {what}…" if lacking
                     else f"Replace the 3D model of {fpid.split(':')[-1]}…"),
                    icon="view_in_ar",
                    on_click=lambda: go(lambda: self.go_add_model(
                        lib, fpid, f"{p['project']} {ref}")),
                ).props("no-caps" if lacking else "outline no-caps")
                name = fpid.split(":")[-1]
                in_library = next(
                    (f for f in lib.get("footprints", [])
                     if f["name"] == name and f.get("library") == fpid.split(":")[0]), {},
                )  # fmt: skip
                behind = lacking and in_library.get("model_state") not in ("none", "", None)
                ui.label(
                    "The library's footprint HAS a 3D model - this board still holds an older "
                    "copy of the footprint, from before the model was added."
                    if behind
                    else "A board keeps its own copy of each footprint. If the library's version "
                    "has changed since, the board can take a fresh copy."
                ).classes("text-caption" + (" text-weight-medium" if behind else ""))

                async def update_now() -> None:
                    dialog.close()
                    await self.update_from_library(key, p, ref, fpid)

                ui.button(
                    f"Update {ref} from the library now", icon="sync", on_click=update_now
                ).props("no-caps" if behind else "flat no-caps").tooltip(
                    "Writes the board (position, nets and fields are kept; KiCad's DRC checks "
                    "it on a copy first). 'Undo last change' takes it back."
                )
            elif lacking and fpid:
                if row.get("footprint_kind") == "stock":
                    ui.label("This is one of KiCad's own footprints, which has no 3D model - "
                             "nothing to do here.").classes("text-caption")  # fmt: skip
                else:
                    ui.label(
                        "The footprint is not in a library on this dashboard yet. Move the "
                        "project's own parts into a library first (Improvements tab), "
                        "then add the model there."
                    ).classes("text-caption")
            self.override_buttons(key, p, row, mine)
            with ui.row().classes("q-gutter-sm"):
                if any(i["evidence"].get("decision") and not i["evidence"].get("accepted")
                       for i in mine):  # fmt: skip
                    ui.button("Go to Decisions", icon="rule_folder",
                              on_click=lambda: go(lambda: self.show_sub_tab(key, "decisions"))
                              ).props("outline no-caps")  # fmt: skip
                if any(built_fixers(i["fixers"]) for i in mine):
                    ui.button("Go to Improvements", icon="build",
                              on_click=lambda: go(lambda: self.show_sub_tab(key, "fixes"))
                              ).props("outline no-caps")  # fmt: skip
                if p.get("board"):
                    ui.button("Open board in KiCad", icon="developer_board",
                              on_click=lambda: go(lambda: self.open_file(p["board"]))
                              ).props("flat no-caps")  # fmt: skip
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()

    # .. decisions ..

    def upgrade_project(self, p: dict) -> None:
        """KiCad's own converter on a copy first, then the usual Can be made -> Make it."""
        pro = Path(p["path"])
        what, why = upgrade.IMPROVEMENT

        def evaluate(_cat) -> ui_manifest.Evaluation:
            plan = upgrade.plan_upgrade(pro, self.env)
            return ui_manifest.Evaluation(plan, [], "Make it")

        def make(plan: fixes.FixPlan) -> list:
            written = fixes.apply(plan, False, f"upgrade {pro.stem} to the current KiCad format")
            self.state.stamps.pop(p["path"], None)  # re-read on the rescan that follows
            return written

        ui_manifest.ManifestPanel(self).improvement(
            f"{what}: {p['project']}", why, evaluate, make, catalogue=False,
            scope=p["path"], key=f"{p['path']}|upgrade",
        )  # fmt: skip

    def show_sub_tab(self, key: str, name: str) -> None:
        self.sub_tab[key] = name
        self.redraw()

    def scan_one(self, pro: Path, rules: bool) -> dict:
        """One project, with the catalogue of the last full scan (for where else its parts
        are): quick, and as fresh as that scan - a changed library is announced anyway."""
        from . import scancache

        index = self.state.parts_index
        return scancache.scan(pro, self.env, rules, True, index.get("catalogue"),
                              index.get("stock"))  # fmt: skip

    async def rescan_project(self, pro_path: str, keep_rules: bool = True) -> None:
        """Re-read one project (quick: no ERC/DRC) and redraw. ``keep_rules=False`` when its
        files changed: the ERC/DRC results shown were for the old files."""
        before = self.state.stamps.get(pro_path)
        try:
            projects = self.state.data["projects"]
            old = next(p for p in projects if p["path"] == pro_path)
            self.state.stamps[pro_path] = disk_stamp(old)  # first: other tabs must not repeat this
            try:
                new = await uitask.io_bound(self.scan_one, Path(pro_path), False)
            except asyncio.CancelledError:  # this tab closed: another one reads it again
                if before is not None:
                    self.state.stamps[pro_path] = before
                raise
            kept = {k: old[k] for k in ("erc", "drc") if k in old} if keep_rules else {}
            # looked up again: another tab's full scan may have replaced the list meanwhile
            projects = self.state.data["projects"] if self.state.data else []
            index = next((i for i, p in enumerate(projects) if p["path"] == pro_path), None)
            if index is not None:
                projects[index] = new | kept
                self.state.version += 1
        except Exception as e:  # say where, in the console: the tab may be gone by now
            import traceback

            traceback.print_exc()
            if not self.gone:
                ui.notify(f"Re-reading {Path(pro_path).stem}: {type(e).__name__}: {e} (the full "
                          "report is in the window kcs ui runs in)", type="negative",
                          multi_line=True)  # fmt: skip
        self.redraw()

    async def check_disk(self) -> None:
        """Runs every few seconds: has anything changed on disk since it was scanned?
        A changed project is re-read at once (it is quick); a changed library is only
        announced, because re-reading a big library takes a while."""
        state = self.state
        if not state.code_changed and code_now() != CODE_STARTED:
            state.code_changed = True
            state.version += 1  # every tab says so
        if state.busy or not state.data or self.gone:
            return
        for p in list(state.data["projects"]):
            if self.gone:  # closed while an earlier project was re-read
                return
            if "error" in p or "dir" not in p:
                continue
            if p["path"] not in state.stamps:  # nothing to compare with yet: start from now
                state.stamps[p["path"]] = disk_stamp(p)
                continue
            if disk_stamp(p) == state.stamps[p["path"]]:
                continue
            if state.plans.pop(p["path"], None) is not None:  # worked out for the OLD files
                state.plan_args.pop(p["path"], None)
                ui.notify(f"{p['project']} changed on disk: its preview was discarded.")
            state.refreshed = f"{p['project']} re-read at {datetime.now():%H:%M:%S} (it changed)"
            await self.rescan_project(p["path"], keep_rules=False)
        for b in state.data["libraries"]:
            state.stamps.setdefault(b["path"], disk_stamp(b))
        stale = [b["library"] for b in state.data["libraries"]
                 if disk_stamp(b) != state.stamps[b["path"]]]  # fmt: skip
        if stale != state.stale_libs:
            state.stale_libs[:] = stale
            self.redraw()

    async def settle(self, pro_path: str, keys: list[str], accept: bool) -> None:
        """Remember (or forget) that findings are to be left as they are."""
        for decision in keys:
            if accept:
                sanity_state.accept_decision(Path(pro_path), decision, f"{datetime.now():%Y-%m-%d}")
            else:
                sanity_state.reopen_decision(Path(pro_path), decision)
        await self.rescan_project(pro_path)

    def decisions_panel(self, key: str, p: dict) -> None:
        pro = p["path"]
        cards = decision_cards(p)
        accepted = decisions(p, accepted=True)
        if not cards:
            ui.label("Nothing needs a decision.").classes("text-positive q-pa-sm")
        else:
            ui.label(
                "The aim is the same standard KiCad footprint for the same kind of part, on "
                "every board. Where that is not possible yet, this is why, and what to do."
            ).classes("text-caption text-grey-8")
        for card in cards:
            if card["blocked"]:
                self.blocked_card(key, p, card["blocked"], card["group"])
            elif card.get("library"):
                self.library_card(key, p, card["library"])
            else:
                self.group_card(key, p, card["group"])

        unfit = [i for i in p["issues"] if i.get("evidence", {}).get("blocked") == "geometry"]
        if unfit:
            with ui.expansion(
                f"No standard footprint fits ({len(unfit)}) - nothing to do", icon="info"
            ).classes("w-full"):
                for issue in unfit:
                    ui.label(f"{issue['target']}: {issue['message']}").classes("text-caption")
        if accepted:
            with ui.expansion(f"Left as they are ({len(accepted)})", icon="check").classes(
                "w-full"
            ):
                for issue in accepted:
                    with ui.row().classes("items-center"):
                        ui.label(f"{issue['target']}: {issue['message']}").classes("text-caption")
                        ui.button(
                            "Ask me again",
                            on_click=lambda d=issue["evidence"]["decision"]: self.settle(
                                pro, [d], False
                            ),
                        ).props("flat dense no-caps")

    def blocked_card(self, key: str, p: dict, issue: dict, group: dict | None) -> None:
        """A part that should be on the standard footprint and cannot be yet: why, what to
        change on the board, and a retry."""
        pro, ref, ev = p["path"], issue["target"], issue["evidence"]
        with ui.card().classes("w-full q-mb-sm"):
            with ui.row().classes("items-center"):
                ui.icon("block", color=WARN, size="sm")
                ui.label(f"{ref}: the standard footprint cannot be used yet").classes(
                    "text-subtitle1"
                )
            with ui.row().classes("items-center"):
                ui.label("standard:").classes("text-caption text-grey-7")
                ui.label(ev["wanted"])
                ui.label("now:").classes("text-caption text-grey-7 q-ml-md")
                ui.label(ev["current"])
            if ev.get("out_of_date"):
                ui.label(
                    "The board's layout has changed since this was checked, so what follows may "
                    "no longer be true - press 'Check again' below."
                ).classes("text-weight-medium")
            ui.label(
                "When it was tried on a copy of the board, KiCad's design-rule check reported a "
                "new error:"
            ).classes("q-mt-sm")
            for line in ev["reason"].split("; "):
                ui.label(f"• {line}").classes("text-grey-8" if ev.get("out_of_date")
                                              else "text-negative")  # fmt: skip
            if ev.get("wanted_pads") and ev.get("current_pads"):
                ui.label(
                    f"Its pads are {ev['wanted_pads']}; the ones the board was routed around are "
                    f"{ev['current_pads']}."
                ).classes("text-caption")
            if group:
                same = sorted(
                    r for f, rs in group["evidence"]["footprints"].items()
                    if f == ev["wanted"] for r in rs
                )  # fmt: skip
                if same:
                    ui.label(
                        f"{', '.join(same)} is the same part ({group['evidence']['part']}) and "
                        f"already uses it - so they differ until this is solved."
                    ).classes("text-caption")
            ui.separator()
            ui.label("To make it possible:").classes("text-subtitle2")
            with ui.row().classes("items-center"):
                ui.label(f"1. Make room around {ref}: move or re-route what KiCad names above.")
                if p.get("board"):
                    ui.button(
                        "Open board in KiCad", icon="developer_board",
                        on_click=lambda: self.open_file(p["board"]),
                    ).props("outline dense no-caps")  # fmt: skip
            ui.label("2. Save the board. (No need to commit, or to close KiCad, to check.)")
            with ui.row().classes("items-center"):
                ui.label("3.")
                ui.button(
                    "Check again", icon="refresh",
                    on_click=lambda: self.plan_decision(
                        key, pro, {ref: ev["wanted"]}, f"{ref} -> {ev['wanted']}"
                    ),
                ).props("no-caps")  # fmt: skip
                ui.label(
                    "KiCad's design-rule check runs on a copy of the board as it is now; you see "
                    "the result before anything is written."
                ).classes("text-caption text-grey-7")
            keys = [ev["decision"]] + ([group["evidence"]["decision"]] if group else [])
            with ui.expansion("Other options").classes("w-full text-grey-8"):
                with ui.row().classes("q-gutter-sm items-center"):
                    if group:
                        others = sorted(
                            r for f, rs in group["evidence"]["footprints"].items()
                            if f != ev["current"] for r in rs
                        )  # fmt: skip
                        ui.button(
                            f"Use {ev['current'].split(':', 1)[-1]} for {', '.join(others)} too",
                            icon="swap_horiz",
                            on_click=lambda o=others: self.plan_decision(
                                key, pro, {r: ev["current"] for r in o},
                                f"{', '.join(o)} -> {ev['current']}",
                            ),
                        ).props("outline no-caps").tooltip(
                            "Consistent on this board, but not the standard footprint"
                        )  # fmt: skip
                    ui.button(
                        "Leave as it is", icon="check",
                        on_click=lambda: self.settle(pro, keys, True),
                    ).props("flat no-caps").tooltip(
                        "Stop flagging this. It is asked again if the footprints change."
                    )  # fmt: skip

    def library_card(self, key: str, p: dict, issue: dict) -> None:
        """A footprint that really differs from its library's copy: which one is right?"""
        pro, ref, ev = p["path"], issue["target"], issue["evidence"]
        with ui.card().classes("w-full q-mb-sm"):
            ui.label(f"{ref} differs from its copy in the library").classes("text-subtitle1")
            ui.label(ev["library_copy"]).classes("text-caption text-grey-7")
            ui.label(
                "KiCad reports 'footprint does not match copy in library'. Someone changed one "
                "of the two - the footprint on this board, or the one in the library:"
            ).classes("text-caption text-grey-8")
            for line in ev["differences"]:
                ui.label(f"• {line}")
            ui.separator()
            with ui.row().classes("q-gutter-sm items-center"):
                ui.button(
                    "Use the library's version",
                    icon="download",
                    on_click=lambda: self.plan_decision(
                        key, pro, {ref: ev["library_copy"]}, f"{ref}: fresh copy from its library"
                    ),
                ).props("no-caps").tooltip(
                    "Preview replacing the board's footprint with the library's. Position, nets "
                    "and fields are kept; pads must line up and KiCad's DRC judges the result."
                )
                ui.button(
                    "Keep the board's version",
                    icon="check",
                    on_click=lambda: self.settle(pro, [ev["decision"]], True),
                ).props("flat no-caps").tooltip(
                    "Stop flagging this here. (To make the library match the board instead, "
                    "open the footprint in KiCad's editor and save it to the library.)"
                )

    def group_card(self, key: str, p: dict, issue: dict) -> None:
        """The same part on different footprints, with no known obstacle to unifying them."""
        pro, ev = p["path"], issue["evidence"]
        standard = set(ev.get("standard", []))
        with ui.card().classes("w-full q-mb-sm"):
            ui.label(f"The same part is on different footprints: {ev['part']}").classes(
                "text-subtitle1"
            )
            for fpid, refs in ev["footprints"].items():
                with ui.row().classes("items-center"):
                    ui.badge(", ".join(refs), color="primary")
                    ui.label(fpid)
                    if fpid in standard:
                        ui.badge("standard", color=GOOD)
            ui.separator()
            with ui.row().classes("q-gutter-sm items-center"):
                # the standard footprint first, as the recommended choice
                for fpid in sorted(ev["footprints"], key=lambda f: f not in standard):
                    others = sorted(
                        r for f, rs in ev["footprints"].items() if f != fpid for r in rs
                    )
                    label = f"Use {fpid.split(':', 1)[-1]} for all"
                    button = ui.button(
                        label + (" (recommended)" if fpid in standard else ""),
                        icon="swap_horiz",
                        on_click=lambda f=fpid, o=others, part=ev["part"]: self.plan_decision(
                            key, pro, {r: f for r in o}, f"{part}: {', '.join(o)} -> {f}"
                        ),
                    ).props("no-caps" if fpid in standard else "outline no-caps")
                    button.tooltip(
                        f"Preview a change of {', '.join(others)} to {fpid}. Nothing is written "
                        "yet: pads must line up, KiCad's DRC judges the result on a copy, "
                        "and you see the changes first."
                    )
                ui.button(
                    "Leave as it is", icon="check",
                    on_click=lambda d=ev["decision"]: self.settle(pro, [d], True),
                ).props("flat no-caps").tooltip(
                    "Stop flagging this. It is asked again if the footprints change."
                )  # fmt: skip

    async def plan_decision(
        self, key: str, pro_path: str, targets: dict[str, str], title: str,
        allow_drc: frozenset[str] = frozenset(),
    ) -> None:  # fmt: skip
        """Plan exactly the footprint changes a person chose; the plan is shown under Fixes."""
        state = self.state
        if state.busy:
            return
        state.busy = f"Evaluating {title} - nothing is being written (KiCad checks it on a copy)…"
        self.redraw()
        try:
            args = {"title": title, "library": None, "swap_targets": targets,
                    "allow_drc": allow_drc}  # fmt: skip
            state.plans[pro_path] = await uitask.io_bound(
                lambda: wizard.plan_import(
                    Path(pro_path),
                    self.env,
                    None,
                    ["F-SWAP"],
                    allow_drc=allow_drc,
                    swap_targets=targets,
                    warnings_too=state.warnings_too,
                )  # fmt: skip
            )
            state.plan_args[pro_path] = args
            state.fix_results.pop(pro_path, None)
            self.sub_tab[key] = "fixes"
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative", multi_line=True)
        finally:
            state.busy = ""
            self.redraw()

    async def change_now(
        self, key: str, pro_path: str, targets: dict[str, str], title: str
    ) -> list[str]:
        """The click was the decision: work the change out and, when nothing stands in its way,
        write it (undo copy kept). Returns what stopped it before any work was done - for the
        caller to show where the person is looking. A change KiCad's DRC refuses is left as a
        preview on the Fixes tab, with the reasons."""
        board = next(
            (p.get("board") for p in self.state.data.get("projects", []) if p["path"] == pro_path),
            "",
        )
        blockers = fixes.gate_problems([Path(board)]) if board else []
        if blockers:
            return blockers
        await self.plan_decision(key, pro_path, targets, title)
        current = self.state.plans.get(pro_path)
        if current is None or not current.plan.actions:
            return []
        if current.plan.skipped or current.plan.refusal_types:
            return []  # the preview says why, and what can be done
        await self.apply_fixes(pro_path, list(current.plan.counts()), confirmed=False)
        return []

    # .. fixes ..

    async def plan_fixes(self, pro_path: str, full: bool = False) -> None:
        """Work out the fixes and show them (writes nothing). ``full``: also move the project's
        library-less parts into its home library."""
        state = self.state
        if state.busy:
            return
        library = config.load().home_for(Path(pro_path).parent) if full else None
        state.busy = (
            f"Evaluating what can be improved in {Path(pro_path).stem} - nothing is being "
            "written (KiCad checks the result on a copy; 1-2 min)…"
        )
        self.redraw()
        try:
            state.plans[pro_path] = await uitask.io_bound(
                lambda: wizard.plan_import(
                    Path(pro_path),
                    self.env,
                    library,
                    promote_parts=library is not None,
                    warnings_too=state.warnings_too,
                )  # fmt: skip
            )
            state.plan_args[pro_path] = {
                "title": (f"improvements, and this project's parts into '{library.name}'"
                          if library else "improvements"),  # fmt: skip
                "library": library, "swap_targets": None, "allow_drc": frozenset(),
            }  # fmt: skip
            state.fix_results.pop(pro_path, None)
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative", multi_line=True)
        finally:
            state.busy = ""
            self.redraw()

    async def confirm_and_apply(self, pro_path: str, chosen: list[str]) -> None:
        """Ask before KiCad's own configuration is edited; then apply."""
        current = self.state.plans.get(pro_path)
        registration = current.registration if current else None
        promoting = any(c.startswith(("F-PROMOTE", "F-RELINK")) for c in chosen)
        if not (promoting and registration and registration.edits):
            await self.apply_fixes(pro_path, chosen, confirmed=False)
            return
        with ui.dialog() as dialog, ui.card():
            ui.label("Register the library in KiCad?").classes("text-h6")
            ui.label(
                f"These changes will be made to KiCad's configuration in {self.env.config_dir}:"
            )
            for line in wizard.describe_registration(registration, current.destination.nickname):
                ui.label(f"• {line}")
            ui.label("Without this, KiCad cannot find the promoted parts.").classes("text-caption")
            with ui.row():
                ui.button("Yes, register it", on_click=lambda: dialog.submit(True))
                ui.button("No - cancel", on_click=lambda: dialog.submit(False)).props("outline")
        if await dialog:
            await self.apply_fixes(pro_path, chosen, confirmed=True)
        else:
            ui.notify("Cancelled - nothing was written.")

    async def apply_fixes(self, pro_path: str, chosen: list[str], confirmed: bool) -> None:
        state = self.state
        if state.busy or not chosen:
            return
        state.busy = f"Applying to {Path(pro_path).stem}…"
        self.redraw()
        try:
            projects = state.data["projects"]
            index = [p["path"] for p in projects].index(pro_path)
            current = state.plans.get(pro_path)
            args = state.plan_args.get(pro_path, {})
            promoting = any(c.startswith(("F-PROMOTE", "F-RELINK")) for c in chosen)
            library = current.destination.library_root if current and current.destination else None
            if current is not None and set(chosen) >= set(current.plan.counts()):
                # everything ticked: write the plan that was previewed (the gate refuses it if
                # a file has changed since)
                result = current
            else:  # re-plan with just the ticked items, so exactly what was chosen is written
                result = await uitask.io_bound(
                    lambda: wizard.plan_import(
                        Path(pro_path),
                        self.env,
                        library if promoting else None,
                        chosen,
                        allow_drc=args.get("allow_drc", frozenset()),
                        swap_targets=args.get("swap_targets"),
                        warnings_too=state.warnings_too,
                    )  # fmt: skip
                )
            written, _ = await uitask.io_bound(wizard.apply_import, result, confirmed)
            after = await uitask.io_bound(self.scan_one, Path(pro_path), False)
            state.fix_results[pro_path] = fixes.verify(projects[index], after, result.plan) | {
                "title": args.get("title") or "Fixes",
                "at": f"{datetime.now():%H:%M}",
                "files": [str(f) for f in written],
                "changes": len(result.plan.actions),
                "made": result.plan.counts(),
            }
            projects[index] = after
            state.stamps[pro_path] = disk_stamp(after)  # our own change: already re-read
            state.plans.pop(pro_path, None)
            state.plan_args.pop(pro_path, None)
        except fixes.GateError as e:
            state.fix_results[pro_path] = {"refused": e.problems}
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative", multi_line=True)
        finally:
            state.busy = ""
            self.redraw()

    def refusal_card(self, pro: str, plan: fixes.FixPlan, args: dict) -> None:
        """A change the person chose that cannot be made yet: why, and the ways on."""
        key = "pro:" + pro
        kinds = sorted({t for types in plan.refusal_types.values() for t in types})
        with ui.card().classes("bg-orange-1 w-full"):
            ui.label(f"Cannot be made yet: {', '.join(plan.refusal_types)}").classes(
                "text-subtitle2"
            )
            ui.label(
                "KiCad's design-rule check was run on a copy of the board with the change made, "
                "and would report a new error:"
            ).classes("text-caption")
            for skipped in plan.skipped:
                if skipped.target in plan.refusal_types:
                    ui.label(f"• {skipped.target}: {skipped.description}")
            ui.label("What you can do:").classes("q-mt-sm")
            ui.label(
                "1. Make room: open the board in KiCad, move the track or part named above, "
                "save - then check again."
            ).classes("text-caption")
            ui.label(
                "2. Or settle for less: Decisions tab, 'Other options' (keep the present "
                "footprint, or leave it as it is)."
            ).classes("text-caption")
            fatal = sorted(set(kinds) & NEVER_ACCEPT)
            if fatal:
                ui.label(
                    f"Going ahead anyway is not offered: {', '.join(fatal)} means the new "
                    "footprint's copper would touch another net - a short circuit on the "
                    "manufactured board."
                ).classes("text-caption text-negative")
            else:
                ui.label(
                    f"3. Go ahead anyway. The board will then have new DRC errors of type: "
                    f"{', '.join(kinds)} - only sensible if you know the rule is stricter than "
                    "your manufacturer needs. (If that is so, the better answer is to make it a "
                    "warning in KiCad: Board Setup, Design Rules, Violation Severity.)"
                ).classes("text-caption")
            with ui.row().classes("q-gutter-sm"):
                board = next(
                    (b["board"] for b in self.state.data["projects"] if b.get("path") == pro), ""
                )
                if board:
                    ui.button(
                        "Open board in KiCad",
                        icon="developer_board",
                        on_click=lambda: self.open_file(board),
                    ).props("outline no-caps")
                ui.button(
                    "Check again", icon="refresh",
                    on_click=lambda: self.plan_decision(
                        key, pro, args["swap_targets"], args["title"], args["allow_drc"]
                    ),
                ).props("outline no-caps")  # fmt: skip
                if fatal:
                    return
                ui.button(
                    f"Go ahead anyway, accepting: {', '.join(kinds)}", icon="warning",
                    on_click=lambda: self.plan_decision(
                        key, pro, args["swap_targets"], args["title"],
                        frozenset(args["allow_drc"]) | frozenset(kinds),
                    ),
                ).props("flat no-caps color=negative")  # fmt: skip

    def dismiss_result(self, pro: str) -> None:
        self.state.fix_results.pop(pro, None)
        self.redraw()

    def result_card(self, pro: str, result: dict) -> None:
        """What was last done here - that it WAS done, where to look at it, and whether it is
        time to commit (git as it is NOW: the user may have committed since)."""
        files = [Path(f) for f in result.get("files", [])]
        pending = gitops.uncommitted(files)
        committed = bool(files) and not pending
        colour = "bg-grey-2" if committed else "bg-green-1" if result["ok"] else "bg-orange-1"
        project = next((b for b in self.state.data["projects"] if b.get("path") == pro), {})
        with ui.card().classes(colour + " w-full"):
            with ui.row().classes("items-center w-full"):
                ui.icon("check_circle" if result["ok"] else "error_outline",
                        color=GOOD if result["ok"] else WARN, size="sm")  # fmt: skip
                ui.label(
                    f"Done at {result.get('at', '?')}: {result.get('changes', '?')} change(s) "
                    f"written to {', '.join(f.name for f in files) or 'no file'}"
                ).classes("text-subtitle2")
                ui.space()
                ui.button("Dismiss", on_click=lambda: self.dismiss_result(pro)).props(
                    "flat dense no-caps"
                )
            for fixer, n in result.get("made", {}).items():
                ui.label(f"• {fixes.improvement(fixer)[0]} ({n})").classes("text-caption")
            if result["ok"]:
                ui.label(
                    "Checked afterwards: the project was read again - what these improvements "
                    "were aimed at is gone from the Issues tab, and nothing else has more "
                    "findings than before."
                ).classes("text-caption")
            else:
                ui.label(
                    "Checked afterwards: the project was read again and NOT everything is as "
                    "hoped (findings of each type, before → after):"
                ).classes("text-caption")
            shown = {c: n for c, n in result["cleared"].items() if n["before"] != n["after"]}
            for check, n in shown.items():
                ui.label(f"• {check}: {n['before']} → {n['after']} finding(s)").classes(
                    "text-caption"
                )
            worse, learned = fixes.verify_lines(result)
            for line in worse:
                ui.label(f"• More than before - {line}").classes("text-negative")
            for line in learned:
                ui.label(f"• Found out along the way - {line}").classes("text-caption")
            if committed:
                ui.label("These changes have since been committed to git. Nothing is pending.")
                return
            ui.label("Next: look at it in KiCad.").classes("text-subtitle2 q-mt-sm")
            with ui.row().classes("q-gutter-sm items-center"):
                if project.get("board"):
                    ui.button(
                        "Open board in KiCad", icon="developer_board",
                        on_click=lambda: self.open_file(project["board"]),
                    ).props("outline dense no-caps")  # fmt: skip
                if project.get("schematic"):
                    ui.button(
                        "Open schematic in KiCad", icon="schema",
                        on_click=lambda: self.open_file(project["schematic"]),
                    ).props("outline dense no-caps")  # fmt: skip
            if pending:
                ui.label(
                    f"Happy with it? Then this is a good moment to commit - not committed yet: "
                    f"{', '.join(Path(f).name for f in pending)}. Not happy? 'Undo last change' "
                    "(top right) takes it back."
                ).classes("text-caption")

    def close_preview(self, pro: str) -> None:
        self.state.plans.pop(pro, None)
        self.state.plan_args.pop(pro, None)
        self.redraw()

    def fixes_panel(self, p: dict) -> None:
        """The Improvements tab: evaluate, then choose. An improvement either CAN be made (what
        changes and why is shown, the person chooses) or CANNOT be made yet (why, and what to
        edit before checking again)."""
        pro = p["path"]
        result = self.state.fix_results.get(pro)
        if result and "refused" in result:
            with ui.card().classes("bg-red-1 w-full"):
                with ui.row().classes("items-center w-full"):
                    ui.label("Not done - nothing was written:").classes("text-negative")
                    ui.space()
                    ui.button("Dismiss", on_click=lambda: self.dismiss_result(pro)).props(
                        "flat dense no-caps"
                    )
                for problem in result["refused"]:
                    ui.label(f"• {problem}")
        elif result:
            self.result_card(pro, result)

        fixable = [
            i for i in p["issues"]
            if built_fixers(i["fixers"]) and not i["evidence"].get("decision")
        ]  # fmt: skip
        library = config.load().home_for(Path(pro).parent)
        ui.label("Improvements").classes("text-subtitle1")
        ui.label(
            "An improvement is a change KiCadSanity can make for you. Some repair something "
            "that is wrong (a footprint not linked to its symbol); others make the project more "
            "consistent (KiCad's standard footprint instead of an imported copy) - the board may "
            "work perfectly well without them. Each one is evaluated first: it either can be "
            "made, and you choose whether to; or it cannot be made yet, and you are told why."
        ).classes("text-caption text-grey-8")
        others = len(p["issues"]) - len(fixable)
        waiting = len(decisions(p))
        ui.label(
            f"{len(fixable)} of the {len(p['issues'])} findings on the Issues tab have an "
            "improvement that can be evaluated"
            + (f"; the other {others} are yours (the 'Available fix' column there says how)."
               if others else ".")
            if fixable
            else "None of the findings on the Issues tab has an improvement KiCadSanity can make - "
            "evaluating would find nothing. The 'Available fix' column on the Issues tab says "
            "what can be done by hand."
        )  # fmt: skip
        if waiting:
            ui.label(
                f"{waiting} finding(s) need a choice from you first: the Decisions tab."
            ).classes("text-caption")
        if library is not None:
            to_library = ui.checkbox(
                f"Also move this project's own parts (the ones in no library) into the library "
                f"'{library.name}', so that other boards can use them",
                value=True,
            )
        else:
            to_library = None
            with ui.row().classes("items-center"):
                ui.label(
                    "This project's own parts can also be moved into a library, once you say "
                    "which one is its home:"
                ).classes("text-caption text-grey-7")
                ui.button("Settings", icon="settings", on_click=self.settings.open).props(
                    "flat dense no-caps"
                )
        strict = ui.checkbox(
            "Also hold back a footprint change that would add a DRC warning",
            value=self.state.warnings_too,
            on_change=lambda e: setattr(self.state, "warnings_too", bool(e.value)),
        )
        strict.tooltip(
            "A footprint change is tried on a copy of the board and judged by KiCad's own "
            "design-rule check. It is held back only if it would add an ERROR - and what is an "
            "error is your project's choice (KiCad: Board Setup, Design Rules, Violation "
            "Severity). New warnings are shown to you but do not hold it back, unless you tick "
            "this."
        )
        ui.button(
            "Check what can be improved",
            icon="fact_check",
            on_click=lambda: self.plan_fixes(pro, full=bool(to_library and to_library.value)),
        )
        ui.label(
            "Writes nothing. It takes a minute or two: KiCad's design-rule check runs on a "
            "temporary copy, and missing 3D models may be downloaded to a cache."
        ).classes("text-caption text-grey-7")
        imported = self.state.plans.get(pro)
        if imported is None:
            return
        args = self.state.plan_args.get(pro, {})
        ui.separator().classes("q-my-sm")
        ui.label(f"Evaluated: {args.get('title') or 'improvements'}").classes("text-subtitle1")
        plan = imported.plan
        if plan.refusal_types and args.get("swap_targets"):
            self.refusal_card(pro, plan, args)
        if imported.empty:
            # one plain statement: nothing can be made, so there is no button to make it
            with ui.card().classes("bg-grey-2 w-full"):
                ui.label(
                    "No improvement can be made to this board right now - and nothing was written."
                ).classes("text-subtitle2")
                self.cannot_be_made(p, plan, imported.notes)
                ui.button("Close", on_click=lambda: self.close_preview(pro)).props(
                    "flat dense no-caps"
                )
            return

        counts = plan.counts()
        ticks = {}
        ui.label(f"Can be made ({len(counts)})").classes("text-subtitle2 q-mt-sm text-positive")
        ui.label(
            "Nothing has been written yet. Untick what you do not want, then press 'Make the "
            "chosen improvements' at the bottom."
        ).classes("text-caption text-grey-7")
        if imported.destination:
            d = imported.destination
            ui.label(
                f"Home library: {d.library_root} — nickname '{d.nickname}' "
                f"({d.symbol_file.name} + {d.footprint_dir.name})"
            ).classes("text-caption")
        for fixer, n in counts.items():
            title, why = fixes.improvement(fixer)
            with ui.card().classes("w-full q-pa-sm"):
                ticks[fixer] = ui.checkbox(f"{title} ({n})", value=True).classes(
                    "text-weight-medium"
                )
                ui.label(why).classes("text-caption text-grey-8")
                with ui.expansion(f"Exactly what changes ({n})").classes("w-full text-grey-8"):
                    for action in [a for a in plan.actions if a.fixer == fixer]:
                        ui.label(f"• {action.target}: {action.description}").classes("text-caption")
        self.tried_on_copy(plan)
        if imported.registration is not None:
            lines = wizard.describe_registration(
                imported.registration, imported.destination.nickname
            )
            if imported.registration.edits or imported.registration.problems:
                # KiCad's own settings would change: say so up front
                with ui.card().classes("w-full"):
                    ui.label("KiCad's library list will change").classes("text-subtitle2")
                    ui.label(
                        "So that KiCad can find the parts moved into the library. You will be "
                        "asked to confirm this before anything is written."
                    ).classes("text-caption")
                    for line in lines:
                        ui.label(f"• {line}")
            else:  # nothing will change: not worth the space, but there for the curious
                with ui.expansion("KiCad's library list: nothing to change").classes(
                    "w-full text-grey-8"
                ):
                    for line in lines:
                        ui.label(f"• {line}").classes("text-caption")
        if plan.drc_new:
            with ui.card().classes("bg-orange-1 w-full"):
                ui.label(
                    "With the footprint changes made, KiCad's design-rule check would report "
                    "more of these (warnings, or errors you accepted - they do not hold the "
                    "change back):"
                )
                for kind, (was, now) in plan.drc_new.items():
                    ui.label(f"• {kind}: {was} → {now}")
                ui.label(
                    "Look at them in KiCad afterwards - or untick 'Use KiCad's standard "
                    "footprint' to leave the footprints as they are."
                ).classes("text-caption")
        elif plan.drc_new == {}:
            ui.label(
                "KiCad's design-rule check, run on a copy with the footprint changes made: "
                "nothing new."
            ).classes("text-positive")
        note = fixes.courtyard_note(plan)
        if note:
            with ui.card().classes(("bg-orange-1" if plan.courtyard_overlaps else "bg-green-1")
                                   + " w-full"):  # fmt: skip
                for line in note:
                    ui.label(line)
        if plan.skipped or imported.notes:
            ui.label(f"Cannot be made yet ({len(plan.skipped)})").classes(
                "text-subtitle2 q-mt-md text-warning"
            )
            self.cannot_be_made(p, plan, imported.notes)
        problems = imported.problems()
        if problems:
            with ui.card().classes("bg-orange-1 w-full"):
                ui.label("Nothing can be written yet:")
                for problem in problems:
                    ui.label(f"• {problem}")
        else:
            ui.label(
                "Ready. A copy of every file is kept first: 'Undo last change' (top right) takes "
                "it back, and changes can follow one another without committing."
            ).classes("text-positive")
        with ui.expansion("The changes to the files, line by line", icon="difference").classes(
            "w-full"
        ):
            ui.code(plan.diff()[:200_000], language="diff").classes("w-full")
        apply_button = ui.button(
            "Make the chosen improvements",
            icon="build",
            on_click=lambda: self.confirm_and_apply(pro, [f for f, t in ticks.items() if t.value]),
        )
        if problems:
            apply_button.disable()

    def tried_on_copy(self, plan: fixes.FixPlan) -> None:
        """What trying the changes on a copy showed: the follow-ups they need (made with them,
        ticked above) and the new findings nothing here settles - before anything is written."""
        tried = cascade.tried_line(plan)
        if not tried:
            return
        follow, left = cascade.lines(plan)
        if not follow and not left:
            ui.label(tried).classes("text-positive")
            return
        with ui.card().classes(("bg-orange-1" if left else "bg-blue-1") + " w-full"):
            ui.label(tried)
            if follow:
                ui.label(
                    "Follow-ups, made together with the changes (they are among the ticked "
                    "improvements above):"
                ).classes("text-subtitle2")
                for line in follow:
                    ui.label(f"• {line}").classes("text-caption")
            if left:
                ui.label(
                    "With the changes made, these would still be new - nothing here settles "
                    "them, so look at them before you decide:"
                ).classes("text-subtitle2")
                for line in left:
                    ui.label(f"• {line}").classes("text-caption")

    def cannot_be_made(self, p: dict, plan: fixes.FixPlan, notes: list[str]) -> None:
        """What was evaluated and cannot be made yet - why, and the way on: edit in KiCad,
        then check again."""
        for skipped in plan.skipped:
            ui.label("• " + fixes.not_done_line(skipped)).classes("text-caption")
        for note in notes:
            ui.label("• " + note).classes("text-caption")
        if not plan.skipped:
            return
        with ui.row().classes("items-center q-gutter-sm"):
            ui.label(
                "If one of these matters to you: change what stands in its way in KiCad, save, "
                "and press 'Check what can be improved' again."
            ).classes("text-caption text-grey-8")
            if p.get("board"):
                ui.button(
                    "Open board in KiCad", icon="developer_board",
                    on_click=lambda: self.open_file(p["board"]),
                ).props("outline dense no-caps")  # fmt: skip

    async def fix_library(self, lib: dict, job: dict) -> None:
        """One library-wide improvement (courtyards, pin types), made now; undo copy kept."""
        state = self.state
        if state.busy:
            return
        files = library_job_files(lib, job)
        state.busy = job["busy"]
        self.redraw()
        try:
            if job["planner"] == "link":
                plan = await uitask.io_bound(
                    fixes.plan_library_link, files, Path(lib["path"]), self.env
                )
            else:
                plan = await uitask.io_bound(job["planner"], files)
            blockers = fixes.gate_problems(list(plan.edits)) + ui_parts.shared_branch(lib)
            if blockers:
                state.lib_notes[lib["path"]] = (False, "Not written: " + "; ".join(blockers))
                return
            written = await uitask.io_bound(
                fixes.apply, plan, False, f"{job['label']} in {lib['library']}"
            )
            state.lib_notes[lib["path"]] = (
                True,
                f"Done at {datetime.now():%H:%M}, {len(written)} file(s) written: "
                + "; ".join(f"{a.target} - {a.description}" for a in plan.actions)
                + ". 'Undo last change' (top right) takes it back. "
                + job["after"],
            )
        except fixes.GateError as e:
            state.lib_notes[lib["path"]] = (False, "Not written: " + "; ".join(e.problems))
        except Exception as e:
            state.lib_notes[lib["path"]] = (False, f"{type(e).__name__}: {e}")
        finally:
            state.busy = ""
            self.redraw()
        if state.lib_notes.get(lib["path"], (False,))[0]:
            await self.rescan()

    LIBRARY_JOBS = {
        "L-FP-04": {
            "check": "L-FP-04", "rows": "footprints", "planner": fixes.plan_library_courtyards,
            "label": "real courtyards", "busy": "Drawing the courtyards…",
            "what": "footprint(s) have a courtyard that is only an import marker, or is on the "
                    "wrong side",
            "why": "KiCad uses the courtyard to tell when two parts sit on top of each other. With "
                   "these it raises false alarms and misses real collisions. A real one is a "
                   "rectangle round the pads, 0.25 mm clear - what KiCad's importer makes for "
                   "parts on the front (a bare test pad: the pad itself). Courtyards people drew "
                   "are never touched.",
            "button": "Draw real courtyards", "icon": "crop_free",
            "after": "Boards keep their own copy of a footprint: on each board, the Improvements "
                     "tab does the same for its copies.",
        },
        "L-FP-05": {
            "check": "L-FP-05", "rows": "footprints", "planner": fixes.plan_library_types,
            "label": "footprint types", "busy": "Setting the footprint types…",
            "what": "footprint(s) have no type (SMD / through-hole)",
            "why": "The type decides whether a part goes in the placement (pick-and-place) "
                   "file and the BOM. KiCad's DRC holds every board copy to the library copy, "
                   "type included - so it is set here, and the boards follow. A part with any "
                   "SMD pad is placed by the machine: SMD, even with through-hole tabs (a USB-C "
                   "receptacle's shell), as in KiCad's own library.",
            "button": "Set the footprint types", "icon": "category",
            "after": "On each board, the Improvements tab sets the same type on its copies.",
        },
        "L-STR-04": {
            "check": "L-STR-04", "rows": "footprints", "planner": "link",
            "label": "linked 3D models", "busy": "Making the 3D models library files…",
            "what": "footprint librar(y/ies) have 3D models embedded, or reached by a path",
            "why": "Each model becomes a file in the library's .3dshapes folder, and the "
                   "footprint links to it through the library's path variable. An embedded "
                   "model is copied into every board that uses the footprint, making each board "
                   "file big and slow to save (13.8 MB, 88% model data, on plant-growth); "
                   "a path works only on a computer with the file in the same place. Each "
                   "footprint's offset, scale and rotation are kept, and the same model is "
                   "stored once. Old loose files stay - removing them is a later decision.",
            "button": "Make the 3D models library files", "icon": "view_in_ar",
            "after": "Boards keep their own copy of a footprint, and of its embedded data: on "
                     "each board, the Improvements tab takes fresh copies and removes the data "
                     "nothing uses any more.",
        },
        "L-FIELD-01": {
            "check": "L-FIELD-01", "rows": "symbols", "planner": fixes.plan_library_field_names,
            "label": "standard part number fields", "busy": "Renaming the part number fields…",
            "what": "symbol(s) keep a distributor's part number under another name than the "
                    "standard (LCSC Part #, Mouser #, Farnell #)",
            "why": "A part placed from the library carries its fields into the board. One name "
                   "for each distributor keeps every BOM and search simple. Only the field's "
                   "name changes, never the number.",
            "button": "Give them the standard names", "icon": "label",
            "after": "Boards keep their own copy of a symbol's fields: on each board, the "
                     "Improvements tab does the same.",
        },
        "L-SYM-06": {
            "check": "L-SYM-06", "rows": "symbols", "planner": fixes.plan_library_swaps,
            "label": "stock footprints on symbols", "busy": "Pointing the symbols at KiCad's "
            "footprints…",
            "what": "symbol(s) point at an imported copy of one of KiCad's own footprints",
            "why": "Every board placed from such a symbol starts on the copy, and KiCad's "
                   "'Update Symbols from Library' puts the copy back on a board that was "
                   "already swapped to the stock one. Only where every pad carries the same "
                   "number at the same place: the symbol's pins stay as they are.",
            "button": "Use KiCad's footprints", "icon": "swap_horiz",
            "after": "Boards keep their own copy: on each board, the Improvements tab swaps "
                     "the footprint (KiCad's DRC judges each swap).",
        },
        "L-SYM-05": {
            "check": "L-SYM-05", "rows": "symbols", "planner": fixes.plan_library_pin_types,
            "label": "pin types", "busy": "Setting the pin types…",
            "what": "symbol(s) have no electrical pin types (as imported from EasyEDA)",
            "why": "ERC uses the pin types to check the wiring; with none it warns about every "
                   "connection instead. Passive parts (R, C, connectors, test points) get passive "
                   "pins; other parts get types read from their pin names (VDD and GND: power "
                   "input, CLK: input, DATA: output). What was set is listed pin by pin, so you "
                   "can check it in the symbol editor; names that say nothing are left for you.",
            "button": "Set the pin types", "icon": "electrical_services",
            "after": "Schematics keep their own copy of each symbol: on each board, the "
                     "Improvements tab does the same for its copies.",
        },
        "L-SYM-07": {
            "check": "L-SYM-07", "checks": ["L-SYM-07", "L-SYM-08"], "rows": "symbols",
            "planner": lambda files: libtext.plan(files, standards.merge(config.load().libraries)),
            "label": "values and descriptions", "busy": "Asking the distributors about the "
            "parts, and writing their values and descriptions…",
            "what": "symbol(s) say little about the part: a resistor, capacitor or inductor whose "
                    "Value is its part number, or no Description",
            "why": "The Value is what the library and a new board show: '10kΩ', '100nF', not "
                   "'RC0603FR-0710KL'. The Description is one line, value first - '10kΩ ±1% "
                   "100mW 0603 Thick Film Resistor' - from the distributor's listing (LCSC, "
                   "JLCPCB, Mouser), searchable in KiCad's symbol chooser. Values come from the "
                   "standards list first. Descriptions people wrote are kept; only a missing "
                   "one, or one that says no more than '[STD] 10kΩ', is filled in. ICs and "
                   "connectors keep their part number as their Value.",
            "button": "Fill in values and descriptions", "icon": "edit_note",
            "after": "Boards keep their own Value on each part. KiCad's 'Update Symbols from "
                     "Library' brings the new Description to their parts (text only; the "
                     "board's KiCad updates card lists them).",
        },
    }  # fmt: skip

    def library_fix_card(self, lib: dict, check: str) -> None:
        job = self.LIBRARY_JOBS[check]
        checks = job.get("checks", [check])
        flagged = [i for i in lib.get("issues", []) if i["check"] in checks]
        note = self.state.lib_notes.get(lib["path"])
        if note and check == "L-FP-04":
            ui.label(note[1]).classes("text-positive" if note[0] else "text-negative")
        if not flagged:
            return
        with ui.card().classes("bg-orange-1 w-full"):
            names = ", ".join(dict.fromkeys(i["target"].split(":")[-1] for i in flagged))
            count = len({i["target"] for i in flagged})
            ui.label(f"{count} {job['what']}: {names}.")
            ui.label(job["why"]).classes("text-caption")
            ui.button(
                job["button"], icon=job["icon"], on_click=lambda: self.fix_library(lib, job)
            ).props("no-caps")

    def courtyard_card(self, lib: dict) -> None:
        self.library_fix_card(lib, "L-STR-04")
        self.library_fix_card(lib, "L-FP-04")
        self.library_fix_card(lib, "L-FP-05")

    def entity_dialog(self, lib: dict, row: dict) -> None:
        """A library symbol or footprint: where it is, who uses it, what is wrong with it."""
        name = row.get("name", "")
        file = row.get("file", "")
        mine = [i for i in lib.get("issues", []) if i["target"].endswith(":" + name)
                or i["target"] == name]  # fmt: skip
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 760px"):
            ui.label(f"{row.get('library', '')}:{name}").classes("text-h6")
            ui.label(file).classes("text-caption text-grey-7")
            used = row.get("used_by") or "used by no board this dashboard knows about"
            ui.label(f"Used by: {used}").classes("text-caption")
            if not mine:
                ui.label("Nothing is wrong with it.").classes("text-positive")
            for issue in mine:
                with ui.row().classes("items-start no-wrap"):
                    ui.badge(issue["severity"], color=SEVERITY_COLOR.get(issue["severity"], MUTED))
                    ui.label(issue["message"]).classes("text-caption")
            with ui.row().classes("q-gutter-sm"):
                ui.button("Show file in Explorer", icon="folder_open",
                          on_click=lambda: self.launch(launch.reveal, Path(file))
                          ).props("outline no-caps")  # fmt: skip
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()

    def usage_panel(self, lib: dict) -> None:
        """Which of this library's symbols, footprints and models the boards the app knows
        use - and which none of them does. Reporting only: nothing is removed from here."""
        usage = lib.get("usage") or {}
        if not usage:
            ui.label("Usage is worked out on a full scan (Rescan).").classes("text-grey-7")
            return
        boards = usage["boards_known"]
        ui.label(
            f"{usage['used']} of {usage['entities']} symbols, footprints and 3D models here are "
            f"used by the {boards} board(s) this dashboard knows about; {usage['unused']} are "
            "used by none of them."
        )
        ui.label(
            "'Used by none' means none of the boards added here. Other boards exist that are "
            "not added yet, so nothing is removed on this basis: a clean-up of unused parts is "
            "a separate step you ask for once every board is here, and each removal is your "
            "decision."
        ).classes("text-caption text-grey-8")
        if usage.get("unresolved"):
            with ui.expansion(
                f"{len(usage['unresolved'])} use(s) that point at nothing the app can find",
                icon="link_off",
            ).classes("w-full"):
                for u in usage["unresolved"]:
                    ui.label(f"• {u['project_name']}: {u['ref']} → {u['lib_id']}").classes(
                        "text-caption"
                    )
        if usage.get("problems"):
            for p in usage["problems"]:
                ui.label(f"• {p}").classes("text-caption text-negative")
        rows = [r | {"id": n} for n, r in enumerate(usage.get("unused_rows", []))]
        if rows:
            ui.label("Used by no board the dashboard knows about:").classes(
                "text-subtitle2 q-mt-sm"
            )
            columns = [
                _col("kind", "Kind"),
                _col("sub_library", "Sub-library"),
                _col("name", "Name"),
            ]
            search = ui.input(placeholder="Filter…").props("dense clearable outlined")
            table = paged(
                ui.table(columns=columns, rows=rows, row_key="id", pagination=rows_shown())
            )
            table.classes("w-full").props("dense flat")
            table.bind_filter_from(search, "value")
            table.on("rowClick", lambda e: self.launch(launch.reveal, Path(e.args[1]["file"])))

    def structure_card(self, lib: dict) -> None:
        """Is the library in the canonical form? If not, the restructure comes first."""
        st = lib.get("structure") or {}
        if not st:
            return
        if st.get("verdict") == "canonical":
            ui.label(
                "Structure: canonical (one symbol per file, 3D models as linked library "
                "files, everything registered)."
            ).classes("text-positive")
            return
        found = [i for i in lib.get("issues", []) if i["check"].startswith("L-STR-")]
        with ui.card().classes("bg-orange-1 w-full"):
            ui.label(f"Structure: needs restructuring ({len(found)} finding(s))").classes(
                "text-subtitle2"
            )
            ui.label(
                "The canonical form is one symbol per file (a .kicad_symdir folder), one "
                "footprint per file with its 3D model embedded, a manifest, and every "
                "sub-library registered under its folder name. Until the library is in that "
                "form, adding parts or models and merging, renaming or moving entities wait; "
                "reports, board work and undo do not. The findings below are the steps."
            ).classes("text-caption text-grey-8")
            for i in found:
                ui.label(f"• {i['target']}: {i['message']}").classes("text-caption")
            ui.label(
                "The guided restructure page is coming next; until then the steps are the "
                "manifest card below, kcs tidy, and consolidate."
            ).classes("text-caption text-grey-7")

    def library_panel(self, key: str, lib: dict) -> None:
        self._panel_header(key, lib["library"], lib["path"], lib.get("git"))
        with ui.row().classes("q-gutter-sm q-my-sm"):
            ui.button("Folder", icon="folder_open", on_click=lambda: self.reveal(lib["path"]))
            button = ui.button("Open KiCad", icon="launch").props("outline")
            button.on_click(lambda: self.launch(launch.open_kicad, "env"))
        if not lib["present"]:
            ui.label("The library folder is missing or empty.").classes("text-negative")
            return
        c, comp = lib["counts"], lib["completeness"]
        with ui.row().classes("q-gutter-sm"):
            ui.badge(f"registered {c['registered']}/{c['sub_libraries']}",
                     color=GOOD if c["registered"] == c["sub_libraries"] else WARN)  # fmt: skip
            ui.badge(
                f"symbols with footprint: {comp['symbols_with_footprint']}/{comp['symbols_total']}",
                color=pct_color(comp["symbols_pct"]),
            )
            ui.badge(
                f"footprints with 3D: {comp['footprints_with_model']}/{comp['footprints_total']}",
                color=pct_color(comp["footprints_pct"]),
            )
            ui.badge(f"{c['model_files']} loose 3D files", color=MUTED)
            ui.badge(
                f"{c['legacy_files']} legacy files", color=WARN if c["legacy_files"] else MUTED
            )

        self.jobs_card(lib["path"])
        ui_restructure.RestructurePanel(self).card(lib)
        ui_manifest.ManifestPanel(self).card(lib)
        ui_parts.PartAdder(self).panel(lib)
        symbols, footprints = lib.get("symbols", []), lib.get("footprints", [])
        with ui.tabs().props("dense align=left") as sub:
            ui.tab("parts", label="Parts", icon="view_module")
            ui.tab("symbols", label=f"Symbols ({len(symbols)})")
            ui.tab("footprints", label=f"Footprints ({len(footprints)})")
            ui.tab("subs", label=f"Sub-libraries ({len(lib['sub_libraries'])})")
            usage = lib.get("usage") or {}
            ui.tab("usage", label=f"Usage ({usage.get('unused', 0)} unused)")
            ui.tab("issues", label=f"Issues ({len(lib['issues'])})")
        sub.on_value_change(lambda e: self.sub_tab.__setitem__(key, e.value))
        with ui.tab_panels(sub, value=self.sub_tab.get(key, "parts")).classes("w-full"):
            with ui.tab_panel("parts"):
                ui_libview.LibViewTab(self).panel(key, lib)
            with ui.tab_panel("symbols"):
                self.library_fix_card(lib, "L-SYM-05")
                self.library_fix_card(lib, "L-FIELD-01")
                self.library_fix_card(lib, "L-SYM-06")
                self.library_fix_card(lib, "L-SYM-07")
                columns = [_col("library", "Sub-library"), _col("name", "Symbol"),
                           _col("footprint", "Footprint"), _col("footprint_state", "Footprint ok?"),
                           _col("model_state", "3D model"), _col("mpn", "MPN"),
                           _col("lcsc", "LCSC"), _col("description", "Description"),
                           _col("used_by", "Used by")]  # fmt: skip
                rows = [
                    r | {"id": f"{r['file']}:{r['name']}",
                         "footprint_state_color": KIND_COLOR.get(r["footprint_state"], MUTED),
                         "model_state_color": KIND_COLOR.get(r["model_state"], MUTED)}
                    for r in symbols
                ]  # fmt: skip
                search = ui.input(placeholder="Filter symbols…").props("dense clearable outlined")
                table = paged(
                    ui.table(columns=columns, rows=rows, row_key="id", pagination=rows_shown())
                )
                table.classes("w-full").props("dense flat wrap-cells")
                table.bind_filter_from(search, "value")
                _badge_slot(table, "footprint_state")
                _badge_slot(table, "model_state")
                table.on("rowClick", lambda e, lib=lib: self.entity_dialog(lib, e.args[1]))
                ui.label("Click a row for what uses it, what is wrong, and its file.").classes(
                    "text-caption text-grey-7"
                )
            with ui.tab_panel("footprints"):
                self.courtyard_card(lib)
                ui_parts.ModelAdder(self).panel(lib)
                columns = [_col("library", "Sub-library"), _col("name", "Footprint"),
                           _col("pads", "Pads", "right"), _col("model_state", "3D model"),
                           _col("model", "Model reference"),
                           _col("used_by", "Used by")]  # fmt: skip
                rows = [
                    r | {"id": r["file"],
                         "model_state_color": KIND_COLOR.get(r["model_state"], MUTED)}
                    for r in footprints
                ]  # fmt: skip
                search = ui.input(
                    placeholder="Filter footprints…",
                    value=self.state.filters.get("footprints:" + lib["path"], ""),
                ).props("dense clearable outlined")
                table = paged(
                    ui.table(columns=columns, rows=rows, row_key="id", pagination=rows_shown())
                )
                table.classes("w-full").props("dense flat wrap-cells")
                table.bind_filter_from(search, "value")
                _badge_slot(table, "model_state")
                table.on("rowClick", lambda e, lib=lib: self.entity_dialog(lib, e.args[1]))
            with ui.tab_panel("usage"):
                self.usage_panel(lib)
            with ui.tab_panel("subs"):
                rows = [
                    s | {"nickname": ", ".join(s["nicknames"]) or "not registered",
                         "nickname_color": GOOD if s["nicknames"] else BAD}
                    for s in lib["sub_libraries"]
                ]  # fmt: skip
                columns = [_col("name", "Sub-library"), _col("kind", "Kind"),
                           _col("items", "Items", "right"),
                           _col("nickname", "KiCad nickname")]  # fmt: skip
                table = paged(
                    ui.table(columns=columns, rows=rows, row_key="path", pagination=rows_shown())
                )
                table.classes("w-full").props("dense flat")
                _badge_slot(table, "nickname")
            with ui.tab_panel("issues"):
                by_target = {i["target"]: i for i in lib["issues"] if i["check"] == "L-LAY-01"}
                splits = {i["target"]: i for i in lib["issues"]
                          if i["check"] == "L-STR-02" and i["evidence"].get("path")}  # fmt: skip

                def pick_lay(target: str, lib=lib, by_target=by_target, splits=splits) -> None:
                    if target in splits:
                        ui_manifest.ManifestPanel(self).split(lib, splits[target])
                    elif target in by_target:
                        ui_manifest.ManifestPanel(self).consolidate(lib, by_target[target])

                if by_target or splits:
                    ui.label(
                        "Click a 'one file' finding to split it into a .kicad_symdir, or a "
                        "'belongs in' finding to consolidate that sub-library."
                    ).classes("text-caption text-grey-8")
                issues_table(lib["issues"], on_pick=pick_lay)


_served = {"pictures": False}


def register(state: State | None = None) -> State:
    """Define the page. Separate from ``start`` so tests can mount it with prepared data."""
    shared = state or State()
    if not _served["pictures"]:  # the library parts' pictures (PLAN-LIBVIEW)
        ui_libview.serve()
        _served["pictures"] = True

    @ui.page("/")
    def index() -> None:
        Dashboard(shared).build()

    return shared


def start(port: int = 8642, show: bool = True) -> None:
    register()
    # Loopback only: this app launches programs and (later) edits files, so it must never be
    # reachable from other machines. NiceGUI's default is to listen on every interface.
    try:
        ui.run(
            host="127.0.0.1",
            port=port,
            show=show,
            reload=False,
            title="KiCadSanity",
            favicon="🛰️",
        )
    except KeyboardInterrupt:
        pass
    finally:
        # Ctrl-C stops the web server at once, but scans, recordings and proofs run in
        # NiceGUI's thread pool, which Python waits for at exit - minutes on a big board, so
        # Ctrl-C looked as if it did nothing (2026-10-19). Nothing is lost by not waiting:
        # every write is a temporary file swapped into place, with an undo copy kept.
        print("KiCadSanity stopped.", flush=True)
        os._exit(0)
