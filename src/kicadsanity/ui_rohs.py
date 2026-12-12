"""The RoHS tab of a project: ask, see what is listed for every part, and for a part that is
not listed as RoHS - or has no certificate on file, where one is required - what could take
its place.

The check runs in the server (it asks the distributors once per different part number, which
takes a while the first time), so the tab can be left and come back to. The last answer is
kept on disk and shown with the day it was asked.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import background_tasks, ui

from . import config, fixes, proof, replace, rohs, ui_manifest, uitask

VERDICT = {
    "listed": ("check_circle", "positive", "Every part is listed as RoHS."),
    "no_certificate": ("help_outline", "warning",
                       "Every part is listed as RoHS - but some have no certificate on file."),
    "incomplete": ("help_outline", "warning",
                   "No part is listed as not RoHS - but some could not be checked."),
    "not_rohs": ("error_outline", "negative", "Some parts are NOT listed as RoHS."),
}  # fmt: skip


def colour(status: str, certificate_required: bool) -> str:
    if status == rohs.CERTIFIED:
        return "positive"
    if status == rohs.LISTED:
        return "warning" if certificate_required else "positive"
    if status == rohs.NOT_ROHS:
        return "negative"
    return "grey-6" if status == rohs.UNREACHABLE else "warning"


class RohsTab:
    def __init__(self, dashboard):
        self.dashboard = dashboard

    def _state(self, pro: str) -> dict:
        jobs = self.dashboard.state.rohs
        if pro not in jobs:
            jobs[pro] = {"busy": False, "done": 0, "total": 0, "error": "", "version": 0,
                         "report": rohs.last_report(Path(pro))}  # fmt: skip
        return jobs[pro]

    async def _run(self, pro: str, refresh: bool) -> None:
        st = self._state(pro)
        if st["busy"]:
            return
        st.update(busy=True, done=0, total=0, error="")
        st["version"] += 1

        def progress(done: int, total: int) -> None:
            st["done"], st["total"] = done, total
            st["version"] += 1

        try:
            st["report"] = await uitask.io_bound(
                rohs.check_project, Path(pro), self.dashboard.env, refresh, progress
            )
            self.dashboard.state.jobs.rescan_wanted = True  # the column and the Issues follow
        except Exception as e:  # say it; never leave it spinning
            st["error"] = f"{type(e).__name__}: {e}"
        finally:
            st["busy"] = False
            st["version"] += 1

    def start(self, pro: str, refresh: bool = False) -> None:
        background_tasks.create(self._run(pro, refresh))

    def panel(self, p: dict) -> None:
        st = self._state(p["path"])
        seen = {"version": -1}
        out = ui.column().classes("w-full")

        def draw() -> None:
            if seen["version"] == st["version"]:
                return
            seen["version"] = st["version"]
            out.clear()
            with out:
                self._content(p, st)

        ui.timer(0.5, draw)
        draw()

    def _content(self, p: dict, st: dict) -> None:
        pro = p["path"]
        report: rohs.Report | None = st["report"]
        required = config.load().rohs_certificate_required
        ui.label(
            "Asks LCSC, JLCPCB's parts list for what LCSC does not sell, and Mouser (where a "
            "Mouser API key is set) what is listed for every part number on the board. "
            "'Listed as RoHS' is the supplier's "
            "declaration, with its certificate where one is on file: evidence for your own "
            "compliance file, not a guarantee by this tool. "
            + ("A certificate on file is required (Settings)." if required
               else "A certificate on file is not required (Settings).")
        ).classes("text-caption text-grey-8")  # fmt: skip
        if st["busy"]:
            with ui.row().classes("items-center q-gutter-sm"):
                ui.spinner(size="sm")
                of = f"{st['done']} of {st['total']}" if st["total"] else "reading the board"
                ui.label(f"Asking about the parts: {of}. You can leave this tab; it carries on.")
            return
        with ui.row().classes("items-center"):
            ui.button(
                "Check RoHS now" if report is None else "Check again",
                icon="verified", on_click=lambda: self.start(pro),
            ).props("no-caps").mark("rohs-check")  # fmt: skip
            if report is not None:
                ui.button("Ask afresh (ignore what was kept)", icon="refresh",
                          on_click=lambda: self.start(pro, True)).props("flat no-caps")  # fmt: skip
        if st["error"]:
            ui.label(f"Not checked: {st['error']}").classes("text-negative")
        if report is None:
            ui.label("Not checked yet.").classes("text-grey-7")
            return
        report.certificate_required = required  # today's policy
        if p.get("rohs", {}).get("label") == "out of date":
            ui.label("The parts on the board changed since this was asked: check again.").classes(
                "text-warning"
            )
        icon, tint, words = VERDICT[report.verdict]
        with ui.row().classes("items-center q-mt-sm"):
            ui.icon(icon, color=tint, size="md")
            ui.label(words).classes("text-subtitle1")
        ui.label(f"Asked {report.source} on {report.checked_at}: {report.summary}.").classes(
            "text-caption"
        )
        if report.left_out:
            ui.label(
                f"Left out, because they are not bought parts (test points, solder pads, "
                f"mounting holes, logos, anything kept out of the BOM or not fitted) - "
                f"{report.left_out}: "
                + ", ".join(report.left_out_refs[:40])
                + (" …" if len(report.left_out_refs) > 40 else "")
            ).classes("text-caption text-grey-7")
        for row in report.of(rohs.NOT_ROHS):
            self._replacements(p, row, "is NOT listed as RoHS", "bg-red-1")
        uncertified = report.of(rohs.LISTED) if required else []
        if uncertified:
            with ui.expansion(
                f"{len(uncertified)} part(s) without a certificate - and what could replace them",
                icon="workspace_premium",
            ).classes("w-full bg-orange-1"):
                for row in uncertified:
                    self._replacements(p, row, "has no certificate on file", "")
        columns = [
            {"name": "refs", "label": "Parts", "field": "refs", "align": "left"},
            {"name": "value", "label": "Value", "field": "value", "align": "left",
             "sortable": True},
            {"name": "footprint", "label": "Footprint", "field": "footprint", "align": "left"},
            {"name": "number", "label": "Number", "field": "number", "align": "left",
             "sortable": True},
            {"name": "source", "label": "Asked", "field": "source", "align": "left"},
            {"name": "mpn", "label": "Maker's number", "field": "mpn", "align": "left"},
            {"name": "manufacturer", "label": "Maker", "field": "manufacturer", "align": "left"},
            {"name": "status", "label": "RoHS", "field": "status", "align": "left",
             "sortable": True},
        ]  # fmt: skip
        rows = [
            {"key": n, "refs": ", ".join(r.refs[:8]) + (" …" if len(r.refs) > 8 else ""),
             "value": r.value, "footprint": r.footprint, "number": r.number, "mpn": r.mpn,
             "manufacturer": r.manufacturer, "status": r.detail, "source": r.source,
             "status_color": colour(r.status, required), "url": r.url}
            for n, r in enumerate(report.rows)
        ]  # fmt: skip
        search = ui.input(placeholder="Filter…").props("dense clearable outlined")
        table = ui.table(columns=columns, rows=rows, row_key="key", pagination=100)
        table.classes("w-full").props("dense flat").mark("rohs")
        table.bind_filter_from(search, "value")
        table.add_slot(
            "body-cell-status",
            '<q-td :props="props"><q-badge :color="props.row.status_color">'
            "{{ props.value }}</q-badge></q-td>",
        )
        table.add_slot(
            "body-cell-number",
            '<q-td :props="props"><a v-if="props.row.url" :href="props.row.url" '
            'target="_blank">{{ props.value }}</a><span v-else>{{ props.value }}</span></q-td>',
        )

    def use_instead(self, p: dict, row: rohs.Row, a: rohs.Alternative) -> None:
        """The replacement as an improvement: worked out and PROVED on a copy - ERC, DRC and
        every fabrication output - then made with one press, with its undo."""
        pro = Path(p["path"])
        refs = list(row.refs)
        new = replace.NewPart(a.code, a.mpn, a.manufacturer, a.datasheet)

        def evaluate(_cat) -> ui_manifest.Evaluation:
            plan = replace.plan_replacement(pro, refs, new)
            if plan.empty:
                return ui_manifest.Evaluation(plan)
            found = proof.prove(pro, self.dashboard.env, plan)
            return ui_manifest.Evaluation(plan, found.problems, "Make it", found.lines)

        def make(plan: fixes.FixPlan) -> list:
            written = fixes.apply(plan, False, f"{', '.join(refs)}: {a.mpn} in place of {row.mpn}")
            st = self._state(str(pro))
            st["report"] = rohs.check_project(pro, self.dashboard.env)  # the answers are kept
            st["version"] += 1
            return written

        ui_manifest.ManifestPanel(self.dashboard).improvement(
            f"{', '.join(refs)}: use {a.mpn} ({a.manufacturer}) in place of {row.mpn}",
            "The part's number, maker's number, maker and datasheet change in the schematic "
            "and on the board; the symbol, the footprint, the value and the wiring do not. "
            "First it is proved on a throwaway copy: KiCad's ERC and DRC, and every gerber, "
            "drill and placement file compared with the board as it is. This takes a minute "
            "or two on a large board.",
            evaluate, make, catalogue=False, scope=str(pro),
            key=f"{pro}|replace|{','.join(refs)}",
        )  # fmt: skip

    def _replacements(self, p: dict, row: rohs.Row, what: str, tint: str) -> None:
        with ui.card().classes(f"w-full {tint} q-my-xs"):
            ui.label(f"{', '.join(row.refs)}: {row.value} - {row.number} {row.mpn} {what}").classes(
                "text-subtitle2"
            )
            if not row.alternatives:
                ui.label(
                    "No replacement of the same kind and package was found that is listed as "
                    "RoHS with a certificate and in stock. Look for one by hand."
                ).classes("text-caption")
                return
            ui.label(
                "Could be replaced by (same kind, package and value, in stock) - check the "
                "datasheet first. 'Use this instead' proves the change on a copy (ERC, DRC, "
                "gerbers) before anything is written:"
            ).classes("text-caption text-grey-8")
            for a in row.alternatives:
                with ui.row().classes("items-center no-wrap"):
                    ui.link(a.code, a.url, new_tab=True)
                    ui.label(f"{a.mpn}  ({a.manufacturer})").classes("text-weight-medium")
                    ui.badge(rohs.WORDS[a.status], color="positive")
                    ui.label(f"stock {a.stock}").classes("text-caption text-grey-7")
                    ui.button(
                        "Use this instead…", icon="swap_horiz",
                        on_click=lambda a=a: self.use_instead(p, row, a),
                    ).props("flat dense no-caps").mark(f"use-{a.code}")  # fmt: skip
                ui.label(
                    "differs in: " + "; ".join(a.differs) if a.differs
                    else "the same in every value the distributor lists"
                ).classes("text-caption q-ml-md")  # fmt: skip
