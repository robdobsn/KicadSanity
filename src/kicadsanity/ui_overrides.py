"""The dashboard side of project overrides: a dialog that evaluates an override, a fold-back
or a drop, shows exactly what changes, and makes it."""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import fixes, overrides, uitask

IMPROVEMENTS = {
    "F-OVERRIDE": (
        "Change it for this board only",
        "For when this board needs it to differ from the library's. A copy goes into a "
        "library inside this project (the lib/ folder, which the project's own library table "
        "calls 'Local'); this board uses the copy, which you then edit in KiCad, and your "
        "reason is noted. The library and every other board stay as they are. The Issues tab "
        "keeps showing how the copy differs, and says when the library's version changes.",
    ),
    "F-FOLD-BACK": (
        "Make this board's version the library's",
        "Every board then gets this board's version, and this board goes back to using the "
        "library. A shared library is changed on a branch.",
    ),
    "F-DROP-OVERRIDE": (
        "Go back to the library's version",
        "This board's copy is removed and its parts use the library's version again.",
    ),
}


class OverrideDialog:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def open(self, pro: str, action: str, kind: str, lib_id: str) -> None:
        what, why = IMPROVEMENTS[action]
        state: dict = {"plan": None}
        with ui.dialog() as dialog, ui.card().classes("w-full").style("max-width: 820px"):
            ui.label(f"{what}: {lib_id}").classes("text-h6")
            ui.label(why).classes("text-caption text-grey-8")
            reason = ui.input("Why (kept with the project)").classes("w-full")
            reason.visible = action == "F-OVERRIDE"
            out = ui.column().classes("w-full")

            async def evaluate() -> None:
                out.clear()
                with out, ui.row().classes("items-center q-gutter-sm"):
                    ui.spinner(size="sm")
                    ui.label(
                        "Working out exactly what would change - nothing is written. This "
                        "re-reads every library and board: 10-30 seconds."
                    ).classes("text-caption")
                env = self.dashboard.env
                if action == "F-OVERRIDE":
                    plan = await uitask.io_bound(
                        overrides.plan_override, env, Path(pro), kind, lib_id, reason.value or ""
                    )
                elif action == "F-FOLD-BACK":
                    plan = await uitask.io_bound(overrides.plan_fold_back, env, Path(pro), lib_id)
                else:
                    plan = await uitask.io_bound(overrides.plan_drop, env, Path(pro), lib_id)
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
                try:
                    written = await uitask.io_bound(
                        fixes.apply, state["plan"], False, f"{what}: {lib_id}"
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
                await self.dashboard.rescan_project(pro, keep_rules=False)

            with ui.row():
                ui.button("Work out what would change", icon="fact_check", on_click=evaluate).props(
                    "outline no-caps"
                )
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()
