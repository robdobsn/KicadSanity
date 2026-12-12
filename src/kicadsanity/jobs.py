"""Improvements as jobs that live in the server, not in a dialog.

A job is one evaluated improvement: it is worked out (nothing written), then it *can be made*
or *cannot be made yet*, then - once the person says so - it is made and *done*. The job
carries on and keeps its result whatever happens to the browser: a closed dialog, a redrawn
page, a reloaded tab. Views (``ui_jobs``) only show it, by polling ``version``.

Seen for real (2026-09-29): a dialog that vanished when the user clicked away, with the work
and its result thrown away and no sign it had ever run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nicegui import run

from . import fixes, undo

WORKING, CAN, CANNOT, NOTHING = "working", "can", "cannot", "nothing"
MAKING, DONE, FAILED, UNDONE = "making", "done", "failed", "undone"
BUSY = (WORKING, MAKING)


@dataclass
class Evaluation:
    """What an improvement's evaluate step found: the plan, what blocks it, the button."""

    plan: fixes.FixPlan
    problems: list[str] = field(default_factory=list)
    make_label: str = "Make it"
    notes: list[str] = field(default_factory=list)
    # deleting what a person chose: the undo copy is the way back, git is not required
    # (PLAN-LIBVIEW §10.3) - as ``fixes.apply(undo_is_enough=True)``
    undo_is_enough: bool = False


@dataclass
class Job:
    key: str  # one job per key at a time, e.g. "<library>|consolidate|all"
    scope: str  # the library or project path whose page shows it
    title: str
    why: str
    evaluate: Callable[[Any], Evaluation]  # off the UI thread; gets a catalogue or None
    make: Callable[[fixes.FixPlan], list]  # off the UI thread; returns the files written
    needs_catalogue: bool = True
    build_catalogue: Callable[[], Any] | None = None  # kept for "Check again"
    stage: str = WORKING
    started: str = ""
    at: str = ""  # when the present stage was reached
    evaluation: Evaluation | None = None
    reasons: list[str] = field(default_factory=list)  # why it cannot be made / was not done
    written: list[str] = field(default_factory=list)
    undo_label: str = ""
    version: int = 0
    dismissed: bool = False
    # the person's choices for parts of the same name (settle): {conflict key: (choice, new
    # name)} - read by ``evaluate``, so a changed choice is worked out again
    choices: dict = field(default_factory=dict)

    @property
    def busy(self) -> bool:
        return self.stage in BUSY

    @property
    def sentence(self) -> str:
        """The job in one line, for the page."""
        plan = self.evaluation.plan if self.evaluation else None
        return {
            WORKING: f"working out what would change (since {self.started})",
            CAN: f"can be made - {len(plan.actions) if plan else 0} change(s), "
                 f"worked out at {self.at}. Nothing written yet",
            CANNOT: f"cannot be made yet (checked at {self.at})",
            NOTHING: f"nothing needs to change (checked at {self.at})",
            MAKING: f"being made (since {self.at})",
            DONE: f"done at {self.at} - {len(self.written)} file(s) written",
            FAILED: f"not done (at {self.at})",
            UNDONE: f"undone at {self.at}",
        }[self.stage]  # fmt: skip

    def _to(self, stage: str) -> None:
        self.stage = stage
        self.at = f"{datetime.now():%H:%M}"
        self.version += 1


class Jobs:
    """Every job of this server, newest last. ``version`` changes whenever any job does."""

    def __init__(self) -> None:
        self.items: dict[str, Job] = {}
        self.rescan_wanted = False

    @property
    def version(self) -> int:
        return sum(j.version for j in self.items.values()) + len(self.items)

    def for_scope(self, scope: str) -> list[Job]:
        return [j for j in self.items.values() if j.scope == scope and not j.dismissed]

    def get(self, key: str) -> Job | None:
        return self.items.get(key)

    def add(self, job: Job) -> Job:
        """A running job with the same key is kept (pressing twice must not start twice)."""
        present = self.items.get(job.key)
        if present is not None and present.busy:
            return present
        self.items.pop(job.key, None)
        job.started = f"{datetime.now():%H:%M}"
        job.at = job.started
        self.items[job.key] = job
        return job

    def dismiss(self, job: Job) -> None:
        if job.busy:
            job.dismissed = True  # it carries on; it is only taken off the page
            job.version += 1
        else:
            self.items.pop(job.key, None)


async def evaluate(job: Job, build_catalogue: Callable[[], Any]) -> None:
    job.reasons, job.written, job.evaluation = [], [], None
    job._to(WORKING)
    try:
        cat = await run.io_bound(build_catalogue) if job.needs_catalogue else None
        ev: Evaluation = await run.io_bound(job.evaluate, cat)
    except Exception as e:  # say it; never leave it spinning
        job.reasons = [f"could not work it out: {type(e).__name__}: {e}"]
        job._to(CANNOT)
        return
    plan = ev.plan
    problems = list(ev.problems) + fixes.gate_problems(list(plan.edits) + plan.deletes)
    if not ev.undo_is_enough:
        problems += [f"{n}: it will not be deleted" for n in fixes.git_notes(plan.deletes)]
    job.evaluation = ev
    if plan.empty and not plan.skipped and not problems:
        job._to(NOTHING)
    elif plan.empty or problems:
        job.reasons = problems + (
            [f"{a.target}: {a.description}" for a in plan.skipped] if plan.empty else []
        )
        job._to(CANNOT)
    else:
        job._to(CAN)


async def make(job: Job, jobs: Jobs) -> None:
    if job.stage != CAN or job.evaluation is None:
        return
    job._to(MAKING)
    try:
        written = await run.io_bound(job.make, job.evaluation.plan)
    except fixes.GateError as e:
        job.reasons = list(e.problems)
        job._to(FAILED)
        return
    except Exception as e:
        job.reasons = [f"{type(e).__name__}: {e}"]
        job._to(FAILED)
        return
    job.written = [str(p) for p in written]
    history = undo.history()
    job.undo_label = history[0].label if history else ""
    jobs.rescan_wanted = True  # the page must show the new state without being asked
    job._to(DONE)


async def undo_job(job: Job, jobs: Jobs) -> list[str]:
    """Take back what the job wrote - only while it is still the last change. Problems, if any."""
    history = undo.history()
    if not history or history[0].label != job.undo_label:
        return ["something else was changed after this: use 'Undo last change' in the header, "
                "which takes changes back newest first"]  # fmt: skip
    _, problems = await run.io_bound(undo.undo_last)
    if problems:
        return problems
    jobs.rescan_wanted = True
    job._to(UNDONE)
    return []
