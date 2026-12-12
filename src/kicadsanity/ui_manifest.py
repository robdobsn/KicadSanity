"""The dashboard side of the manifest: propose / show it on a library's page, and the
consolidation dialog (move a whole sub-library into its target, evaluated first)."""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from . import catalogue, config, fixes, libops, manifest, register, ui_jobs, uitask
from .jobs import Evaluation, Job

IMPROVEMENTS = {
    "F-MANIFEST": (
        "Write a manifest for this library",
        "A first draft of the policy from what is found: its role (base or personal), the "
        "few sub-libraries everything should end up in, where each present sub-library "
        "belongs, and a place for deprecations. Edit it freely; nothing moves until you ask.",
    ),
    "F-CONSOLIDATE": (
        "Move a sub-library into its target",
        "Every symbol or footprint in it is copied to the target, removed here, and every "
        "known board is pointed at the target's nickname. One undo entry.",
    ),
}


def _build():
    cfg = config.load()
    from .kicadenv import discover

    return catalogue.build(discover(), cfg.libraries, config.discover_projects(cfg))


class ManifestPanel:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def card(self, lib: dict) -> None:
        root = Path(lib["path"])
        m = manifest.read(root)
        with ui.card().classes("w-full"):
            if m is None:
                what, why = IMPROVEMENTS["F-MANIFEST"]
                ui.label(f"No manifest ({manifest.FILE})").classes("text-subtitle2")
                ui.label(why).classes("text-caption text-grey-8")
                ui.button(what, icon="description", on_click=lambda: self.propose(lib)).props(
                    "no-caps"
                )
                return
            ui.label(f"Manifest: role {m.role}").classes("text-subtitle2")
            ui.label(
                f"Targets: symbols in {m.symbol_target or '?'}, footprints in "
                f"{m.footprint_target or '?'}."
            ).classes("text-caption")
            pending = [i for i in lib.get("issues", []) if i["check"] == "L-LAY-01"]
            if pending:
                ui.label(
                    f"{len(pending)} sub-librar{'y' if len(pending) == 1 else 'ies'} not yet in "
                    "their target - click one on the Issues tab to consolidate it."
                ).classes("text-caption")
            for old, new in sorted(m.deprecated.items()):
                ui.label(f"deprecated: {old} -> {new}").classes("text-caption text-grey-7")
            ui.label(f"Edit {manifest.FILE} in the library to change the policy.").classes(
                "text-caption text-grey-7"
            )

    async def propose(self, lib: dict) -> None:
        root = Path(lib["path"])
        cat = await uitask.io_bound(_build)
        stock = {i["target"] for i in lib.get("issues", []) if i["check"] == "L-STOCKCOPY-01"}
        m = manifest.propose(root, cat, stock)
        draft = manifest.text(m)
        with (
            ui.dialog().props("persistent") as dialog,
            ui.card().classes("w-full").style("max-width: 900px"),
        ):
            dialog.move(self.dashboard.overlay)  # a page redraw must not take it away
            ui.label(f"Proposed {manifest.FILE} for {lib['library']}").classes("text-h6")
            ui.label(
                "Written from what is there. Edit below, then write it; it can be edited again "
                "any time in the library folder."
            ).classes("text-caption text-grey-8")
            editor = ui.textarea(value=draft).classes("w-full").props("rows=22 outlined")

            async def write() -> None:
                path = root / manifest.FILE
                plan = fixes.FixPlan(project=lib["library"], edits={path: ("", editor.value)})
                try:
                    label = f"manifest for {lib['library']}"
                    await uitask.io_bound(fixes.apply, plan, False, label)
                except fixes.GateError as e:
                    ui.notify("Not written: " + "; ".join(e.problems), type="negative")
                    return
                dialog.close()
                await self.dashboard.rescan()

            with ui.row():
                ui.button("Write it", icon="save", on_click=write).props("no-caps")
                ui.button("Close", on_click=dialog.close).props("flat no-caps")
        dialog.open()

    # .. one flow for every evaluated improvement: a job (jobs.py) shown by ui_jobs ..
    #
    # 1. it is worked out at once, in the server (nothing written)
    # 2. "Can be made" + Make it   |   "Cannot be made yet" + the reasons + Check again
    # 3. "Done at HH:MM" + Undo this / Back to the list; the page is scanned again by itself
    #
    # The dialog can be closed at any stage: the job carries on and the page shows it.

    def improvement(
        self, title: str, why: str, evaluate, make, catalogue: bool = True,
        scope: str = "", key: str = "", choices: dict | None = None,
    ) -> None:  # fmt: skip
        """``evaluate(cat) -> Evaluation`` and ``make(plan) -> written files`` run off the UI
        thread. With ``catalogue=False`` evaluate gets None instead of a freshly built
        catalogue (quick). ``scope`` is the library or project whose page shows the job.
        ``choices``: the dict evaluate reads the person's choices from (parts of the same
        name); the dialog fills it in."""
        job = Job(key=key or f"{scope}|{title}", scope=scope, title=title, why=why,
                  evaluate=evaluate, make=make, needs_catalogue=catalogue,
                  choices=choices if choices is not None else {})  # fmt: skip
        ui_jobs.JobViews(self.dashboard).start(job, lambda: _build())

    def _kicad_running_problem(self) -> list[str]:
        running = register.kicad_running()
        if not running:
            return []
        return [
            f"KiCad is running ({', '.join(running)}): close it - its library entry must be "
            "repointed and KiCad rewrites the list when it exits"
        ]

    def split(self, lib: dict, issue: dict) -> None:
        self.split_all(lib, [issue])

    def split_all(self, lib: dict, issues: list[dict]) -> None:
        """One or many one-file symbol libraries -> one symbol per file, as one job."""
        what, why = libops.IMPROVEMENTS["F-SPLIT"]
        root = Path(lib["path"])
        held: dict = {"tables": [], "cat": None}
        one = len(issues) == 1

        def evaluate(cat) -> Evaluation:
            merged = fixes.FixPlan(project="libraries")
            tables, problems = [], []
            for issue in issues:
                source = Path(issue["evidence"]["path"])
                plan, table = libops.plan_split(cat, self.dashboard.env, source, root)
                merged.actions += plan.actions
                merged.skipped += plan.skipped
                merged.edits.update(plan.edits)
                merged.deletes += plan.deletes
                if table is not None:
                    problems += [p for p in table.problems if p not in problems]
                    tables.append(table)
            if tables:
                problems += self._kicad_running_problem()
            held["tables"], held["cat"] = tables, cat
            label = "Make it" if one else f"Make all of it ({len(issues)} libraries)"
            if tables:
                label += (
                    " and repoint KiCad's entr" + ("y" if len(tables) == 1 else "ies") + " (yes)"
                )
            return Evaluation(merged, problems, label)

        def make(plan: fixes.FixPlan) -> list:
            label = (f"split {Path(issues[0]['evidence']['path']).name}" if one
                     else f"split {len(issues)} symbol libraries of {lib['library']}")  # fmt: skip
            written = fixes.apply(plan, False, label)
            failed = []
            for t in held["tables"]:
                # planned again now: each change to KiCad's list starts from the one before
                fresh = libops.plan_table(held["cat"], self.dashboard.env, t.kind, t.nickname,
                                          "repoint", t.new_uri)  # fmt: skip
                if fresh.problems:
                    failed.append(f"{t.nickname}: {'; '.join(fresh.problems)}")
                    continue
                libops.apply_table(fresh)
            self.dashboard.env_reset()
            if failed:
                raise RuntimeError(
                    "the files were written, but KiCad's library list could not be changed for "
                    + "; ".join(failed)
                    + " - register them by hand or undo"
                )
            return written

        target = issues[0]["target"] if one else f"all {len(issues)} one-file libraries"
        key = f"{lib['path']}|split|{issues[0]['target'] if one else 'all'}"
        self.improvement(f"{what}: {target}", why, evaluate, make, scope=lib["path"], key=key)

    def consolidate(self, lib: dict, issue: dict) -> None:
        self.consolidate_all(lib, [issue])

    def consolidate_all(self, lib: dict, issues: list[dict]) -> None:
        """One or many sub-libraries into their targets: one plan, one write, one undo entry."""
        what, why = IMPROVEMENTS["F-CONSOLIDATE"]
        one = len(issues) == 1
        choices: dict = {}

        def evaluate(cat) -> Evaluation:
            # one entry per sub-library: the same one can be listed twice (it belongs
            # elsewhere AND it is nested in a sub-folder); only the first kind names a target
            targets: dict[str, str] = {}
            for issue in issues:
                path = (issue.get("evidence") or {}).get("target_path", "")
                if path or issue["target"] not in targets:
                    targets[issue["target"]] = path or targets.get(issue["target"], "")
            groups, no_target = [], []
            for sub, path in targets.items():
                if not path:
                    no_target.append(sub)
                    continue
                entities = [
                    e for e in cat.entities if e.root == lib["path"] and e.sub_library == sub
                ]
                groups.append((entities, Path(path)))
            plan = libops.plan_consolidate_many(cat, self.dashboard.env, groups, choices)
            for sub in no_target:
                plan.skipped.append(
                    fixes.Action(
                        "F-MOVE",
                        sub,
                        f"the manifest names no target for it: add it under [homes] in "
                        f"{manifest.FILE}, then check again",
                    )
                )
            label = "Make it" if one else f"Make all of it ({len(groups)} sub-libraries)"
            return Evaluation(plan, [], label)

        def make(plan: fixes.FixPlan) -> list:
            label = f"consolidate {len(issues)} sub-libraries of {lib['library']}"
            if one:
                label = f"consolidate {issues[0]['target']}"
            return fixes.apply(plan, False, label)

        if one:
            to = (issues[0].get("evidence") or {}).get("target", "its target")
            title = f"{what}: {issues[0]['target']} -> {to}"
        else:
            title = f"Move all {len(issues)} sub-libraries into their targets"
            why = (
                "Every symbol or footprint in each of them is copied to its target, removed "
                "where it was, and every known board is pointed at the target's nickname. "
                "Worked out once and made with one press: one undo entry for all of it. "
                "Anything that cannot be moved is listed with its reason and left as it is."
            )
        key = f"{lib['path']}|consolidate|{issues[0]['target'] if one else 'all'}"
        self.improvement(title, why, evaluate, make, scope=lib["path"], key=key, choices=choices)
