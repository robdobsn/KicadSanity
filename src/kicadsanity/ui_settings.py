"""The Settings dialog: where KiCadSanity looks - library folders, project folders,
individual projects, hidden projects and home libraries (the machine-local configuration
that ``kcs config`` edits from the command line).

Every change is written to the config file at once; when the dialog closes after a change,
the dashboard scans everything again so what is shown matches the new list.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import config, doctor, uitask

# What each list is for, in the words the dialog shows. "projects" covers both config lists
# (folders searched for projects, and single .kicad_pro files): the path says which is which.
SECTIONS = {
    "libraries": (
        "Library folders",
        "Folders holding your own symbol and footprint libraries, in search order. "
        "KiCad's own libraries are found by themselves.",
        "folder",
    ),
    "projects": (
        "Projects",
        "A folder is searched for KiCad projects, including its sub-folders. "
        "A .kicad_pro file is one project.",
        "folder or .kicad_pro file",
    ),
}
LISTS = {"libraries": ("libraries",), "projects": ("roots", "projects")}


def cleaned(text: str) -> str:
    """A path as pasted from Explorer's 'Copy as path' (quoted) or typed: no quotes/spaces."""
    return text.strip().strip('"').strip("'").strip()


def library_holdings(folder: Path) -> str:
    """What a library folder holds, in a few words - so a wrong folder is noticed at once."""
    symbols = footprints = 0
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.suffix == ".kicad_sym" and entry.is_file():
                symbols += 1
            elif entry.suffix == ".kicad_symdir" and entry.is_dir():
                symbols += 1
            elif entry.suffix == ".pretty" and entry.is_dir():
                footprints += 1
            elif entry.is_dir() and entry.name not in config.SKIP_DIRS:
                stack.append(entry)
    if not symbols and not footprints:
        return "no symbol or footprint libraries found in it"
    sym = f"{symbols} symbol librar{'y' if symbols == 1 else 'ies'}"
    fp = f"{footprints} footprint folder{'' if footprints == 1 else 's'}"
    return f"{sym}, {fp}"


def root_holdings(folder: Path) -> str:
    probe = config.LocalConfig(path=folder, roots=[folder])
    n = len(config.discover_projects(probe))
    return f"{n} KiCad project{'' if n == 1 else 's'} found under it"


def check_entry(kind: str, raw: str) -> tuple[str, Path | None, str]:
    """(config list, path to add, problem or what it holds). No path means a problem, and
    nothing should be added."""
    text = cleaned(raw)
    if not text:
        return kind, None, "Type or paste a path first."
    path = Path(text).expanduser()
    if not path.exists():
        return kind, None, f"Not found: {path}"
    path = path.resolve()
    if kind == "projects" and path.is_file():
        if path.suffix != ".kicad_pro":
            return kind, None, f"Not a KiCad project (.kicad_pro) or a folder: {path}"
        return "projects", path, ""
    if not path.is_dir():
        return kind, None, f"Not a folder: {path}"
    if kind == "libraries":
        return "libraries", path, library_holdings(path)
    return "roots", path, root_holdings(path)


_ICON = {doctor.OK: ("check_circle", "positive"), doctor.INFO: ("info", "grey-7"),
         doctor.WARN: ("warning", "warning"), doctor.FAIL: ("error", "negative")}


class SettingsDialog:
    def __init__(self, dashboard):
        self.dashboard = dashboard
        self.changed = False
        self.proposal: doctor.Proposal | None = None  # folders KiCad knows, once asked for
        self.report: doctor.Report | None = None  # the last setup check

    # .. actions: each one saves at once ..

    def _save(self, cfg: config.LocalConfig, note: str) -> None:
        config.save(cfg)
        self.changed = True
        ui.notify(note)
        self.body.refresh()

    def add(self, kind: str, raw: str) -> None:
        kind, path, note = check_entry(kind, raw)
        if path is None:
            ui.notify(note, type="warning")
            return
        cfg = config.load()
        if not cfg.add(kind, path):
            ui.notify(f"Already listed: {path}")
            return
        self._save(cfg, f"Added {path}" + (f" - {note}" if note else ""))

    def remove(self, kind: str, path: Path) -> None:
        cfg = config.load()
        if cfg.remove(kind, path):
            self._save(cfg, f"No longer looking at {path} (nothing on disk was touched)")

    def hide(self, pro: str | None) -> None:
        if not pro:
            ui.notify("Choose a project first.", type="warning")
            return
        cfg = config.load()
        if cfg.add("hidden", Path(pro)):
            self._save(cfg, f"Hidden from the dashboard: {Path(pro).stem}")

    def set_home(self, folder: str | None, library: str | None) -> None:
        if not folder or not library:
            ui.notify("Choose a projects folder and a library.", type="warning")
            return
        cfg = config.load()
        cfg.homes[Path(folder).resolve()] = Path(library).resolve()
        self._save(cfg, f"Home library for projects under {folder}: {library}")

    def drop_home(self, folder: Path) -> None:
        cfg = config.load()
        if cfg.homes.pop(folder, None) is not None:
            self._save(cfg, f"No home library any more for projects under {folder}")

    # .. the dialog ..

    async def open(self) -> None:
        self.changed = False
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 900px"):
            with ui.row().classes("items-center w-full"):
                ui.icon("settings", size="sm")
                ui.label("Settings - where KiCadSanity looks").classes("text-h6")
                ui.space()
                ui.button(icon="close", on_click=dialog.close).props("flat round dense")
            self.body()
            ui.separator()
            with ui.row().classes("items-center w-full"):
                ui.label(
                    "Every change is saved straight away. When you close this after a change, "
                    "everything is scanned again."
                ).classes("text-caption text-grey-7")
                ui.space()
                ui.button("Close", on_click=dialog.close).props("no-caps")
        await dialog
        if self.changed:
            await self.dashboard.rescan()

    @ui.refreshable_method
    def body(self) -> None:
        cfg = config.load()
        with ui.row().classes("items-center"):
            ui.label(f"Config file: {cfg.path}").classes("text-caption text-grey-7")
            if cfg.path.is_file():
                ui.button(
                    icon="folder_open", on_click=lambda: self.dashboard.reveal(str(cfg.path))
                ).props("flat dense round").tooltip("Show the file")
        if not (cfg.libraries or cfg.roots or cfg.projects) or self.proposal is not None:
            self._suggest(cfg)
        for kind, (title, why, what) in SECTIONS.items():
            self._section(cfg, kind, title, why, what)
        self._hidden(cfg)
        self._homes(cfg)
        self._rohs(cfg)
        self._pnp(cfg)
        self._check()

    # .. first run: the folders KiCad already knows ..

    async def suggest(self) -> None:
        env = self.dashboard.env
        self.proposal = await uitask.io_bound(doctor.proposals, env, config.load())
        self.body.refresh()

    def take_proposal(self) -> None:
        if self.proposal is None or self.proposal.empty:
            return
        cfg = config.load()
        doctor.apply_proposal(cfg, self.proposal, save=False)
        n = len(self.proposal.libraries) + len(self.proposal.roots)
        self.proposal = None
        self._save(cfg, f"Added {n} folder{'s' if n != 1 else ''} found through KiCad")

    def _suggest(self, cfg: config.LocalConfig) -> None:
        with ui.card().classes("w-full bg-blue-1").props("flat"):
            if self.proposal is None:
                with ui.row().classes("items-center"):
                    ui.label("New here? KiCad already knows where your libraries are, and "
                             "which projects you opened lately.")  # fmt: skip
                    ui.button("Suggest folders from KiCad", icon="auto_fix_high",
                              on_click=self.suggest).props("no-caps outline").mark("suggest")
                return
            prop = self.proposal
            if prop.empty:
                ui.label("KiCad knows no library or project folder that is not listed already.")
                return
            ui.label("Found through KiCad").classes("text-subtitle2")
            for lib in prop.libraries:
                ui.label(f"library folder: {lib}  ({library_holdings(lib)})")
            for root in prop.roots:
                ui.label(f"project folder: {root}  ({root_holdings(root)})")
            for folder, lib in prop.homes.items():
                ui.label(f"home library: projects under {folder.name} -> {lib.name}")
            for note in prop.notes:
                ui.label(note).classes("text-caption text-grey-8")
            with ui.row():
                ui.button("Add these", icon="add", on_click=self.take_proposal).props(
                    "no-caps").mark("take-suggestion")
                ui.button("Not now", on_click=self._drop_proposal).props("flat no-caps")

    def _drop_proposal(self) -> None:
        self.proposal = doctor.Proposal()
        self.body.refresh()

    # .. the setup check (kcs doctor) ..

    async def run_check(self) -> None:
        self.report = await uitask.io_bound(doctor.check)
        self.body.refresh()

    def _check(self) -> None:
        ui.label("KiCad setup").classes("text-subtitle2 q-mt-sm")
        ui.label(
            "The KiCad install, its path variables and library list, and the fonts the boards "
            "use: what makes results differ between computers. Same as kcs doctor."
        ).classes("text-caption text-grey-8")
        with ui.row().classes("items-center"):
            ui.button("Check" if self.report is None else "Check again", icon="health_and_safety",
                      on_click=self.run_check).props("no-caps outline").mark("doctor")
            if self.report is not None:
                r = self.report
                ui.label(f"{r.count(doctor.FAIL)} to fix, {r.count(doctor.WARN)} warnings, "
                         f"{r.count(doctor.INFO)} notes - fingerprint {r.fingerprint}"
                         ).classes("text-caption")  # fmt: skip
        if self.report is None:
            return
        for f in self.report.findings:
            icon, colour = _ICON[f.status]
            with ui.row().classes("items-start no-wrap q-ml-md"):
                ui.icon(icon, color=colour, size="xs").classes("q-mt-xs")
                with ui.column().classes("gap-0"):
                    ui.label(f"{f.title}").classes("text-body2")
                    if f.detail and f.status != doctor.OK:
                        ui.label(f.detail).classes("text-caption text-grey-8")
                    if f.fix:
                        ui.label(f.fix).classes("text-caption text-primary")

    def _section(self, cfg: config.LocalConfig, kind: str, title: str, why: str, what: str) -> None:
        items = [(name, path) for name in LISTS[kind] for path in getattr(cfg, name)]
        ui.label(f"{title} ({len(items)})").classes("text-subtitle2 q-mt-sm")
        ui.label(why).classes("text-caption text-grey-8")
        if not items:
            ui.label("None yet.").classes("text-caption text-grey-6 q-ml-md")
        for name, path in items:
            with ui.row().classes("items-center q-ml-md"):
                ui.button(
                    icon="remove_circle_outline",
                    on_click=lambda p=path, k=name: self.remove(k, p),
                ).props("flat dense round").mark(f"remove-{name}").tooltip(
                    "Stop looking here (nothing on disk is touched)"
                )
                ui.label(str(path))
                if name == "roots":
                    ui.badge("folder, searched", color="grey-6").props("outline")
                if not path.exists():
                    ui.badge("missing", color="negative")
        with ui.row().classes("items-center w-full q-ml-md"):
            entry = (
                ui.input(
                    f"Add a {what}",
                    placeholder="paste a full path (Explorer: Shift + right-click, Copy as path)",
                )
                .classes("col")
                .mark(f"add-{kind}")
            )
            entry.on("keydown.enter", lambda k=kind, e=entry: self.add(k, e.value))
            ui.button(
                "Add", icon="add", on_click=lambda k=kind, e=entry: self.add(k, e.value)
            ).props("no-caps outline").mark(f"add-{kind}-button")

    def set_pnp(self, machine: str | None = None, feeders: float | None = None) -> None:
        cfg = config.load()
        if machine is not None and machine.strip() != cfg.pnp_machine:
            cfg.pnp_machine = machine.strip()
            self._save(cfg, f"Pick-and-place machine: {cfg.pnp_machine or 'not said'}")
        if feeders is not None and int(feeders or 0) != cfg.feeder_slots:
            cfg.feeder_slots = max(0, int(feeders or 0))
            self._save(cfg, f"Feeders on the machine: {cfg.feeder_slots or 'not said'}")

    def _pnp(self, cfg: config.LocalConfig) -> None:
        ui.label("Pick-and-place machine").classes("text-subtitle2 q-mt-sm")
        ui.label(
            "The standard parts are the ones left loaded on its feeders. How many it holds "
            "at once is the budget the standard parts and the consolidation suggestions are "
            "measured against."
        ).classes("text-caption text-grey-8")
        with ui.row().classes("items-center q-gutter-md"):
            ui.input("Machine", value=cfg.pnp_machine,
                     on_change=lambda e: self.set_pnp(machine=e.value)).props(
                "dense debounce=800").mark("pnp-machine")  # fmt: skip
            ui.number("Feeders it holds", value=cfg.feeder_slots or None, min=0, step=1,
                      format="%d", on_change=lambda e: self.set_pnp(feeders=e.value)).props(
                "dense debounce=800").mark("pnp-feeders")  # fmt: skip

    def set_certificate(self, wanted: bool) -> None:
        cfg = config.load()
        if cfg.rohs_certificate_required != wanted:
            cfg.rohs_certificate_required = wanted
            self._save(cfg, "RoHS: a certificate " + ("must be on file" if wanted
                                                      else "is not required"))  # fmt: skip

    def _rohs(self, cfg: config.LocalConfig) -> None:
        ui.label("RoHS").classes("text-subtitle2 q-mt-sm")
        ui.checkbox(
            "A part needs a RoHS certificate on file at the distributor (listed as RoHS alone "
            "is not enough)",
            value=cfg.rohs_certificate_required,
            on_change=lambda e: self.set_certificate(bool(e.value)),
        ).mark("rohs-certificate")
        key, where = config.mouser_api_key()
        if key:
            ui.label(
                f"Mouser API key: found in {where} (ending …{key[-4:]}). Parts with a Mouser "
                "number, and parts LCSC does not know, are asked about at Mouser."
            ).classes("text-caption text-grey-8")
        else:
            ui.label(
                "Mouser API key: none. To have Mouser asked as well, put a line "
                f'mouser-search-api-key = "..." in {config.config_dir() / config.SECRETS_FILE} '
                "(or set KCS_MOUSER_API_KEY)."
            ).classes("text-caption text-grey-7")

    def _hidden(self, cfg: config.LocalConfig) -> None:
        ui.label(f"Hidden projects ({len(cfg.hidden)})").classes("text-subtitle2 q-mt-sm")
        ui.label("Projects that are found but kept off the dashboard.").classes(
            "text-caption text-grey-8"
        )
        for path in cfg.hidden:
            with ui.row().classes("items-center q-ml-md"):
                ui.button(
                    icon="visibility", on_click=lambda p=path: self.remove("hidden", p)
                ).props("flat dense round").tooltip("Show it again")
                ui.label(str(path))
        shown = [str(p) for p in config.discover_projects(cfg)]
        if shown:
            with ui.row().classes("items-center w-full q-ml-md"):
                pick = ui.select(
                    {p: f"{Path(p).stem}  ({Path(p).parent})" for p in shown},
                    label="Hide a project",
                ).classes("col")
                ui.button(
                    "Hide", icon="visibility_off", on_click=lambda: self.hide(pick.value)
                ).props("no-caps outline")

    def _homes(self, cfg: config.LocalConfig) -> None:
        ui.label(f"Home libraries ({len(cfg.homes)})").classes("text-subtitle2 q-mt-sm")
        ui.label(
            "Where the unique parts of the projects under a folder are moved to when they get "
            "a library. The most specific folder wins."
        ).classes("text-caption text-grey-8")
        for folder, library in cfg.homes.items():
            with ui.row().classes("items-center q-ml-md"):
                ui.button(
                    icon="remove_circle_outline", on_click=lambda f=folder: self.drop_home(f)
                ).props("flat dense round").tooltip("Forget this pairing")
                ui.label(f"projects under {folder}  →  {library}")
        if not cfg.libraries:
            ui.label("Add a library folder first.").classes("text-caption text-grey-6 q-ml-md")
            return
        folders = [str(p) for p in cfg.roots] + [str(p.parent) for p in cfg.projects]
        with ui.row().classes("items-center w-full q-ml-md"):
            folder = ui.select(
                folders,
                label="Projects under",
                new_value_mode="add-unique",
                value=folders[0] if folders else None,
            ).classes("col")
            folder.tooltip("Pick a project folder, or type any folder")
            library = ui.select(
                [str(p) for p in cfg.libraries], label="go to library", value=str(cfg.libraries[0])
            ).classes("col")
            ui.button(
                "Set", icon="home", on_click=lambda: self.set_home(folder.value, library.value)
            ).props("no-caps outline")
