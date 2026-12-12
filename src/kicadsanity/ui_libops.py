"""The dashboard side of library operations: a 'Resolve…' dialog for a duplicate or table
finding - choose, evaluate (nothing written), see exactly what changes and who is relinked,
then make it."""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import catalogue, config, fixes, libops, register, uitask

RESOLVABLE = {"L-DUP-01", "L-DUP-03", "L-DUP-04", "L-REG-03", "L-USE-01"}


def _build_catalogue():
    cfg = config.load()
    from .kicadenv import discover

    return catalogue.build(discover(), cfg.libraries, config.discover_projects(cfg))


class Resolver:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def open(self, issue: dict) -> None:
        if issue["check"] == "L-REG-03":
            self._table_dialog(issue)
        else:
            self._duplicate_dialog(issue)

    # .. duplicates ..

    def _duplicate_dialog(self, issue: dict) -> None:
        ev = issue["evidence"]
        state = {"plan": None, "cat": None, "entities": []}
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 900px"):
            ui.label(issue["target"]).classes("text-h6")
            ui.label(issue["message"]).classes("text-caption")
            ui.separator()
            what, why = libops.IMPROVEMENTS[
                "F-RENAME" if issue["check"] == "L-DUP-03" else "F-MERGE"
            ]
            ui.label(what).classes("text-subtitle2")
            ui.label(why).classes("text-caption text-grey-8")
            keeper = ui.radio([], value=None).props("dense")
            remove = ui.checkbox("Also remove the other copies (files only if git can restore them)",  # noqa: E501
                                 value=issue["check"] != "L-DUP-03")  # fmt: skip
            new_name = ui.input("New name for the chosen one (rename instead of merge)").classes(
                "w-full"
            )
            if issue["check"] != "L-DUP-03":
                new_name.visible = False
            out = ui.column().classes("w-full")

            async def load() -> None:
                state["cat"] = await uitask.io_bound(_build_catalogue)
                by_key = state["cat"].by_key()
                state["entities"] = [by_key[k] for k in ev.get("places", []) if k in by_key]
                options = {
                    e.key: f"{e.name} in {Path(e.root).name}/{e.sub_library}"
                    + (f" ({', '.join(e.nicknames)})" if e.nicknames else " (not registered)")
                    + " - "
                    + (state["cat"].used_by_text(e) or "used by no known board")
                    for e in state["entities"]
                }
                keeper.set_options(options, value=next(iter(options), None))
                keeper.props("dense")

            async def evaluate() -> None:
                out.clear()
                with out, ui.row().classes("items-center q-gutter-sm"):
                    ui.spinner(size="sm")
                    ui.label(
                        "Working out exactly what would change - nothing is written. This "
                        "re-reads every library and board: 10-30 seconds."
                    ).classes("text-caption")
                cat, entities = state["cat"], state["entities"]
                keep = next((e for e in entities if e.key == keeper.value), None)
                if keep is None:
                    return
                if issue["check"] == "L-DUP-03":
                    plan = await uitask.io_bound(
                        libops.plan_rename, cat, self.dashboard.env, keep, new_name.value or ""
                    )
                else:
                    others = [e for e in entities if e.key != keep.key]
                    plan = await uitask.io_bound(
                        libops.plan_merge, cat, self.dashboard.env, keep, others, remove.value
                    )
                state["plan"] = plan
                out.clear()
                with out:
                    ui.label("What would change - nothing has been written:").classes(
                        "text-subtitle2"
                    )
                    for a in plan.actions:
                        ui.label(f"• {a.target}: {a.description}").classes("text-caption")
                    for s in plan.skipped:
                        ui.label(f"• {s.target}: {s.description}").classes(
                            "text-caption text-warning"
                        )
                    problems = fixes.gate_problems(list(plan.edits) + plan.deletes)
                    problems += [
                        f"{n}: it will not be deleted" for n in fixes.git_notes(plan.deletes)
                    ]
                    for p in problems:
                        ui.label(f"• {p}").classes("text-caption text-negative")
                    if plan.empty:
                        ui.label("Nothing to make.").classes("text-grey-8")
                    elif not problems:
                        ui.button("Make it", icon="build", on_click=make).props("no-caps")

            async def make() -> None:
                plan = state["plan"]
                try:
                    written = await uitask.io_bound(
                        fixes.apply, plan, False, f"library: {issue['target']}"
                    )
                    ui.notify(
                        f"Done: {len(written)} file(s) written. 'Undo last change' takes it back."
                    )
                except fixes.GateError as e:
                    ui.notify(
                        "Not done: " + "; ".join(e.problems), type="negative", multi_line=True
                    )
                    return
                dialog.close()
                await self.dashboard.rescan()

            with ui.row():
                ui.button("Work out what would change", icon="fact_check", on_click=evaluate).props(
                    "outline no-caps"
                )
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()
        ui.timer(0.05, load, once=True)

    # .. KiCad's library list ..

    def _table_dialog(self, issue: dict) -> None:
        ev = issue["evidence"]
        kind = "symbol" if issue["target"].startswith("symbol") else "footprint"
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 800px"):
            ui.label(issue["target"]).classes("text-h6")
            ui.label(issue["message"]).classes("text-caption")
            what, why = libops.IMPROVEMENTS["F-TABLE"]
            ui.label(what).classes("text-subtitle2")
            ui.label(why).classes("text-caption text-grey-8")
            action = ui.radio(
                {"remove": "Remove the entry", "repoint": "Point it at:"}, value="remove"
            )
            target = ui.input("Folder or file (a ${VARIABLE} path is fine)").classes("w-full")
            out = ui.column().classes("w-full")

            async def evaluate() -> None:
                out.clear()
                with out, ui.row().classes("items-center q-gutter-sm"):
                    ui.spinner(size="sm")
                    ui.label(
                        "Working out exactly what would change - nothing is written. This "
                        "re-reads every library and board: 10-30 seconds."
                    ).classes("text-caption")
                cat = await uitask.io_bound(_build_catalogue)
                plan = libops.plan_table(
                    cat, self.dashboard.env, kind, ev["nickname"], action.value, target.value or ""
                )
                out.clear()
                with out:
                    for n in plan.notes:
                        ui.label(f"• {n}").classes("text-caption")
                    for p in plan.problems:
                        ui.label(f"• {p}").classes("text-caption text-negative")
                    running = register.kicad_running()
                    if running:
                        ui.label(f"• KiCad is running ({', '.join(running)}): close it first - it "
                                 "rewrites its library list when it exits").classes("text-caption text-negative")  # fmt: skip  # noqa: E501
                    if plan.ok and not running:

                        async def make() -> None:
                            try:
                                await uitask.io_bound(libops.apply_table, plan)
                                ui.notify("KiCad's library list changed (a backup is beside it).")
                            except RuntimeError as e:
                                ui.notify(f"Not done: {e}", type="negative", multi_line=True)
                                return
                            dialog.close()
                            self.dashboard.env_reset()
                            await self.dashboard.rescan()

                        ui.button(
                            "Yes, change KiCad's library list", icon="build", on_click=make
                        ).props("no-caps")

            with ui.row():
                ui.button("Work out what would change", icon="fact_check", on_click=evaluate).props(
                    "outline no-caps"
                )
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()
