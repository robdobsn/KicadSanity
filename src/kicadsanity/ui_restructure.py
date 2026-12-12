"""The restructure page: the ordered steps for a library, the next one live, each evaluated
before it is made. Reuses the dialogs the steps already have (manifest, split, consolidate,
embed) and adds the legacy and register steps."""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import (
    catalogue,
    config,
    fixes,
    libops,
    manifest,
    register,
    restructure,
    ui_manifest,
    ui_parts,
    uitask,
)  # fmt: skip


def _build():
    cfg = config.load()
    from .kicadenv import discover

    return catalogue.build(discover(), cfg.libraries, config.discover_projects(cfg))


class RestructurePanel:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def card(self, lib: dict) -> None:
        steps = restructure.steps_for(lib)
        nxt = restructure.next_step(steps)
        if restructure.is_canonical(lib):
            ui.label(
                "Structure: canonical (one symbol per file, 3D models as linked library "
                "files, everything registered)."
            ).classes("text-positive")
            left = steps[-1]
            if left.items:
                with ui.expansion(f"{left.title} ({len(left.items)})", icon="rule").classes(
                    "w-full"
                ):
                    ui.label(left.why).classes("text-caption text-grey-8")
                    for i in left.items:
                        ui.label(f"• {i['target']}: {i['message']}").classes("text-caption")
            return
        stale = lib.get("library") in self.dashboard.state.stale_libs
        with ui.card().classes("bg-orange-1 w-full"):
            ui.label("Restructure: this library is not in the canonical form yet").classes(
                "text-subtitle2"
            )
            if stale:
                with ui.row().classes("items-center q-gutter-sm bg-red-1 q-pa-sm w-full"):
                    ui.icon("update", color="negative")
                    ui.label(
                        "This page is out of date: the library changed on disk since it was "
                        "scanned (a command-line step, KiCad, or git). The steps below may be "
                        "wrong - press Rescan first."
                    )
                    ui.button(
                        "Rescan", icon="refresh", on_click=lambda: self.dashboard.rescan()
                    ).props("dense no-caps")
            ui.label(
                "One symbol per file (a .kicad_symdir), one footprint per file with its 3D "
                "model embedded, a manifest, every sub-library registered under its folder "
                "name. The steps below run in order; each is evaluated and shown before it "
                "is made, and each has its own undo. Until they are done, adding parts or "
                "models here waits; reports, board work and undo do not."
            ).classes("text-caption text-grey-8")
            for s in steps:
                if s.key == "report":
                    continue
                state = "done" if s.done else ("next" if nxt is s else "waiting")
                icon = {"done": "check_circle", "next": "play_circle", "waiting": "schedule"}[state]
                colour = {"done": "positive", "next": "primary", "waiting": "grey-6"}[state]
                with ui.row().classes("items-center no-wrap"):
                    ui.icon(icon, color=colour, size="sm")
                    ui.label(s.title).classes(
                        "text-weight-medium" if state == "next" else "text-grey-7"
                    )
                    if s.items and state != "done":
                        ui.label(f"({len(s.items)})").classes("text-caption text-grey-7")
                    if state == "next" and not stale:
                        ui.button("Do this step…", icon="build",
                                  on_click=lambda s=s: self.run(lib, s)).props("dense no-caps")  # fmt: skip  # noqa: E501
                if state == "next":
                    ui.label(s.why).classes("text-caption text-grey-8 q-ml-lg")
                    ui.label(
                        "'Do this step…' first works out exactly what would change and shows it - "
                        "nothing is written until you then press 'Make it'. A step with several "
                        "entries can be done all in one go. Afterwards the page is scanned again "
                        "by itself and the next step becomes available here."
                    ).classes("text-caption q-ml-lg")
                    if s.note:
                        ui.label(s.note).classes("text-caption text-grey-7 q-ml-lg")
            left = steps[-1]
            if left.items:
                ui.label(
                    f"Afterwards, {len(left.items)} thing(s) are yours to decide (stock copies, "
                    "unused parts, loose files) - they are listed once the steps are done."
                ).classes("text-caption text-grey-7 q-mt-sm")

    def run(self, lib: dict, step) -> None:
        panel = ui_manifest.ManifestPanel(self.dashboard)
        if step.key == "manifest":
            with self.dashboard.overlay:  # not inside the page: a redraw would cancel it
                ui.timer(0.05, lambda: panel.propose(lib), once=True)
        elif step.key == "split":
            self._pick(lib, step, lambda i: panel.split(lib, i),
                       lambda items: panel.split_all(lib, items))  # fmt: skip
        elif step.key == "consolidate":
            self._pick(lib, step, lambda i: panel.consolidate(lib, i),
                       lambda items: panel.consolidate_all(lib, items))  # fmt: skip
        elif step.key == "link":
            self._link(lib)
        elif step.key == "legacy":
            self._legacy(lib)
        elif step.key == "register":
            self._register(lib)

    def _pick(self, lib: dict, step, one, every) -> None:
        """A step with several findings: all of them in one go, or one chosen from the list."""
        if len(step.items) == 1:
            one(step.items[0])
            return
        n = len(step.items)
        with (
            ui.dialog().props("persistent") as dialog,
            ui.card().classes("w-full").style("max-width: 760px"),
        ):
            dialog.move(self.dashboard.overlay)  # a page redraw must not take it away
            ui.label(step.title).classes("text-h6")
            ui.button(
                f"Do all {n} in one go", icon="playlist_play",
                on_click=lambda: (dialog.close(), every(list(step.items))),
            ).props("no-caps").mark("do-all")  # fmt: skip
            ui.label(
                "Worked out once, shown once, made with one press: one undo entry for all of "
                "it. Anything that cannot be made is listed with its reason and left as it is."
            ).classes("text-caption text-grey-8")
            ui.separator()
            ui.label("Or one at a time - each is its own plan and undo entry:").classes(
                "text-caption text-grey-8"
            )
            with ui.scroll_area().style("max-height: 45vh").classes("w-full"):
                for issue in step.items:
                    ui.button(
                        f"{issue['target']} - {issue['message'][:70]}…",
                        on_click=lambda i=issue: (dialog.close(), one(i)),
                    ).props("flat no-caps align=left").classes("w-full")
            ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()

    def _link(self, lib: dict) -> None:
        """A job like the other steps: worked out and shown first, then made on 'Make it'.
        (It used to run off a timer inside the page - the page redraw it started deleted the
        timer and so cancelled it: 2026-10-01, 'it just blips the UI'.)"""
        from .ui import library_job_files

        root = Path(lib["path"])
        job = self.dashboard.LIBRARY_JOBS["L-STR-04"]
        env = self.dashboard.env

        def evaluate(_cat) -> ui_manifest.Evaluation:
            plan = fixes.plan_library_link(library_job_files(lib, job), root, env)
            return ui_manifest.Evaluation(plan, ui_parts.shared_branch(lib))

        def make(plan: fixes.FixPlan) -> list:
            return fixes.apply(plan, False, f"{job['label']} in {lib['library']}")

        ui_manifest.ManifestPanel(self.dashboard).improvement(
            restructure.TITLES["link"], job["why"], evaluate, make, catalogue=False,
            scope=lib["path"], key=f"{lib['path']}|link",
        )  # fmt: skip

    def _legacy(self, lib: dict) -> None:
        root = Path(lib["path"])
        m = manifest.read(root)
        choices: dict = {}  # parts of the same name: what the person chose (the dialog)

        def evaluate(cat) -> ui_manifest.Evaluation:
            if m is None or not m.symbol_target.endswith(".kicad_symdir"):
                return ui_manifest.Evaluation(
                    fixes.FixPlan(project="libraries"),
                    ["the manifest must name a .kicad_symdir symbol target first"],
                )
            plan = libops.plan_legacy(
                cat, self.dashboard.env, root, root / m.symbol_target, choices
            )
            return ui_manifest.Evaluation(plan)

        def make(plan: fixes.FixPlan) -> list:
            return fixes.apply(plan, False, f"legacy files of {root.name}")

        ui_manifest.ManifestPanel(self.dashboard).improvement(
            restructure.TITLES["legacy"], restructure.WHY["legacy"], evaluate, make,
            scope=lib["path"], key=f"{lib['path']}|legacy", choices=choices,
        )  # fmt: skip

    def _register(self, lib: dict) -> None:
        root = Path(lib["path"])
        with (
            ui.dialog().props("persistent") as dialog,
            ui.card().classes("w-full").style("max-width: 800px"),
        ):
            dialog.move(self.dashboard.overlay)  # a page redraw must not take it away
            ui.label(restructure.TITLES["register"]).classes("text-h6")
            ui.label(restructure.WHY["register"]).classes("text-caption text-grey-8")
            plan = libops.plan_register(self.dashboard.env, root, lib)
            for file_name, nick, uri in plan.rows:
                ui.label(f"• {file_name}: '{nick}' -> {uri}").classes("text-caption")
            if plan.variable_is_new and plan.rows:
                ui.label(f"• kicad_common.json: {plan.variable} = {root}").classes("text-caption")
            for p in plan.problems:
                ui.label(f"• {p}").classes("text-caption text-negative")
            running = register.kicad_running()
            if running:
                ui.label(
                    f"• KiCad is running ({', '.join(running)}): close it first - it rewrites "
                    "its library list when it exits"
                ).classes("text-caption text-negative")
            if not plan.rows:
                ui.label("Nothing to register.").classes("text-grey-8")

            async def make() -> None:
                try:
                    await uitask.io_bound(register.apply_registration, plan)
                    ui.notify("Registered (backups are beside KiCad's table files).")
                except RuntimeError as e:
                    ui.notify(f"Not done: {e}", type="negative", multi_line=True)
                    return
                dialog.close()
                self.dashboard.env_reset()
                await self.dashboard.rescan()

            with ui.row():
                if plan.needed and not running:
                    ui.button(
                        "Yes, change KiCad's library list", icon="build", on_click=make
                    ).props("no-caps")
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()
