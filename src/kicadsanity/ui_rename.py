"""'Rename / move…' on a project's page: a new name (and, if wanted, another folder), what
exactly changes worked out as you type, then made in one go - 'Undo last change' takes it back."""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import config, rename_project, uitask
from .fixes import GateError


class RenameDialog:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def open(self, p: dict) -> None:
        pro = Path(p["path"])
        here = str(pro.parent.parent)
        places = list(dict.fromkeys([here, *(str(r) for r in config.load().roots)]))
        held = {"plan": None, "asked": 0}
        with self.dashboard.overlay:
            with (
                ui.dialog().props("persistent") as dialog,
                ui.card().classes("w-full").style("max-width: 800px"),
            ):
                ui.label(f"Rename {pro.stem}").classes("text-h6")
                ui.label(
                    "Its files, its folder and every place inside them that names it (KiCad "
                    "keeps the reference designators under the project's name) - and "
                    "KiCadSanity's own records of it. Nothing is written until you press "
                    "'Rename it'; 'Undo last change' takes it back."
                ).classes("text-caption text-grey-8")
                name = ui.input("New name", value=pro.stem).classes("w-full").mark("new-name")
                where = ui.select(
                    places, value=here, label="In the folder", new_value_mode="add-unique",
                    with_input=True,
                ).classes("w-full").tooltip(
                    "Where it is now, or one of the folders KiCadSanity scans for projects - "
                    "or type another folder"
                )  # fmt: skip
                same_folder = ui.checkbox(
                    "Its folder takes the new name too", value=True
                ).mark("rename-folder")
                out = ui.column().classes("w-full")
                with ui.row():
                    go = ui.button("Rename it", icon="drive_file_rename_outline").props("no-caps")
                    go.mark("rename-it").disable()
                    ui.button("Close", on_click=dialog.close).props("flat no-caps")

            async def work_out() -> None:
                held["asked"] += 1
                asked = held["asked"]
                plan = await uitask.io_bound(
                    rename_project.plan_rename,
                    pro, name.value or "", Path(where.value or here), bool(same_folder.value),
                )  # fmt: skip
                if asked != held["asked"]:  # typed on since: that answer is the one to show
                    return
                held["plan"] = plan
                out.clear()
                with out:
                    if plan.problems:
                        for problem in plan.problems:
                            ui.label(f"• {problem}").classes("text-negative")
                        go.disable()
                        return
                    ui.label(f"→ {plan.new_pro}").classes("text-weight-medium")
                    for line in plan.changes:
                        ui.label(f"• {line}").classes("text-caption")
                    if plan.left:
                        ui.label("Still names the old name - not changed:").classes(
                            "text-caption text-grey-7 q-mt-sm"
                        )
                        for line in plan.left:
                            ui.label(f"• {line}").classes("text-caption text-grey-7")
                go.enable()

            async def make() -> None:
                plan = held["plan"]
                if plan is None:
                    return
                go.disable()
                try:
                    new = await uitask.io_bound(rename_project.apply_rename, plan)
                except GateError as e:
                    out.clear()
                    with out:
                        ui.label("Not done:").classes("text-negative")
                        for problem in e.problems:
                            ui.label(f"• {problem}").classes("text-negative")
                    return
                dialog.close()
                self._follow(p["path"], str(new))
                ui.notify(f"Renamed to {new.stem}. 'Undo last change' (top right) takes it back.")
                await self.dashboard.rescan()

            for element in (name, where, same_folder):
                element.on_value_change(work_out)
            go.on_click(make)
        dialog.open()

    def _follow(self, old: str, new: str) -> None:
        """The page keeps showing the project under its new path."""
        state = self.dashboard.state
        old_key, new_key = "pro:" + old, "pro:" + new
        state.open_tabs[:] = [new_key if k == old_key else k for k in state.open_tabs]
        if self.dashboard.active == old_key:
            self.dashboard.active = new_key
        for held in (state.plans, state.plan_args, state.fix_results, state.stamps):
            held.pop(old, None)
