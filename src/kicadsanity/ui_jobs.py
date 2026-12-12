"""What a person sees of a job (``jobs``): a line on the library's or project's page, and a
dialog that shows its present stage. Neither owns the job - closing the dialog, redrawing the
page or reloading the tab loses nothing.

The dialog is *persistent* (a click beside it or Escape does not close it) and is created
outside the part of the page that is redrawn, so a rescan underneath does not take it away.
"""

from __future__ import annotations

from nicegui import background_tasks, ui

from . import jobs as jobs_mod
from . import settle
from .jobs import CAN, CANNOT, DONE, FAILED, MAKING, NOTHING, UNDONE, WORKING, Job

ICON = {
    CAN: ("play_circle", "primary"),
    CANNOT: ("error_outline", "negative"),
    NOTHING: ("check_circle", "grey-6"),
    DONE: ("check_circle", "positive"),
    FAILED: ("error_outline", "negative"),
    UNDONE: ("undo", "grey-6"),
}
POLL_SECONDS = 0.3


class JobViews:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    @property
    def jobs(self) -> jobs_mod.Jobs:
        return self.dashboard.state.jobs

    # .. starting ..

    def start(self, job: Job, build_catalogue) -> Job:
        """Register the job, start working it out in the server, and show it."""
        added = self.jobs.add(job)
        if added is job:  # (a running job with this key is shown instead of started twice)
            job.build_catalogue = build_catalogue
            background_tasks.create(jobs_mod.evaluate(job, build_catalogue))
        self.open(added)
        return added

    # .. the line on the page ..

    def card(self, scope: str) -> None:
        """One row per job of this library / project. Call inside a refreshable."""
        mine = self.jobs.for_scope(scope)
        if not mine:
            return
        with ui.card().classes("w-full bg-blue-1 q-my-sm").mark("jobs"):
            for job in mine:
                with ui.row().classes("items-center no-wrap w-full"):
                    if job.busy:
                        ui.spinner(size="sm")
                    else:
                        icon, colour = ICON[job.stage]
                        ui.icon(icon, color=colour, size="sm")
                    ui.label(f"{job.title}: {job.sentence}").classes("col")
                    flat = "flat dense no-caps"
                    ui.button(
                        "Open", icon="open_in_full", on_click=lambda j=job: self.open(j)
                    ).props(flat)
                    ui.button(
                        "Dismiss", icon="close", on_click=lambda j=job: self.dismiss(j)
                    ).props(flat)

    def dismiss(self, job: Job) -> None:
        self.jobs.dismiss(job)
        self.dashboard.jobs_card.refresh()

    # .. the dialog ..

    def open(self, job: Job) -> None:
        seen = {"version": -1}
        with self.dashboard.overlay:
            with (
                ui.dialog().props("persistent") as dialog,
                ui.card().classes("w-full").style("max-width: 900px"),
            ):
                with ui.row().classes("items-center w-full no-wrap"):
                    ui.label(job.title).classes("text-h6 col")
                    ui.button(icon="close", on_click=dialog.close).props("flat round dense")
                ui.label(job.why).classes("text-caption text-grey-8")
                out = ui.column().classes("w-full")

                def draw() -> None:
                    if seen["version"] == job.version:
                        return
                    seen["version"] = job.version
                    out.clear()
                    with out:
                        self._stage(job, dialog)

                ui.timer(POLL_SECONDS, draw)
                draw()
        dialog.open()

    def _close_row(self, dialog, *extra) -> None:
        with ui.row():
            for label, icon, action, props in extra:
                ui.button(label, icon=icon, on_click=action).props(props)
            ui.button("Close", on_click=dialog.close).props("flat no-caps")

    def _conflicts(self, job: Job, conflicts: list, check_again) -> None:
        """Parts of the same name that are not the same: what differs, which copy is better,
        and the choice - already made as advised, changeable here before anything is written."""
        with ui.card().classes("w-full bg-blue-1").mark("conflicts"):
            ui.label(f"Same name, different copy - your call ({len(conflicts)})").classes(
                "text-subtitle2"
            )
            ui.label(
                "The library already has a part of this name, and it is not the same as the "
                "one coming in. Each is settled as advised below unless you choose otherwise; "
                "what is dropped stays in git."
            ).classes("text-caption text-grey-8")
            for c in conflicts:

                def choose(value: str, c=c, name=None) -> None:
                    job.choices[c.key] = (value, name.value if name else c.new_name)
                    check_again()

                with ui.column().classes("w-full q-mt-sm"):
                    ui.label(f"{c.name}  ·  from {c.source} into {c.target}").classes(
                        "text-weight-medium"
                    )
                    ui.label(c.advice).classes("text-caption")
                    for d in c.differences[:4]:
                        ui.label(f"• {d}").classes("text-caption text-grey-8")
                    if len(c.differences) > 4:
                        ui.label(f"… and {len(c.differences) - 4} more").classes(
                            "text-caption text-grey-8"
                        )
                    with ui.row().classes("items-center no-wrap"):
                        radio = ui.radio(settle.CHOICES, value=c.choice).props("inline dense")
                        name = ui.input("New name", value=c.new_name).props("dense")
                        name.set_visibility(c.choice == settle.BOTH)
                    radio.on_value_change(lambda e, c=c, name=name: choose(e.value, c, name))
                    name.on("blur", lambda _, c=c, name=name: choose(settle.BOTH, c, name))
                    for f, v in c.fills:
                        ui.label(f"• and the kept copy's {f} is set to {v}").classes(
                            "text-caption text-positive"
                        )

    def _stage(self, job: Job, dialog) -> None:
        stage = job.stage
        plan = job.evaluation.plan if job.evaluation else None
        carries_on = "You can close this and come back: it carries on, and the page shows it."

        def check_again() -> None:
            job.version += 1
            background_tasks.create(jobs_mod.evaluate(job, job.build_catalogue))

        def make_it() -> None:
            background_tasks.create(jobs_mod.make(job, self.jobs))

        async def undo_it() -> None:
            problems = await jobs_mod.undo_job(job, self.jobs)
            if problems:
                ui.notify("Not undone: " + "; ".join(problems), type="warning", multi_line=True)

        again = ("Check again", "refresh", check_again, "no-caps")
        if stage == WORKING:
            with ui.row().classes("items-center q-gutter-sm"):
                ui.spinner(size="sm")
                ui.label(
                    "Working out exactly what would change - nothing is written."
                    + (" This re-reads every library and board: 10-30 seconds."
                       if job.needs_catalogue else "")
                ).classes("text-caption")  # fmt: skip
            ui.label(carries_on).classes("text-caption text-grey-7")
            self._close_row(dialog)
        elif stage == NOTHING:
            ui.label("Nothing needs to change").classes("text-subtitle1")
            ui.label("Everything here is already where it belongs.").classes("text-caption")
            self._close_row(dialog)
        elif stage == CANNOT:
            ui.label("Cannot be made yet").classes("text-subtitle1 text-negative")
            for r in job.reasons[:30]:
                ui.label(f"• {r}").classes("text-caption text-negative")
            if len(job.reasons) > 30:
                ui.label(f"… and {len(job.reasons) - 30} more").classes("text-caption")
            ui.label(
                "Sort that out (in KiCad, in git or in the library folder), then check again."
            ).classes("text-caption text-grey-8")
            self._close_row(dialog, again)
        elif stage == CAN:
            ui.label("Can be made").classes("text-subtitle1 text-positive")
            files = len(plan.edits) + len(plan.deletes)
            ui.label(
                f"{len(plan.actions)} change(s) in {files} file(s). Nothing has been written yet."
            ).classes("text-caption")
            if plan.conflicts:
                self._conflicts(job, plan.conflicts, check_again)
            with ui.scroll_area().style("max-height: 40vh").classes("w-full"):
                for a in plan.actions[:200]:
                    ui.label(f"• {a.target}: {a.description}").classes("text-caption")
                if len(plan.actions) > 200:
                    ui.label(f"… and {len(plan.actions) - 200} more").classes("text-caption")
                if plan.skipped:
                    ui.label(
                        f"Left as they are ({len(plan.skipped)}) - everything else is made:"
                    ).classes("text-caption text-weight-medium q-mt-sm")
                for a in plan.skipped:
                    ui.label(f"• {a.target}: {a.description}").classes("text-caption text-warning")
                for n in job.evaluation.notes:
                    ui.label(f"• {n}").classes("text-caption text-grey-7")
            with ui.row():
                ui.button(job.evaluation.make_label, icon="build", on_click=make_it).props(
                    "no-caps"
                ).mark("make")
                ui.button("Check again", icon="refresh", on_click=check_again).props("flat no-caps")
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        elif stage == MAKING:
            with ui.row().classes("items-center q-gutter-sm"):
                ui.spinner(size="sm")
                ui.label("Making it…").classes("text-caption")
            ui.label(carries_on).classes("text-caption text-grey-7")
            self._close_row(dialog)
        elif stage == FAILED:
            ui.label("Not done").classes("text-subtitle1 text-negative")
            for r in job.reasons:
                ui.label(f"• {r}").classes("text-caption text-negative")
            self._close_row(dialog, again)
        elif stage == DONE:
            ui.label(f"Done at {job.at} - {len(job.written)} file(s) written").classes(
                "text-subtitle1 text-positive"
            )
            with ui.scroll_area().style("max-height: 30vh").classes("w-full"):
                for path in job.written[:60]:
                    ui.label(f"• {path}").classes("text-caption")
                if len(job.written) > 60:
                    ui.label(f"… and {len(job.written) - 60} more").classes("text-caption")
            if plan is not None and plan.skipped:
                ui.label(f"Left as they were ({len(plan.skipped)}):").classes(
                    "text-caption text-weight-medium"
                )
                for a in plan.skipped[:30]:
                    ui.label(f"• {a.target}: {a.description}").classes("text-caption text-warning")
            ui.label(
                "The page is being scanned again by itself. Next: look at it in KiCad. If it "
                "is right, this is a good moment to commit. If not, undo it here."
            ).classes("text-caption text-grey-8")
            with ui.row():
                ui.button("Undo this", icon="undo", on_click=undo_it).props("outline no-caps")
                ui.button("Back to the list", icon="arrow_back", on_click=dialog.close).props(
                    "no-caps"
                )
        elif stage == UNDONE:
            ui.label(f"Undone at {job.at}").classes("text-subtitle1")
            ui.label("The files are as they were before. The page is being scanned again.").classes(
                "text-caption"
            )
            self._close_row(dialog, again)
