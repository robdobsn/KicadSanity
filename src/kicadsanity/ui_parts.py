"""Dashboard panels for getting parts into a library (devdocs/PLAN-PARTS.md).

Today: add a 3D model to a library footprint - choose the footprint, give the STEP file, look at
KiCad's pictures of the candidate placements, pick the right one, preview, apply. The same
steps (look -> pictures -> choose -> preview -> apply) are what symbols and footprints from
other sources will go through.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from nicegui import ui

from . import config, fixes, gitops, libtext, modelfetch, modelfind, partlinks, standards, uitask
from .parts import addmodel, intake, lcsc, repos, search

MUTED, WARN, BAD, GOOD = "grey-7", "warning", "negative", "positive"
STATUS_COLOR = {"pass": GOOD, "warn": WARN, "fail": BAD}


@dataclass
class ModelJob:
    """One 'add a 3D model' in progress for a library (kept across page refreshes)."""

    footprint: str = ""
    step_file: Path | None = None
    look: addmodel.Look | None = None
    pictures: list = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    choice: int = 0
    plan: fixes.FixPlan | None = None
    done: str = ""
    error: str = ""
    updated_fpid: str = ""  # the footprint that was just given a model ("Nick:Name")
    board_notes: dict[str, str] = field(default_factory=dict)  # project -> why not updated
    fpid: str = ""  # "Nick:Name" of the footprint being worked on (from a board's part)
    origin: str = ""  # where the person came from ("photogate D11")
    found: str = ""  # where the STEP file came from, in words
    since: float = 0.0  # when a web search was opened: downloads after it are the candidates


def fold(dashboard, key: str, title: str, icon: str, active: bool = False):
    """A fold-out panel that stays as the user left it across redraws of the page - and is open
    while something is going on in it (``active``) unless the user closed it.

    (NiceGUI's expansion has its own open/closed value, which wins over Quasar's
    ``default-opened``: a panel opened that way snaps shut at the next redraw.)"""
    folds = dashboard.state.folds
    panel = ui.expansion(title, icon=icon, value=folds.get(key, active)).classes("w-full")
    panel.on_value_change(lambda e: folds.__setitem__(key, e.value))
    return panel


def _uploads() -> Path:
    folder = modelfetch.cache_dir().parent / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class ModelAdder:
    def __init__(self, dashboard):
        self.dashboard = dashboard  # for .env, .state.busy and .body.refresh()

    def job(self, lib_path: str) -> ModelJob:
        return self.dashboard.state.parts.setdefault(lib_path, ModelJob())

    # .. steps ..

    async def look(self, lib: dict) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy or not job.footprint or job.step_file is None:
            return
        matches = [f for f in lib.get("footprints", []) if f["name"] == job.footprint]
        if len(matches) != 1:
            job.error = f"'{job.footprint}' is not exactly one footprint in this library"
            self.dashboard.redraw()
            return
        state.folds["model:" + lib["path"]] = True
        state.busy = "Placing the model and asking KiCad for pictures (a few seconds)…"
        job.look, job.pictures, job.plan, job.choice, job.done, job.error = (
            None,
            [],
            None,
            0,
            "",
            "",
        )
        self.dashboard.redraw()
        try:
            job.look = await uitask.io_bound(addmodel.look, Path(matches[0]["file"]), job.step_file)
            if not job.look.record.blocked:
                out = _uploads() / ("pictures-" + re.sub(r"\W+", "_", job.footprint))
                job.pictures, job.problems = await uitask.io_bound(
                    addmodel.pictures, self.dashboard.env, job.look, out
                )
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
            self.dashboard.redraw()

    async def choose(self, lib: dict, number: int) -> None:
        """Picking the picture IS the decision: the model is written into the footprint now.
        (An undo copy is taken first - 'Undo last change' in the header takes it back.)"""
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy or job.look is None:
            return
        job.choice, job.error = number, ""
        job.plan = addmodel.plan(job.look, number, Path(lib["path"]))
        blockers = fixes.gate_problems(list(job.plan.edits)) + write_blockers(lib)
        if blockers:
            job.error = "Not written: " + "; ".join(blockers)
            self.dashboard.redraw()
            return
        await self.apply(lib)

    async def apply(self, lib: dict) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy or job.plan is None:
            return
        state.busy = "Writing the model into the footprint…"
        self.dashboard.redraw()
        try:
            file = job.look.footprint_file
            placed = job.look.placements[job.choice - 1].label
            label = f"3D model on {file.stem} ({placed})"
            written = await uitask.io_bound(fixes.apply, job.plan, False, label)
            job.updated_fpid = f"{file.parent.stem}:{file.stem}"
            job.done = (
                f"{file.stem}: model placed '{placed}', written to {len(written)} file(s) at "
                f"{_now()}. Not right after all? 'Undo last change' (top right) takes it back."
            )
            job.plan, job.look, job.pictures = None, None, []
        except fixes.GateError as e:
            job.error = "Not written: " + "; ".join(e.problems)
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
            self.dashboard.redraw()

    # .. the panel ..

    def users_of(self, fpid: str) -> list[tuple[dict, list[str]]]:
        """(project, references) for every project on the dashboard that uses the footprint."""
        found = []
        for p in self.dashboard.state.data.get("projects", []):
            refs = sorted(r["ref"] for r in p.get("parts", []) if r.get("footprint") == fpid)
            if refs:
                found.append((p, refs))
        return found

    async def update_board(self, lib: dict, p: dict, refs: list[str], fpid: str) -> None:
        """Take the library's footprint (with its new model) onto this board - now: pressing the
        button is the decision. The result (or KiCad's refusal) is shown on the board's Fixes
        tab; what stops it before any work is done is said here, next to the button."""
        job = self.job(lib["path"])
        key = "pro:" + p["path"]
        job.board_notes.pop(p["path"], None)
        blockers = await self.dashboard.change_now(
            key, p["path"], {ref: fpid for ref in refs},
            f"{', '.join(refs)}: fresh copy of {fpid.split(':')[-1]} from its library",
        )  # fmt: skip
        if blockers:
            job.board_notes[p["path"]] = (
                "Not updated: " + "; ".join(blockers) + ". Close the board in KiCad's PCB editor "
                "(the rest of KiCad can stay open), press the button again, then reopen the board."
            )
            self.dashboard.redraw()
            return
        self.dashboard.open_tab(key)

    def _boards_using(self, lib: dict, fpid: str) -> None:
        if not fpid:
            return
        job = self.job(lib["path"])
        users = self.users_of(fpid)
        if not users:
            ui.label("No board on this dashboard uses this footprint yet.").classes(
                "text-caption text-grey-7"
            )
            return
        ui.label(
            "A board keeps its own copy of every footprint, so these boards still show the old "
            "one. 'Update…' writes the library's version into the board (position, nets and "
            "fields are kept; the model is then stored in the board file too - that is how "
            "KiCad keeps a board complete on any machine). 'Undo last change' takes it back:"
        ).classes("text-caption")
        for p, refs in users:
            with ui.row().classes("items-center no-wrap q-gutter-sm"):
                ui.button(
                    f"Update {', '.join(refs)}…", icon="sync",
                    on_click=lambda p=p, refs=refs: self.update_board(lib, p, refs, fpid),
                ).props("dense outline no-caps")  # fmt: skip
                ui.label(p["project"]).classes("text-weight-medium")
            if job.board_notes.get(p["path"]):
                ui.label(job.board_notes[p["path"]]).classes("text-negative")

    # .. finding a model for one footprint (modelfind) ..

    async def use_file(self, lib: dict, path, note: str) -> None:
        """A STEP file found by one of the sources: straight to the placement pictures."""
        job = self.job(lib["path"])
        job.step_file, job.found, job.error = Path(path), note, ""
        await self.look(lib)

    async def from_lcsc(self, lib: dict, identity) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy:
            return
        state.busy = f"Asking LCSC / EasyEDA for {identity.lcsc or identity.mpn}'s 3D model…"
        self.dashboard.redraw()
        try:
            path, note = await uitask.io_bound(modelfind.lcsc_step, identity)
        except Exception as e:
            path, note = None, f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
        if path is None:
            job.error = note
            self.dashboard.redraw()
            return
        await self.use_file(lib, path, note)

    def open_search(self, lib: dict, url: str) -> None:
        job = self.job(lib["path"])
        if not job.since:
            job.since = modelfind.now()
        ui.navigate.to(url, new_tab=True)

    async def from_downloads(self, lib: dict) -> None:
        job = self.job(lib["path"])
        since = job.since or modelfind.now() - 3600  # no search opened here: the last hour
        path, note = modelfind.newest_download(since, unpack_to=_uploads())
        if path is None:
            job.error = note
            self.dashboard.redraw()
            return
        await self.use_file(lib, path, note)

    async def write_numbers(self, lib: dict, plan) -> None:
        job = self.job(lib["path"])
        blockers = fixes.gate_problems(list(plan.edits)) + write_blockers(lib)
        if blockers:
            job.error = "Not written: " + "; ".join(blockers)
            self.dashboard.redraw()
            return
        try:
            await uitask.io_bound(fixes.apply, plan, False, "part numbers onto the library symbol")
            job.done = ("Part numbers written onto the library symbol - 'Undo last change' "
                        "(top right) takes them back. Rescan the library to see them.")
        except fixes.GateError as e:
            job.error = "Not written: " + "; ".join(e.problems)
        self.dashboard.redraw()

    def leave(self, job: ModelJob) -> None:
        for key in [k for k in self.dashboard.state.filters if k.startswith("footprints:")]:
            self.dashboard.state.filters.pop(key)
        job.footprint = job.fpid = job.origin = job.found = ""
        job.since = 0.0
        job.step_file, job.look, job.pictures = None, None, []
        self.dashboard.redraw()

    def workspace(self, lib: dict, job: ModelJob) -> None:
        """'3D model for SK6812Side': the part it is for, and where a model can come from."""
        fpid = job.fpid or f"{lib.get('library', '')}:{job.footprint}"
        people = modelfind.identities(fpid, self.dashboard.state.data, lib)
        numbered = [w for w in people if w.mpn or w.lcsc]
        with ui.card().classes("w-full q-mb-md bg-blue-1").mark("model-workspace"):
            with ui.row().classes("items-center no-wrap w-full"):
                ui.icon("view_in_ar", size="md")
                ui.label(f"3D model for {job.footprint}").classes("text-h6")
                if job.origin:
                    ui.label(f"(from {job.origin})").classes("text-grey-7")
                ui.space()
                ui.button("Another footprint", icon="close",
                          on_click=lambda: self.leave(job)).props("flat dense no-caps")
            if people:
                ui.label("The part this footprint is for:").classes("text-subtitle2")
                for who in people:
                    with ui.row().classes("items-center q-gutter-sm"):
                        ui.label(who.label).classes("text-weight-medium")
                        where = ", ".join(who.where[:6]) + (" …" if len(who.where) > 6 else "")
                        ui.label(f"· {where}").classes("text-caption text-grey-8")
            else:
                ui.label("No symbol in this library and no part on any board names this "
                         "footprint, so there is no part number to search with."
                         ).classes("text-caption text-grey-8")
            ui.label("Find a model").classes("text-subtitle2 q-mt-sm")
            with ui.row().classes("q-gutter-sm items-center"):
                for who in numbered[:3]:
                    ui.button(f"Get LCSC's model for {who.lcsc or who.mpn}", icon="download",
                              on_click=lambda w=who: self.from_lcsc(lib, w)).props("no-caps")
                models_dir = self.dashboard.env.install.share / "3dmodels"
                for path in modelfind.kicad_models(job.footprint, models_dir)[:2]:
                    ui.button(f"Use KiCad's {path.parent.stem}/{path.stem}", icon="inventory_2",
                              on_click=lambda p=path: self.use_file(lib, p, f"KiCad's {p.name}"),
                              ).props("no-caps outline")
            target = numbered[0] if numbered else (people[0] if people else None)
            links = modelfind.searches(target) if target else []
            if links:
                with ui.row().classes("q-gutter-xs items-center q-mt-xs"):
                    ui.label("Search the model sites (opens your browser):"
                             ).classes("text-caption")
                    for label, url in links:
                        ui.button(label, icon="open_in_new",
                                  on_click=lambda u=url: self.open_search(lib, u),
                                  ).props("flat dense no-caps")
                with ui.row().classes("q-gutter-sm items-center"):
                    ui.button("Use what I just downloaded", icon="file_download_done",
                              on_click=lambda: self.from_downloads(lib)).props("no-caps outline")
                    ui.label("the newest STEP or zip in your Downloads folder since you opened a "
                             "search - a zip is unpacked").classes("text-caption text-grey-7")
            if job.found:
                ui.label(f"Using {job.found}").classes("text-caption text-positive")
            if len(numbered) == 1:
                plan = modelfind.plan_symbol_numbers(lib, fpid, numbered[0])
                if plan.actions:
                    names = ", ".join(a.target for a in plan.actions)
                    with ui.row().classes("items-center q-gutter-sm q-mt-sm"):
                        ui.button(f"Write {numbered[0].label} onto the library symbol {names}",
                                  icon="edit_note",
                                  on_click=lambda: self.write_numbers(lib, plan),
                                  ).props("no-caps outline")
                        ui.label("every board agrees on the part, so the library symbol can "
                                 "carry its numbers").classes("text-caption text-grey-7")

    def panel(self, lib: dict) -> None:
        job = self.job(lib["path"])
        if job.footprint and job.fpid:
            self.workspace(lib, job)
        footprints = lib.get("footprints", [])
        without = sorted(f["name"] for f in footprints if f.get("model_state") in ("none", ""))
        everything = sorted(f["name"] for f in footprints)
        active = bool(job.step_file or job.done or job.footprint or job.error)
        with fold(self.dashboard, "model:" + lib["path"], "Add a 3D model to a footprint",
                  "view_in_ar", active):  # fmt: skip
            ui.label(
                "Give a STEP file; KiCadSanity stands it on the footprint every sensible way, "
                "KiCad draws the best few, and you pick the picture that is right. Nothing is "
                "written until you choose one - and that can be undone."
            ).classes("text-caption text-grey-7")
            if job.done:
                ui.label(job.done).classes("text-positive")
                self._boards_using(lib, job.updated_fpid)
            if job.error:
                ui.label(job.error).classes("text-negative")
            with ui.row().classes("items-end q-gutter-md"):
                pick = ui.select(
                    everything, label=f"Footprint ({len(without)} have no 3D model)",
                    value=job.footprint if job.footprint in everything else None,
                    with_input=True,
                ).classes("w-96")  # fmt: skip
                pick.on_value_change(lambda e: setattr(job, "footprint", e.value or ""))

                async def received(e) -> None:
                    target = _uploads() / re.sub(r"[^\w.\-+]", "_", e.file.name)
                    target.write_bytes(await e.file.read())
                    job.step_file = target
                    ui.notify(f"{e.file.name} received")

                ui.upload(label="STEP file (.step / .stp)", auto_upload=True, max_files=1,
                          on_upload=received).props("accept=.step,.stp flat bordered").classes(
                    "w-72"
                )  # fmt: skip
                ui.button("Show placements", icon="view_in_ar",
                          on_click=lambda: self.look(lib)).props("no-caps")  # fmt: skip
            if job.step_file is not None:
                ui.label(f"file: {job.step_file.name}").classes("text-caption text-grey-7")
            if job.look is not None:
                self._result(lib, job)

    def _result(self, lib: dict, job: ModelJob) -> None:
        found = job.look
        for check in found.record.checks:
            with ui.row().classes("items-center"):
                ui.badge(check.status, color=STATUS_COLOR.get(check.status, MUTED))
                ui.label(f"{check.id}: {check.text}").classes("text-caption")
        if found.record.blocked:
            ui.label("This model cannot be added - see the failed check above.").classes(
                "text-negative"
            )
            return
        for problem in job.problems:
            ui.label(problem).classes("text-warning")
        ui.label("Which picture is right?").classes("text-subtitle1 q-mt-sm")
        hint = f" Pad 1 is at the {found.pad_one} of each picture." if found.pad_one else ""
        ui.label(
            "Placements that geometry cannot tell apart (turned by 180°) are both shown." + hint
        ).classes("text-caption text-grey-7")
        numbered = list(enumerate(found.placements, start=1))
        groups = (
            ("The likeliest way up, turned each of the four ways:", numbered[:4]),
            ("Upside down in all of those? The same four, flipped over:", numbered[4:8]),
            ("Stood on another side:", numbered[8:]),
        )
        for heading, members in groups:
            if not members:
                continue
            ui.label(heading).classes("text-subtitle2 q-mt-sm")
            with ui.row().classes("q-gutter-md"):
                for number, placement in members:
                    mine = [p for p in job.pictures if p.placement is placement]
                    chosen = job.choice == number
                    with ui.card().classes("q-pa-sm" + (" bg-green-1" if chosen else "")):
                        ui.label(f"{number}. {placement.label}").classes("text-subtitle2")
                        with ui.row().classes("q-gutter-xs"):
                            for picture in mine:
                                ui.image(picture.path).classes("w-48").props("fit=contain")
                        ui.button(
                            "Use this one", icon="check",
                            on_click=lambda n=number: self.choose(lib, n),
                        ).props("no-caps" + (" outline" if not chosen else "")).tooltip(
                            "Writes the model into the footprint, placed like this. "
                            "'Undo last change' (top right) takes it back."
                        )  # fmt: skip
        ui.label(
            "None of them right? Add the model in KiCad's footprint editor instead (Footprint "
            "Properties → 3D Models), where it can be turned and moved freely."
        ).classes("text-caption text-grey-7")


def write_blockers(lib: dict) -> list[str]:
    """What stops a library write that is not part of a restructure: the shared-branch rule,
    and the library not being in the canonical form yet."""
    from . import structure

    return shared_branch(lib) + structure.write_blockers(lib)


def shared_branch(lib: dict) -> list[str]:
    """The one rule about git that does stop a write: a library other people share is not
    changed on its default branch."""
    branch = gitops.shared_default_branch(Path(lib["path"]))
    if not branch:
        return []
    return [
        f"this library is shared with others and is on its default branch '{branch}': make a "
        "branch for your changes first (git switch -c <name>) - or, if nobody else uses it, "
        "put 'review_branches = false' in its kicad-library.toml"
    ]


@dataclass
class PartJob:
    """One 'add a part from a download' in progress for a library."""

    download: Path | None = None
    look: intake.PartLook | None = None
    pictures: list = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    choice: int = 1
    done: str = ""
    error: str = ""
    query: str = ""
    hits: list = field(default_factory=list)  # search.Hit
    search_problems: list[str] = field(default_factory=list)
    searched: bool = False


class PartAdder:
    """A vendor zip (SnapMagic, Component Search Engine, Ultra Librarian ...), a folder or a
    single file -> symbol + footprint + 3D model in this library, checked and previewed."""

    def __init__(self, dashboard):
        self.dashboard = dashboard

    def job(self, lib_path: str) -> PartJob:
        return self.dashboard.state.parts.setdefault("part:" + lib_path, PartJob())

    async def look(self, lib: dict) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy or job.download is None:
            return
        state.folds["part:" + lib["path"]] = True  # something is happening here: show it
        state.busy = f"Reading {job.download.name}: KiCad converts and draws it (a few seconds)…"
        job.look, job.pictures, job.choice, job.done, job.error = None, [], 1, "", ""
        self.dashboard.redraw()
        try:
            env = self.dashboard.env
            job.look = await uitask.io_bound(intake.look, job.download, Path(lib["path"]), env)
            if not job.look.record.blocked and job.look.placements:
                out = _uploads() / ("pictures-" + re.sub(r"\W+", "_", job.download.stem))
                job.pictures, job.problems = await uitask.io_bound(
                    intake.pictures, env, job.look, out
                )
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
            self.dashboard.redraw()

    def choose(self, lib: dict, number: int) -> None:
        self.job(lib["path"]).choice = number
        self.dashboard.redraw()

    async def find(self, lib: dict, query: str) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        query = (query or "").strip()
        if state.busy or not query:
            return
        state.folds["part:" + lib["path"]] = True
        state.busy = f"Searching for '{query}' - your libraries, KiCad's, then LCSC / JLCPCB…"
        job.query, job.hits, job.search_problems, job.error = query, [], [], ""
        self.dashboard.redraw()
        try:
            libraries = [Path(b["path"]) for b in state.data.get("libraries", [])
                         if Path(b["path"]).is_dir()]  # fmt: skip
            job.hits, job.search_problems = await uitask.io_bound(
                search.search, query, self.dashboard.env, libraries
            )
            job.searched = True
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
            self.dashboard.redraw()

    async def fetch_lcsc(self, lib: dict, number: str) -> None:
        job = self.job(lib["path"])
        if self.dashboard.state.busy:
            return
        try:
            job.error, job.done = "", ""
            job.download = await uitask.io_bound(lcsc.fetch, number)
        except lcsc.SourceError as e:
            job.error, job.look = str(e), None
            self.dashboard.redraw()
            return
        await self.look(lib)

    async def fetch_repo(self, lib: dict, where: str, symbol: str) -> None:
        job = self.job(lib["path"])
        if self.dashboard.state.busy:
            return
        repo_name, _, library = where.partition("/")
        try:
            job.error, job.done = "", ""
            job.download = await uitask.io_bound(repos.bundle, repo_name, library, symbol)
        except repos.RepoError as e:
            job.error, job.look = str(e), None
            self.dashboard.redraw()
            return
        await self.look(lib)

    async def repo_action(self, action: str, value: str) -> None:
        """add (a URL) / update / remove (a name) - then redraw."""
        state = self.dashboard.state
        if state.busy or not value.strip():
            return
        state.busy = {"add": "Cloning", "update": "Updating", "remove": "Removing"}[action] + (
            f" {value.strip()}…"
        )
        self.dashboard.redraw()
        try:
            done = await uitask.io_bound(getattr(repos, action), value.strip())
            if action == "add":
                counts = f"{done.symbol_files} symbol libraries, {done.footprints} footprints"
                ui.notify(f"{done.name}: {counts} - included in searches from now on")
        except repos.RepoError as e:
            ui.notify(str(e), type="negative", multi_line=True)
        except Exception as e:
            ui.notify(f"{type(e).__name__}: {e}", type="negative", multi_line=True)
        finally:
            state.busy = ""
            self.dashboard.redraw()

    def repositories(self) -> None:
        found = repos.listing()
        with fold(self.dashboard, "repos", f"Part repositories ({len(found)})", "hub"):
            ui.label(
                "A vendor's - or anybody's - KiCad library in a git repository (GitHub, GitLab "
                "…). It is cloned into a cache on this machine and included in every search; "
                "nothing is copied from it except through 'Add…' and its checks. The same list "
                "serves every library."
            ).classes("text-caption text-grey-7")
            for r in found:
                with ui.row().classes("items-center no-wrap q-gutter-sm"):
                    ui.label(r.name).classes("text-weight-medium").style("width: 20em")
                    if r.present:
                        ui.label(f"{r.symbol_files} symbol libraries, {r.footprints} footprints "
                                 f"· as of {r.updated}").classes("text-caption")  # fmt: skip
                    else:
                        ui.badge("not cloned on this machine", color=WARN)
                    ui.button("Update", on_click=lambda n=r.name: self.repo_action("update", n)
                              ).props("flat dense no-caps")  # fmt: skip
                    ui.button("Remove", on_click=lambda n=r.name: self.repo_action("remove", n)
                              ).props("flat dense no-caps color=negative")  # fmt: skip
                ui.label(f"{r.url} · licence: {r.licence[:80] or 'none found'}").classes(
                    "text-caption text-grey-7 q-ml-md"
                )
            with ui.row().classes("items-end q-gutter-md"):
                url = ui.input("Git URL", placeholder="https://github.com/<vendor>/<library>"
                               ).props("dense outlined").classes("w-96")  # fmt: skip
                ui.button("Add repository", icon="add",
                          on_click=lambda: self.repo_action("add", url.value or "")).props(
                    "no-caps outline"
                )  # fmt: skip

    async def apply(self, lib: dict) -> None:
        state, job = self.dashboard.state, self.job(lib["path"])
        if state.busy or job.look is None:
            return
        state.busy = "Adding the part to the library…"
        self.dashboard.redraw()
        try:
            label = f"part {job.look.record.name} into {Path(lib['path']).name}"
            written = await uitask.io_bound(
                lambda: fixes.apply(intake.plan(job.look, job.choice, text=libtext.filler(
                    standards.merge(config.load().libraries))), False, label)
            )
            job.done = (
                f"{job.look.record.name}: written to {len(written)} file(s) at {_now()}. "
                "'Undo last change' (top right) takes it back; press Rescan to see it below."
            )
            job.look, job.pictures, job.download = None, [], None
        except fixes.GateError as e:
            job.error = "Not written: " + "; ".join(e.problems)
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
        finally:
            state.busy = ""
            self.dashboard.redraw()

    def panel(self, lib: dict) -> None:
        job = self.job(lib["path"])
        active = bool(job.download or job.done or job.error or job.searched)
        with fold(self.dashboard, "part:" + lib["path"], "Find or add a part", "manage_search",
                  active):  # fmt: skip
            ui.label(
                "Search by manufacturer part number or by words - your libraries first, then "
                "KiCad's own, then LCSC / JLCPCB. Or drop in what you downloaded: a zip from "
                "SnapMagic, Component Search Engine or Ultra Librarian, or a single .kicad_sym / "
                ".kicad_mod file. Whatever the source, KiCad converts it, KiCadSanity checks "
                "that symbol, footprint and 3D model fit each other and this library, and "
                "nothing is written until you press Apply."
            ).classes("text-caption text-grey-7")
            if job.done:
                ui.label(job.done).classes("text-positive")
            if job.error:
                ui.label(job.error).classes("text-negative")
            with ui.row().classes("items-end q-gutter-md"):
                box = ui.input("Part number or words", value=job.query,
                               placeholder="LM358  /  mems microphone").props(
                    "dense outlined clearable"
                ).classes("w-96")  # fmt: skip
                box.on("keydown.enter", lambda: self.find(lib, box.value))
                ui.button("Search", icon="search",
                          on_click=lambda: self.find(lib, box.value)).props("no-caps")  # fmt: skip
            if job.searched:
                self._hits(lib, job)
            self.repositories()
            ui.separator().classes("q-my-sm")

            async def received(e) -> None:
                target = _uploads() / re.sub(r"[^\w.\-+]", "_", e.file.name)
                target.write_bytes(await e.file.read())
                job.download = target
                await self.look(lib)

            async def from_lcsc() -> None:
                number = (number_box.value or "").strip()
                if not lcsc.is_part_number(number):
                    ui.notify("An LCSC part number is C followed by digits, e.g. C21189",
                              type="warning")  # fmt: skip
                    return
                await self.fetch_lcsc(lib, number)

            with ui.row().classes("items-end q-gutter-md"):
                ui.upload(label="The download (.zip, .kicad_sym, .kicad_mod, .step)",
                          auto_upload=True, max_files=1, on_upload=received).props(
                    "flat bordered"
                ).classes("w-96")  # fmt: skip
                ui.label("or").classes("text-grey-7")
                self._recent_downloads(lib)
                ui.label("or").classes("text-grey-7")
                number_box = ui.input("LCSC part number", placeholder="C21189").props(
                    "dense outlined"
                ).classes("w-48")  # fmt: skip
                ui.button("Fetch from LCSC", icon="cloud_download", on_click=from_lcsc).props(
                    "no-caps outline"
                ).tooltip(
                    "Symbol, footprint and 3D model from LCSC / EasyEDA, converted by KiCad's "
                    "own importer. Nothing is written until you press Apply."
                )
            if job.look is not None:
                self._result(lib, job)

    def _elsewhere(self, query: str) -> None:
        """The vendors that need a login to download: open their search in a browser tab;
        the download then lands in Downloads, where 'Recent downloads' picks it up."""
        from urllib.parse import quote

        with ui.row().classes("items-center q-gutter-sm"):
            ui.label("Search elsewhere (opens in a new tab; downloads need their login):").classes(
                "text-caption text-grey-7"
            )
            for name, url in (
                ("SnapMagic", f"https://www.snapmagic.com/search?q={quote(query)}"),
                (
                    "Ultra Librarian",
                    f"https://app.ultralibrarian.com/search?queryText={quote(query)}",
                ),
                (
                    "Component Search Engine",
                    f"https://componentsearchengine.com/search?term={quote(query)}",
                ),
            ):
                ui.link(name, url, new_tab=True).classes("text-caption")

    def _recent_downloads(self, lib: dict) -> None:
        """Vendor zips that arrived in Downloads lately: one click to look at one."""
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            return
        import time
        import zipfile

        recent = []
        for path in sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[
            :40
        ]:
            if time.time() - path.stat().st_mtime > 14 * 86400:
                continue
            try:
                with zipfile.ZipFile(path) as z:
                    names = z.namelist()
            except zipfile.BadZipFile:
                continue
            if any(n.endswith((".kicad_sym", ".kicad_mod", ".lib")) for n in names):
                recent.append(path)
        if not recent:
            return
        options = {str(p): f"{p.name}  ({time.strftime('%d %b %H:%M', time.localtime(p.stat().st_mtime))})"  # noqa: E501
                   for p in recent[:12]}  # fmt: skip

        async def pick(e) -> None:
            if e.value:
                self.job(lib["path"]).download = Path(e.value)
                await self.look(lib)

        ui.select(options, label="Recent downloads with KiCad parts in them", on_change=pick).props(
            "dense outlined"
        ).classes("w-96").tooltip("Zips in your Downloads folder from the last two weeks that "
                                  "hold a symbol or footprint - pick one to look at it")  # fmt: skip  # noqa: E501

    def _hits(self, lib: dict, job: PartJob) -> None:
        for problem in job.search_problems:
            ui.label(problem).classes("text-warning")
        if job.query:
            self._elsewhere(job.query)
        if not job.hits:
            ui.label(f"Nothing found for '{job.query}'.").classes("text-grey-8")
            return
        local = [h for h in job.hits if h.tier in (search.YOURS, search.STOCK)]
        shared = [h for h in job.hits if h.tier == search.REPOS]
        online = [h for h in job.hits if h.tier == search.LCSC]
        if local:
            ui.label("Already here - nothing to add, use it from KiCad").classes(
                "text-subtitle2 q-mt-sm"
            )
            rows = [{"id": n, "where": h.tier, "use": f"{h.library}:{h.name}",
                     "footprint": h.footprint or "–", "about": h.detail}
                    for n, h in enumerate(local)]  # fmt: skip
            columns = [
                {"name": c, "label": label, "field": c, "align": "left"}
                for c, label in (("where", "Where"), ("use", "Symbol (library:name)"),
                                 ("footprint", "Footprint"), ("about", "Description"))
            ]  # fmt: skip
            ui.table(columns=columns, rows=rows, row_key="id", pagination=8).props(
                "dense flat wrap-cells"
            ).classes("w-full")
        if shared:
            ui.label("In your part repositories - 'Add…' takes the symbol, the footprint it "
                     "names and its 3D model through the same checks").classes(
                "text-subtitle2 q-mt-sm"
            )  # fmt: skip
            for h in shared:
                with ui.row().classes("items-center no-wrap q-gutter-sm"):
                    ui.button(
                        "Add…",
                        on_click=lambda where=h.library, n=h.name: self.fetch_repo(lib, where, n),
                    ).props("dense outline no-caps")
                    ui.label(h.name).classes("text-weight-medium").style("width: 18em")
                    ui.label(h.library).classes("text-caption text-grey-7").style("width: 26em")
                    ui.label(h.detail[:90]).classes("text-caption text-grey-7")
        if online:
            ui.label("At LCSC / JLCPCB - 'Add…' fetches symbol, footprint and 3D model, and "
                     "shows you what it found before anything is written").classes(
                "text-subtitle2 q-mt-sm"
            )  # fmt: skip
            for h in online:
                with ui.row().classes("items-center no-wrap q-gutter-sm"):
                    ui.button("Add…", on_click=lambda n=h.lcsc: self.fetch_lcsc(lib, n)).props(
                        "dense outline no-caps"
                    )
                    ui.link(h.lcsc, partlinks.lcsc_url(h.lcsc) or "#", new_tab=True).classes(
                        "text-caption").style("width: 7em").tooltip(h.detail or "LCSC's page")
                    ui.label(h.name).classes("text-weight-medium").style("width: 16em")
                    ui.label(f"{h.manufacturer} · {h.package}").classes("text-caption").style(
                        "width: 18em"
                    )
                    if h.stock is not None:
                        ui.badge(f"stock {h.stock}", color=GOOD if h.stock else MUTED)
                    if h.basic:
                        ui.badge("basic part", color="primary").tooltip(
                            "JLCPCB basic part: no extended-part fee in assembly"
                        )
                    ui.label(h.detail[:90]).classes("text-caption text-grey-7")

    async def place_model(self, lib: dict, footprint: str) -> None:
        """A 3D model that came on its own: hand it, with the footprint it is for, to 'Add a 3D
        model to a footprint' and show the placements there."""
        job = self.job(lib["path"])
        if not footprint or job.look is None or not job.look.bundle.models:
            ui.notify("Choose the footprint the model is for", type="warning")
            return
        adder = ModelAdder(self.dashboard)
        model_job = adder.job(lib["path"])
        model_job.footprint, model_job.step_file = footprint, job.look.bundle.models[0]
        job.download, job.look, job.pictures = None, None, []  # this panel has done its part
        self.dashboard.sub_tab["lib:" + lib["path"]] = "footprints"
        await adder.look(lib)

    def _model_alone(self, lib: dict, found) -> None:
        name = found.bundle.models[0].name
        footprints = lib.get("footprints", [])
        without = sorted(f["name"] for f in footprints if f.get("model_state") in ("none", ""))
        rest = sorted(f["name"] for f in footprints if f["name"] not in without)
        ui.label(f"{name} is a 3D model on its own. Which footprint is it for?").classes(
            "text-subtitle1 q-mt-sm"
        )
        ui.label(
            "The model goes INTO a footprint of this library, so every board that uses the "
            f"footprint gets it. The {len(without)} footprint(s) that have no 3D model yet are "
            "listed first."
        ).classes("text-caption text-grey-7")
        with ui.row().classes("items-end q-gutter-md"):
            only = without[0] if len(without) == 1 else None
            pick = ui.select(without + rest, label="Footprint", with_input=True, value=only)
            pick.classes("w-96")
            ui.button("Place it on this footprint", icon="view_in_ar",
                      on_click=lambda: self.place_model(lib, pick.value or "")).props(
                "no-caps"
            )  # fmt: skip
        ui.label(
            "Next you will see KiCad's pictures of the model on the footprint (under "
            "Footprints → 'Add a 3D model to a footprint') and pick the one that is right."
        ).classes("text-caption text-grey-7")

    def _result(self, lib: dict, job: PartJob) -> None:
        found = job.look
        b = found.bundle
        if b.models and not b.symbols and not b.footprints:
            self._model_alone(lib, found)
            return
        ui.label(
            f"{found.record.name} - from {b.vendor}: {len(b.symbols)} symbol file(s), "
            f"{len(b.footprints)} footprint(s), {len(b.models)} 3D model(s)"
        ).classes("text-subtitle1 q-mt-sm")
        for check in found.record.checks:
            with ui.row().classes("items-center no-wrap"):
                ui.badge(check.status, color=STATUS_COLOR.get(check.status, MUTED))
                ui.label(f"{check.id}: {check.text}").classes("text-caption")
        for note in found.notes + [
            f"already in this library, identical: {a}" for a in found.already
        ]:
            ui.label(f"note: {note}").classes("text-caption text-grey-7")
        if found.record.blocked:
            ui.label("This part cannot be added - see the failed check above.").classes(
                "text-negative"
            )
            return
        if found.placements:
            ui.label("The 3D model on the footprint - which picture is right?").classes(
                "text-subtitle2 q-mt-sm"
            )
            if found.pad_one:
                ui.label(f"Pad 1 is at the {found.pad_one} of each picture.").classes(
                    "text-caption text-grey-7"
                )
            with ui.row().classes("q-gutter-md"):
                for number, placement in enumerate(found.placements, start=1):
                    chosen = job.choice == number
                    with ui.card().classes("q-pa-sm" + (" bg-green-1" if chosen else "")):
                        ui.label(f"{number}. {placement.label}").classes("text-subtitle2")
                        with ui.row().classes("q-gutter-xs"):
                            for picture in job.pictures:
                                if picture.placement is placement:
                                    ui.image(picture.path).classes("w-64").props("fit=contain")
                        ui.button(
                            "Chosen" if chosen else "This one", icon="check",
                            on_click=lambda n=number: self.choose(lib, n),
                        ).props("no-caps" + ("" if chosen else " outline"))  # fmt: skip
        plan = intake.plan(found, job.choice)
        ui.separator().classes("q-my-sm")
        ui.label("Preview - nothing has been written yet").classes("text-subtitle1")
        ui.label(
            "When it is added, a resistor's, capacitor's or inductor's Value becomes its value "
            "and an empty Description is filled in from the distributor's listing."
        ).classes("text-caption text-grey-7")
        if plan.empty:
            ui.label("Nothing to add: the library already has all of it.").classes("text-grey-8")
            return
        for action in plan.actions:
            ui.label(f"• {action.target}: {action.description}").classes("text-caption")
        problems = fixes.gate_problems(list(plan.edits)) + write_blockers(lib)
        if problems:
            with ui.card().classes("bg-orange-1 w-full"):
                ui.label("This cannot be written yet:")
                for problem in problems:
                    ui.label(f"• {problem}")
        button = ui.button("Add it to the library", icon="save",
                           on_click=lambda: self.apply(lib)).props("no-caps")  # fmt: skip
        button.tooltip("An undo copy is taken first: 'Undo last change' (top right)")
        if problems:
            button.disable()


def _now() -> str:
    from datetime import datetime

    return f"{datetime.now():%H:%M}"
